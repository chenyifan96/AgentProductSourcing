"""T2 数据模型与存储层单元测试。

覆盖用例：TC-A1-04（模型字段完整）、TC-A1-05（DAO 读写往返）。
"""

import pytest

from src.models import CostItem, MatchPair, Opportunity, Product, Seller
from src.storage import Storage


def make_product(**over):
    base = dict(
        product_id="pdd_00123",
        platform="pdd",
        title="【厂家直供】316不锈钢保温杯 500ml 大容量",
        price=19.9,
        images=["https://img.example/1.jpg", "https://img.example/2.jpg"],
        specs={"brand": "无品牌", "material": "316不锈钢", "capacity": "500ml"},
        seller=Seller(
            shop_name="XX居家日用旗舰店",
            shop_age_months=36,
            rating=4.8,
            sales_30d=12000,
            dispute_rate=0.005,
            review_img_ratio=0.62,
        ),
        category="保温杯",
        extra={"free_shipping": True, "coupon": 3},
        source="mock",
        crawl_time="2026-11-06T12:00:00+08:00",
    )
    base.update(over)
    return Product(**base)


def make_opportunity(**over):
    base = dict(
        opp_id="opp-001",
        pair_id="pair-001",
        src_product_id="pdd_00123",
        dst_product_id="taobao_00456",
        sell_price=39.9,
        cost_items=[
            CostItem(key="purchase_price", label="采购价", amount=19.9, assumption=False),
            CostItem(key="commission", label="平台佣金", amount=0.24, assumption=True),
        ],
        gross_profit=13.2,
        margin=0.33,
        est_monthly_sales=300,
        est_monthly_profit=3960.0,
        risk_score=0.18,
        risk_detail={"brand": {"score": 0.0, "evidence": []}, "grade": "低"},
        score=0.87,
        score_factors={"norm_margin": 0.94, "demand": 0.83, "risk_free": 0.82, "competition": 0.9},
        strategy="stockpile",
        plan_md="### 机会 #1 ...",
        created_at="2026-11-06T12:30:00+08:00",
    )
    base.update(over)
    return Opportunity(**base)


class TestModels:
    def test_product_fields_complete(self):
        """FR-A1/TC-A1-04: Product 统一商品模型字段完整（技术方案 4.1）。"""
        p = make_product()
        assert p.platform in ("taobao", "pdd", "xianyu")
        assert p.title and p.price > 0 and p.images
        assert p.specs["capacity"] == "500ml"
        assert p.seller.shop_age_months == 36
        assert p.extra["coupon"] == 3
        assert p.source == "mock"

    def test_product_optional_fields_default(self):
        """FR-A1/TC-A1-04: 检索冗余与标注字段默认空，由 T3/T5 填充。"""
        p = make_product()
        assert p.phash is None
        assert p.img_emb is None
        assert p.txt_emb is None
        assert p.gt_group_id is None
        assert p.gt_tags == []

    def test_cost_item_assumption_flag(self):
        """FR-P3/TC-A1-04: 成本项结构含 assumption 标记位，默认 False。"""
        item = CostItem(key="commission", label="平台佣金", amount=0.24, assumption=True)
        assert item.assumption is True
        assert CostItem(key="x", label="x", amount=1.0).assumption is False

    def test_match_pair_fields(self):
        """FR-A1/TC-A1-04: MatchPair 字段对齐技术方案第 6 章。"""
        mp = MatchPair(
            pair_id="pair-001", src_id="pdd_00123", dst_id="taobao_00456",
            sim_img=0.92, sim_txt=0.85, sim_attr=1.0, sim_final=0.92,
            verdict="same", confidence=0.93, judge_reason="规格完全一致",
            status="auto",
        )
        assert mp.verdict in ("same", "similar", "different")
        assert mp.status in ("pending", "auto", "review", "rejected", "confirmed", "dropped")

    def test_opportunity_fields(self):
        """FR-O1/TC-A1-04: Opportunity 含成本明细/四因子/风险档案/策略字段。"""
        opp = make_opportunity()
        assert len(opp.cost_items) == 2
        assert opp.cost_items[1].assumption is True
        assert opp.strategy in ("stockpile", "dropship", "watch")
        assert set(opp.score_factors) == {"norm_margin", "demand", "risk_free", "competition"}


