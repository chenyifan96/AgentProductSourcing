"""T10 机会评分与策略生成先行测试（FR-O1/O3/O4/O5/O6）。

对应 test-plan：TC-O1-01/02/03、TC-O3-01/02、TC-O4-01、TC-O5-01、TC-O6-01。
纯确定性计算（决策树+评分公式），方案卡片的 LLM 展开在后续任务。
"""

from __future__ import annotations

import math

import pytest

from src.config import get_config
from src.models import CostItem, Opportunity, Product, Seller
from src.scoring import OpportunityScorer
from src.storage import Storage


def _opp(margin=0.30, monthly=300, risk_score=0.2, seller_risk=0.25, cv=0.15,
         sell_price=39.9, purchase=19.9) -> Opportunity:
    return Opportunity(
        opp_id="opp_x", pair_id="pdd_1::taobao_1",
        src_product_id="pdd_1", dst_product_id="taobao_1",
        sell_price=sell_price,
        cost_items=[CostItem("purchase_price", "采购价", purchase)],
        gross_profit=round(sell_price - purchase, 4), margin=margin,
        est_monthly_sales=monthly, est_monthly_profit=round((sell_price - purchase) * monthly, 4),
        risk_score=risk_score,
        risk_detail={"seller": {"score": seller_risk},
                     "price": {"evidence": {"cv": cv, "z": -0.5, "flags": []}}},
        profit_detail={"median_samples": [38.0, 42.0, 46.0],
                       "competitiveness_factor": 0.95, "sales_basis": "30d×0.3"},
    )


def _src() -> Product:
    return Product(product_id="pdd_1", platform="pdd", title="采购侧",
                   price=19.9, seller=Seller(shop_name="优品直营店", sales_30d=500))


# ---------- TC-O1-01：四因子评分公式 ----------

class TestScoreFormula:
    def test_exact_formula(self):
        opp = _opp(margin=0.30, monthly=300, risk_score=0.2)
        opp = OpportunityScorer().score(opp, competition=12)  # 12/20=0.6 → 夹到 0.5
        f = opp.score_factors
        assert f["norm_margin"] == pytest.approx(min(1.0, 0.30 / 0.35))
        assert f["demand"] == pytest.approx(min(1.0, math.log10(1 + 300) / 3))
        assert f["risk_free"] == pytest.approx(1 - 0.2)
        assert f["competition_penalty"] == pytest.approx(0.5)  # 12/20 截断
        expect = (0.30 / 0.35) * (1 - 0.2) * (math.log10(301) / 3) * (1 - 0.5)
        assert opp.score == pytest.approx(expect)

    def test_margin_capped_and_zero_competition(self):
        opp = _opp(margin=0.60, monthly=99999)  # 双双超上限
        opp = OpportunityScorer().score(opp, competition=0)
        f = opp.score_factors
        assert f["norm_margin"] == pytest.approx(1.0)   # 35% 封顶
        assert f["demand"] == pytest.approx(1.0)        # log 归一封顶
        assert f["competition_penalty"] == pytest.approx(0.0)


# ---------- TC-O1-02：四因子落库可取回（NFR-1 下钻） ----------

class TestFactorPersistence:
    def test_factors_roundtrip(self, tmp_path):
        opp = OpportunityScorer().score(_opp(), competition=8)
        st = Storage(tmp_path / "t.db")
        st.init_schema()
        st.upsert_opportunities([opp])
        got = st.get_opportunities()[0]
        assert set(got.score_factors) == {"norm_margin", "demand", "risk_free",
                                          "competition_penalty", "competition"}
        assert got.score == pytest.approx(opp.score)
        st.close()


# ---------- TC-O1-03：按分值降序 Top-N ----------

class TestRanking:
    def test_rank_descending(self):
        s = OpportunityScorer()
        hi = s.score(_opp(margin=0.35, monthly=3000, risk_score=0.1), competition=1)
        mid = s.score(_opp(margin=0.25, monthly=300, risk_score=0.2), competition=5)
        lo = s.score(_opp(margin=0.10, monthly=50, risk_score=0.5), competition=10)
        assert hi.score > mid.score > lo.score
        ranked = s.rank([lo, hi, mid], top_n=2)
        assert [o.opp_id for o in ranked] == [hi.opp_id, mid.opp_id]  # lo 被 Top-2 截断


# ---------- TC-O3-01/02：囤货决策（含边界） ----------

class TestStrategyStockpile:
    def test_all_conditions_met_with_batch(self):
        """月销 300/CV 0.2/R_seller 0.3 恰在阈值上 → 囤货；首批量=周销×2（TC-O3-01 校准含边界）。"""
        opp = _opp(monthly=300, cv=0.2, seller_risk=0.3)
        opp = OpportunityScorer().decide_strategy(opp, src=_src())
        assert opp.strategy == "stockpile"
        d = opp.strategy_detail
        assert d["first_batch"] == 150                    # 周销 300/4 × 2
        assert str(d["first_batch"]) in d["checklist"]["首批量"]  # 清单与结构化值一致
        assert "2985" in d["checklist"]["首批预算"]        # 150 × ¥19.9

    def test_monthly_299_not_stockpile(self):
        opp = _opp(monthly=299, cv=0.2, seller_risk=0.3)
        opp = OpportunityScorer().decide_strategy(opp, src=_src())
        assert opp.strategy != "stockpile"  # 299 → 落入代发（seller 0.3<0.5）


# ---------- TC-O4-01：一件代发 ----------

class TestStrategyDropship:
    def test_dropship_with_trigger(self):
        opp = _opp(monthly=200, cv=0.1, seller_risk=0.4)  # 不满足囤货、R_seller<0.5
        opp = OpportunityScorer().decide_strategy(opp, src=_src())
        assert opp.strategy == "dropship"
        assert "转囤货" in opp.strategy_detail["checklist"]["复测条件"]
        assert "零库存" in str(opp.strategy_detail["checklist"]["首批量"])  # 按单代发


# ---------- TC-O5-01：观察名单 ----------

class TestStrategyWatch:
    def test_watch_with_reason(self):
        opp = _opp(monthly=500, cv=0.1, seller_risk=0.55)  # seller ≥0.5 连代发都不够
        opp = OpportunityScorer().decide_strategy(opp, src=_src())
        assert opp.strategy == "watch"
        assert opp.strategy_detail["reason"]  # 不介入理由非空


# ---------- TC-O6-01：执行清单六要素 ----------

class TestPlanChecklist:
    @pytest.mark.parametrize("strategy_case", ["stockpile", "dropship", "watch"])
    def test_checklist_six_elements(self, strategy_case):
        maker = {"stockpile": lambda: _opp(monthly=400, cv=0.1, seller_risk=0.2),
                 "dropship": lambda: _opp(monthly=200, cv=0.1, seller_risk=0.4),
                 "watch": lambda: _opp(monthly=400, cv=0.1, seller_risk=0.6)}[strategy_case]
        opp = OpportunityScorer().decide_strategy(maker(), src=_src())
        cl = opp.strategy_detail["checklist"]
        for key in ("采购入口", "上架定价", "首批量", "首批预算", "监控点", "复测条件"):
            assert cl.get(key), f"{strategy_case} 清单缺 {key}"
        assert "优品直营店" in cl["采购入口"]           # 采购入口含店铺
        assert "39.9" in cl["上架定价"]                 # 定价含金额
