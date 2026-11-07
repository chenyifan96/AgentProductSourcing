"""T16 HITL 复核回路集成测试（TC-W6-01）。

两个层级：
1. test_review_roundtrip：存储层回路——否决后机会从榜单消失、确认后保留入池、标注留存
2. test_ui_button_roundtrip：Streamlit AppTest 点按钮，界面操作直通数据库
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.dashboard import data as D
from src.models import CostItem, MatchPair, Opportunity, Product, Seller
from src.storage import Storage


def _seed(db_path: Path) -> None:
    st = Storage(db_path)
    st.init_schema()
    st.upsert_products([
        Product(product_id="pdd_1", platform="pdd", title="保温杯 500ml 黑", price=30.0,
                specs={}, seller=Seller(shop_name="A店"), category="保温杯",
                gt_group_id="g1", gt_tags=[]),
        Product(product_id="taobao_1", platform="taobao", title="保温杯 500ml 黑色", price=50.0,
                specs={}, seller=Seller(shop_name="B店"), category="保温杯",
                gt_group_id="g1", gt_tags=[]),
    ])
    st.upsert_pairs([MatchPair(pair_id="pdd_1::taobao_1", src_id="pdd_1", dst_id="taobao_1",
                               sim_final=0.72, verdict="same", confidence=0.82,
                               judge_reason="规格一致，仅营销词不同",
                               status="review_queue")])
    st.upsert_opportunities([
        Opportunity(opp_id="opp_pdd_1::taobao_1", pair_id="pdd_1::taobao_1",
                    src_product_id="pdd_1", dst_product_id="taobao_1", sell_price=47.5,
                    cost_items=[CostItem(key="purchase_price", label="采购价", amount=30.0)],
                    gross_profit=10.0, margin=0.21, est_monthly_sales=100,
                    est_monthly_profit=1000.0, score=0.5, strategy="watch",
                    created_at="2026-11-07T10:00:00")])
    st.close()


class TestReviewRoundtrip:
    def test_review_roundtrip(self, tmp_path):
        """TC-W6-01：否决→机会消失；确认→入池保留；标注两种裁决都留存。"""
        db = tmp_path / "roundtrip.db"
        _seed(db)

        # --- 否决分支 ---
        st = Storage(db)
        st.apply_review("pdd_1::taobao_1", confirm=False)
        st.close()
        st = Storage(db)
        assert D.opportunity_rows(st) == [], "否决后对应机会应从榜单消失"
        assert D.review_queue(st) == [], "已裁决对应出队"
        ann = st.get_annotations()
        assert ann and ann[-1]["verdict"] == "different"
        st.close()

        # --- 确认分支（重新种一对） ---
        st = Storage(db)
        st.upsert_pairs([MatchPair(pair_id="pdd_1::taobao_1", src_id="pdd_1",
                                   dst_id="taobao_1", sim_final=0.72, verdict="same",
                                   confidence=0.82, judge_reason="规格一致",
                                   status="review_queue")])
        st.upsert_opportunities([
            Opportunity(opp_id="opp_pdd_1::taobao_1", pair_id="pdd_1::taobao_1",
                        src_product_id="pdd_1", dst_product_id="taobao_1", sell_price=47.5,
                        gross_profit=10.0, margin=0.21, score=0.5, strategy="watch",
                        created_at="2026-11-07T10:00:00")])
        st.apply_review("pdd_1::taobao_1", confirm=True)
        opps = D.opportunity_rows(st)
        assert len(opps) == 1 and opps[0].pair_id == "pdd_1::taobao_1", "确认后入池保留"
        verdicts = {a["verdict"] for a in st.get_annotations()}
        assert verdicts == {"different", "same"}
        st.close()


class TestUIButtonRoundtrip:
    def test_ui_button_roundtrip(self, tmp_path):
        """界面按钮 → 数据库：点「❌ 不是」后机会消失、标注写入（AppTest 无头）。"""
        pytest.importorskip("streamlit")
        from streamlit.testing.v1 import AppTest

        db = tmp_path / "ui.db"
        _seed(db)

        app_path = Path(__file__).resolve().parents[2] / "src" / "dashboard" / "app.py"
        at = AppTest.from_file(str(app_path), default_timeout=60)
        at.run()
        at.text_input[0].set_value(str(db)).run()      # 侧栏切到临时库
        at.radio[0].set_value("👀 复核队列").run()
        assert not at.exception, at.exception

        reject = [b for b in at.button if b.label == "❌ 不是"]
        assert reject, "复核卡片应有否决按钮"
        reject[0].click().run()
        assert not at.exception, at.exception

        st = Storage(db)
        assert D.opportunity_rows(st) == []
        assert st.get_annotations()[-1]["verdict"] == "different"
        # 界面回到空态
        assert any("没有需要你确认" in s.value for s in at.success)
        st.close()
