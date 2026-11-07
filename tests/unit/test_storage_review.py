"""T16 HITL 复核回路先行测试（FR-W6/M5）：确认/否决即时写回 + 标注留存。

apply_review 单事务三件事：① 更新 match_pair 状态（人工确认→confirmed /
人工否决→rejected）② 标注写 review_annotation 表（供回归评估）
③ 否决时删除依赖该对的机会（榜单联动）。
"""

from __future__ import annotations

import pytest

from src.models import CostItem, MatchPair, Opportunity, Product, Seller
from src.storage import Storage


def _seed(tmp_path) -> Storage:
    st = Storage(tmp_path / "hitl.db")
    st.init_schema()
    st.upsert_products([
        Product(product_id="pdd_1", platform="pdd", title="保温杯 500ml 黑", price=30.0,
                specs={"容量": "500ml"}, seller=Seller(shop_name="A店"),
                category="保温杯", gt_group_id="g1", gt_tags=[]),
        Product(product_id="taobao_1", platform="taobao", title="保温杯 500ml 黑色", price=50.0,
                specs={"容量": "500ml"}, seller=Seller(shop_name="B店"),
                category="保温杯", gt_group_id="g1", gt_tags=[]),
    ])
    st.upsert_pairs([
        MatchPair(pair_id="pdd_1::taobao_1", src_id="pdd_1", dst_id="taobao_1",
                  sim_final=0.72, verdict="same", confidence=0.82,
                  judge_reason="规格一致，仅营销词不同", status="review_queue"),
        MatchPair(pair_id="pdd_1::taobao_9", src_id="pdd_1", dst_id="taobao_9",
                  verdict="different", confidence=1.0, status="rejected"),  # 无关对
    ])
    st.upsert_opportunities([
        Opportunity(opp_id="opp_pdd_1::taobao_1", pair_id="pdd_1::taobao_1",
                    src_product_id="pdd_1", dst_product_id="taobao_1", sell_price=47.5,
                    cost_items=[CostItem(key="purchase_price", label="采购价", amount=30.0)],
                    gross_profit=10.0, margin=0.21, est_monthly_sales=100,
                    est_monthly_profit=1000.0, score=0.5, strategy="watch",
                    created_at="2026-11-07T10:00:00"),
    ])
    return st


class TestApplyReview:
    def test_confirm_updates_status_and_keeps_opportunity(self, tmp_path):
        st = _seed(tmp_path)
        st.apply_review("pdd_1::taobao_1", confirm=True)
        pair = {p.pair_id: p for p in st.get_pairs()}["pdd_1::taobao_1"]
        assert pair.status == "confirmed"          # 人工确认 → 入池保留
        assert pair.verdict == "same" and pair.judge_reason  # 判定依据留存（FR-M5）
        assert len(st.get_opportunities()) == 1    # 机会不消失
        st.close()

    def test_reject_removes_opportunity(self, tmp_path):
        st = _seed(tmp_path)
        st.apply_review("pdd_1::taobao_1", confirm=False)
        pair = {p.pair_id: p for p in st.get_pairs()}["pdd_1::taobao_1"]
        assert pair.status == "rejected"
        assert st.get_opportunities() == []        # 榜单联动：依赖机会消失
        assert st.get_pairs(status="review_queue") == []  # 队列出队
        st.close()

    def test_review_queue_no_longer_lists_decided(self, tmp_path):
        st = _seed(tmp_path)
        st.apply_review("pdd_1::taobao_1", confirm=True)
        assert st.get_pairs(status="review_queue") == []
        st.close()

    def test_unknown_pair_raises(self, tmp_path):
        st = _seed(tmp_path)
        with pytest.raises(KeyError):
            st.apply_review("no::such", confirm=True)
        st.close()

    def test_only_review_queue_pairs_actionable(self, tmp_path):
        """已终态（rejected/auto）的对不允许复核操作，防重复/越权改写。"""
        st = _seed(tmp_path)
        with pytest.raises(ValueError):
            st.apply_review("pdd_1::taobao_9", confirm=True)   # 已 rejected
        st.close()


class TestAnnotationPersistence:
    def test_annotations_saved_for_both_verdicts(self, tmp_path):
        """标注留存（FR-W6）：确认/否决都写标注表，供回归评估复算。"""
        st = _seed(tmp_path)
        st.upsert_pairs([MatchPair(pair_id="pdd_1::taobao_2", src_id="pdd_1",
                                   dst_id="taobao_2", verdict="same", confidence=0.8,
                                   status="review_queue")])
        st.apply_review("pdd_1::taobao_1", confirm=False)
        st.apply_review("pdd_1::taobao_2", confirm=True)
        ann = st.get_annotations()
        by_pair = {a["pair_id"]: a for a in ann}
        assert by_pair["pdd_1::taobao_1"]["verdict"] == "different"
        assert by_pair["pdd_1::taobao_2"]["verdict"] == "same"
        assert all(a["created_at"] for a in ann)   # 时间戳留痕
        st.close()

    def test_annotations_survive_reopen(self, tmp_path):
        st = _seed(tmp_path)
        st.apply_review("pdd_1::taobao_1", confirm=True)
        st.close()
        st2 = Storage(tmp_path / "hitl.db")
        assert len(st2.get_annotations()) == 1
        st2.close()
