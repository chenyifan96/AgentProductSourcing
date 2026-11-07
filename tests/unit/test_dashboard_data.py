"""T15 Dashboard 数据层测试：五页数据均从结果库直读（无演示硬编码）。

不 import streamlit——纯数据函数离线验证；页面渲染由 streamlit AppTest/人工冒烟覆盖。
"""

from __future__ import annotations

import json
import time

import pytest

from src.dashboard import data as D
from src.models import CostItem, MatchPair, Opportunity, Product, Seller
from src.storage import Storage


def _opp(opp_id, score, margin, risk, strategy="stockpile", factors=None):
    return Opportunity(
        opp_id=opp_id, pair_id=opp_id.replace("opp_", ""), src_product_id="pdd_1",
        dst_product_id="taobao_1", sell_price=50.0,
        cost_items=[CostItem(key="commission", label="平台佣金", amount=2.5, assumption=True),
                    CostItem(key="purchase", label="采购成本", amount=30.0, assumption=False)],
        gross_profit=10.0, margin=margin, est_monthly_sales=100, est_monthly_profit=1000.0,
        profit_detail={"samples": [50.0]},
        risk_score=risk, risk_detail={"brand": {"score": 0.0, "evidence": "无品牌词"},
                                      "price": {"score": 0.1, "evidence": "z=-0.4"},
                                      "seller": {"score": 0.2, "evidence": "新店"},
                                      "risk_score": risk, "grade": "低"},
        score=score, score_factors=factors or {"norm_margin": 0.4, "risk_free": 0.8,
                                               "demand": 1.0, "competition_penalty": 0.1},
        strategy_detail={"checklist": {"首批量": "50"}},
        strategy=strategy, created_at="2026-11-07T10:00:00")


def _seed_db(tmp_path) -> Storage:
    st = Storage(tmp_path / "dash.db")
    st.init_schema()
    st.upsert_products([Product(product_id="pdd_1", platform="pdd", title="保温杯 500ml",
                                price=30.0, specs={}, seller=Seller(shop_name="店"),
                                category="保温杯", gt_group_id="g1", gt_tags=[])])
    st.upsert_pairs([MatchPair(pair_id="pdd_1::taobao_1", src_id="pdd_1", dst_id="taobao_1",
                               verdict="same", confidence=0.75, status="review_queue")])
    st.upsert_opportunities([
        _opp("opp_a", 0.60, 0.18, 0.15, "stockpile"),
        _opp("opp_b", 0.35, 0.08, 0.35, "watch"),
        _opp("opp_c", 0.45, 0.25, 0.05, "dropship"),
    ])
    return st


class TestOverview:
    def test_counts_and_hists(self, tmp_path):
        st = _seed_db(tmp_path)
        ov = D.overview(st)
        assert ov["n_opportunities"] == 3
        assert ov["n_products"] == 1 and ov["n_pairs"] == 1
        # 毛利 0.18→[0.15,0.2)、0.08→[0.05,0.1)、0.25→[0.2,0.3)
        assert ov["margin_hist"]["[0.15,0.2)"] == 1
        assert ov["margin_hist"]["[0.05,0.1)"] == 1
        assert ov["margin_hist"]["[0.2,0.3)"] == 1
        # 风险 0.15→[0.1,0.2)、0.35→[0.3,0.4)、0.05→[0,0.1)
        assert ov["risk_hist"]["[0.1,0.2)"] == 1 and ov["risk_hist"]["[0.3,0.4)"] == 1
        assert ov["strategy_counts"] == {"stockpile": 1, "dropship": 1, "watch": 1}
        st.close()

    def test_empty_db_safe(self, tmp_path):
        st = Storage(tmp_path / "empty.db")
        st.init_schema()
        ov = D.overview(st)
        assert ov["n_opportunities"] == 0 and ov["avg_margin"] == 0.0
        st.close()


class TestOpportunityPage:
    def test_ordered_by_score_and_topn(self, tmp_path):
        st = _seed_db(tmp_path)
        rows = D.opportunity_rows(st)
        assert [o.opp_id for o in rows] == ["opp_a", "opp_c", "opp_b"]  # 0.60>0.45>0.35
        assert len(D.opportunity_rows(st, top_n=2)) == 2
        # 下钻字段完整（NFR-1）：假设标记 + 风险证据 + 四因子 + 清单
        o = rows[0]
        flags = {c.key: c.assumption for c in o.cost_items}
        assert flags["commission"] is True and flags["purchase"] is False
        assert o.risk_detail["seller"]["evidence"] == "新店"
        assert o.score_factors["norm_margin"] == pytest.approx(0.4)
        assert o.strategy_detail["checklist"]["首批量"] == "50"
        st.close()

    def test_product_info_for_cards(self, tmp_path):
        st = _seed_db(tmp_path)
        info = D.product_info(st)
        card = info["pdd_1"]
        assert card["title"] == "保温杯 500ml"
        assert card["platform"] == "拼多多"     # 内部名 pdd → 中文名
        assert card["price"] == pytest.approx(30.0)
        st.close()


class TestMatchQualityPage:
    def test_latest_eval(self, tmp_path):
        st = _seed_db(tmp_path)
        st.insert_eval_run(metrics={"f1": 0.95, "trap_fpr": 0.0, "targets_met": True,
                                    "targets_detail": {"f1_target": 0.85, "trap_fpr_max": 0.2}},
                           ablation={"text": {"recall": 1.0}, "union": {"recall": 1.0}},
                           grid=None, seed=42)
        ev = D.match_quality(st)
        assert ev["seed"] == 42 and ev["metrics"]["f1"] == 0.95
        assert ev["ablation"]["text"]["recall"] == 1.0
        st.close()

    def test_score_factor_stats(self, tmp_path):
        st = _seed_db(tmp_path)
        stats = D.score_factor_stats(st)
        assert stats["demand"] == pytest.approx(1.0)   # 三条机会 demand 全 1.0
        assert 0 < stats["norm_margin"] <= 0.4
        st.close()


class TestReviewPage:
    def test_review_queue_from_db(self, tmp_path):
        st = _seed_db(tmp_path)
        q = D.review_queue(st)
        assert len(q) == 1 and q[0].status == "review_queue"
        st.close()


class TestTracePage:
    def test_latest_steps_newest_wins(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data").mkdir()
        old = {"steps": [{"node": "plan", "dur_ms": 1}]}
        new = {"steps": [{"node": "match", "dur_ms": 320,
                          "llm_calls": [{"cost": 0.1}]}]}
        (tmp_path / "data" / "agent_report.json").write_text(json.dumps(old))
        time.sleep(0.05)
        (tmp_path / "data" / "agent_report2.json").write_text(json.dumps(new))
        steps = D.latest_steps()
        assert steps and steps[0]["node"] == "match"

    def test_no_reports_none(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        assert D.latest_steps() is None