class TestStorage:
    @pytest.fixture()
    def db(self, tmp_path):
        s = Storage(tmp_path / "test.db")
        s.init_schema()
        return s

    def test_product_roundtrip(self, db):
        """FR-A1/TC-A1-05: Product 全字段（JSON/向量 BLOB/标注）写读往返一致。"""
        p = make_product(
            phash="e3a1f0c2b9d4a5f6",
            img_emb=b"\x00\x01\x02\xff",
            txt_emb=b"\xab\xcd",
            gt_group_id="fam-001",
            gt_tags=["trap"],
        )
        db.upsert_products([p])
        got = db.get_products()
        assert len(got) == 1
        assert got[0] == p

    def test_product_upsert_idempotent(self, db):
        """TC-A1-05: 同主键重复写为更新而非重复插入。"""
        db.upsert_products([make_product(price=19.9)])
        db.upsert_products([make_product(price=17.5)])  # 同 product_id，价格更新
        got = db.get_products()
        assert len(got) == 1 and got[0].price == 17.5

    def test_product_filter(self, db):
        """TC-A1-05: 按平台/类目过滤。"""
        db.upsert_products([
            make_product(product_id="pdd_1", platform="pdd", category="保温杯"),
            make_product(product_id="taobao_1", platform="taobao", category="保温杯"),
            make_product(product_id="pdd_2", platform="pdd", category="数据线"),
        ])
        assert {p.product_id for p in db.get_products(platform="pdd")} == {"pdd_1", "pdd_2"}
        assert {p.product_id for p in db.get_products(category="保温杯")} == {"pdd_1", "taobao_1"}

    def test_pair_roundtrip(self, db):
        """TC-A1-05: MatchPair 写读往返（含 None 字段保真）。"""
        mp = MatchPair(
            pair_id="pair-001", src_id="pdd_1", dst_id="taobao_1",
            sim_img=0.92, sim_txt=None, sim_attr=1.0, sim_final=0.90,
            verdict="same", confidence=0.93, judge_reason="规格一致",
            status="auto",
        )
        db.upsert_pairs([mp])
        got = db.get_pairs()[0]
        assert got == mp

    def test_pair_status_filter(self, db):
        """TC-A1-05: 按状态过滤（HITL 复核队列取数）。"""
        db.upsert_pairs([
            MatchPair(pair_id="p1", src_id="a", dst_id="b", status="auto"),
            MatchPair(pair_id="p2", src_id="a", dst_id="c", status="review"),
        ])
        review = db.get_pairs(status="review")
        assert [mp.pair_id for mp in review] == ["p2"]

    def test_opportunity_roundtrip_and_order(self, db):
        """FR-O1/TC-A1-05: Opportunity 往返一致且按 score 降序读取。"""
        opps = [
            make_opportunity(opp_id="o1", score=0.5),
            make_opportunity(opp_id="o2", score=0.9),
            make_opportunity(opp_id="o3", score=0.7),
        ]
        db.upsert_opportunities(opps)
        got = db.get_opportunities()
        assert [o.opp_id for o in got] == ["o2", "o3", "o1"]
        assert got[0] == opps[1]  # 全字段往返一致
        assert got[0].cost_items[1].assumption is True

    def test_opportunity_top_n(self, db):
        """TC-A1-05: Top-N 截断（报告页取数）。"""
        db.upsert_opportunities([
            make_opportunity(opp_id=o, score=s)
            for o, s in [("o1", 0.5), ("o2", 0.9), ("o3", 0.7)]
        ])
        assert [o.opp_id for o in db.get_opportunities(top_n=2)] == ["o2", "o3"]
