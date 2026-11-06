"""T4 平台适配器先行测试（FR-A1 归一化 / FR-A4 数据质量约定 / FR-A2 单平台故障隔离）。

对应 test-plan：TC-A1-01/02/03、TC-A4-01/02/03。
"""

from __future__ import annotations

import pytest

from src.adapters import (
    CollectResult,
    MockAdapter,
    PlatformAdapter,
    RawListing,
    collect_all,
)
from src.datagen.generator import generate_dataset
from src.models import PLATFORMS, Product


@pytest.fixture(scope="module")
def ds():
    return generate_dataset(seed=42)


# ---------- TC-A1-01：数据集加载与全平台采集 ----------

class TestCollectAll:
    def test_roundtrip_from_dataset(self, ds):
        adapters = [
            MockAdapter(pl, [p for p in ds.products if p.platform == pl])
            for pl in PLATFORMS
        ]
        res = collect_all(adapters)
        assert isinstance(res, CollectResult)
        assert len(res.products) >= 400
        assert {p.platform for p in res.products} == set(PLATFORMS)
        assert len({p.category for p in res.products}) == 8
        ids = [p.product_id for p in res.products]
        assert len(ids) == len(set(ids)), "商品 ID 跨平台不重复"
        # TC-A4-03：系统字段必填
        assert all(p.source == "mock" for p in res.products)
        assert all(p.crawl_time for p in res.products)
        # 标注随采集链路保留（评测依赖）
        assert any(p.gt_group_id for p in res.products)

    def test_query_filters(self, ds):
        ad = MockAdapter("taobao", [p for p in ds.products if p.platform == "taobao"])
        all_listings = ad.search()
        some = ad.search(query="保温杯")
        assert 0 < len(some) < len(all_listings)
        assert all("保温杯" in (l.data.get("auction_title") or "") or l.data.get("cat_name") == "保温杯" for l in some)


# ---------- TC-A1-02：淘宝原始字段 → 统一 schema ----------

class TestTaobaoNormalize:
    def _raw(self, **override):
        raw = {
            "item_id": "0099",
            "auction_title": "316不锈钢保温杯",
            "reserve_price": 29.9,
            "pic_urls": ["http://img/1.jpg", "http://img/2.jpg"],
            "sku_props": "容量:500ml;材质:316不锈钢",
            "cat_name": "保温杯",
            "shop": {"nick": "优品旗舰店", "open_months": 36, "rating": 4.8,
                     "sold_30d": 1200, "dispute_rate": 0.01, "buyer_show_ratio": 0.5},
            "crawl_time": "2026-11-06T10:00:00+08:00",
        }
        raw.update(override)
        return RawListing("taobao", raw)

    def test_field_mapping(self):
        p, failure = MockAdapter("taobao", []).normalize(self._raw())
        assert failure is None
        assert p.product_id == "taobao_0099"
        assert p.platform == "taobao"
        assert p.title == "316不锈钢保温杯"
        assert p.price == 29.9
        assert p.images == ["http://img/1.jpg", "http://img/2.jpg"]
        assert p.specs == {"容量": "500ml", "材质": "316不锈钢"}
        assert p.category == "保温杯"
        assert p.seller.shop_name == "优品旗舰店"
        assert p.seller.shop_age_months == 36
        assert p.seller.rating == 4.8
        assert p.seller.sales_30d == 1200
        assert p.seller.dispute_rate == 0.01
        assert p.seller.review_img_ratio == 0.5
        assert p.crawl_time == "2026-11-06T10:00:00+08:00"


# ---------- TC-A1-03：拼多多 / 闲鱼归一化 ----------

class TestPddXianyuNormalize:
    def test_pdd(self):
        listing = RawListing("pdd", {
            "goods_id": "0123", "goods_name": "充电器 67W",
            "min_group_price": 39.9, "thumb_url": ["http://img/p.jpg"],
            "goods_property": "功率 67W,接口 双口",
            "cat_name": "充电器",
            "mall": {"mall_name": "恒达直营店", "open_months": 24, "rating": 4.9,
                     "sales_30d": 8000, "dispute_rate": 0.005, "review_img_ratio": 0.6},
            "crawl_time": "2026-11-06T11:00:00+08:00",
        })
        p, failure = MockAdapter("pdd", []).normalize(listing)
        assert failure is None
        assert p.product_id == "pdd_0123"
        assert p.price == 39.9
        assert p.specs == {"功率": "67W", "接口": "双口"}
        assert p.seller.shop_name == "恒达直营店"
        assert p.seller.sales_30d == 8000

    def test_xianyu(self):
        listing = RawListing("xianyu", {
            "item_id": "0456", "title": "九成新蓝牙耳机",
            "sold_price": 55.0, "pic_urls": ["http://img/x.jpg"],
            "props": {"类型": "入耳式"}, "cat_name": "蓝牙耳机",
            "seller_info": {"nick": "闲置屋小王", "idle_months": 10, "credit_score": 4.7},
            "crawl_time": "2026-11-06T12:00:00+08:00",
        })
        p, failure = MockAdapter("xianyu", []).normalize(listing)
        assert failure is None
        assert p.product_id == "xianyu_0456"
        assert p.price == 55.0
        assert p.specs == {"类型": "入耳式"}
        # 闲鱼无纠纷率/月销/评价图占比 → 映射为 None，不编造（FR-A4）
        assert p.seller.shop_name == "闲置屋小王"
        assert p.seller.shop_age_months == 10
        assert p.seller.rating == 4.7
        assert p.seller.dispute_rate is None
        assert p.seller.sales_30d is None
        assert p.seller.review_img_ratio is None


# ---------- TC-A4-01/02：数据质量约定 ----------

class TestDataQuality:
    def test_missing_specs_null(self):
        listing = RawListing("taobao", {
            "item_id": "1", "auction_title": "无规格商品", "reserve_price": 10.0,
            "shop": {"nick": "店"}, "crawl_time": "t",
        })
        p, failure = MockAdapter("taobao", []).normalize(listing)
        assert failure is None
        assert p.specs is None, "规格缺失 → null，不编造默认值"

    def test_price_missing_dropped(self):
        ad = MockAdapter("taobao", [])
        listings = [
            RawListing("taobao", {"item_id": str(i), "auction_title": f"商品{i}",
                                  "shop": {"nick": "店"}, "crawl_time": "t"})
            for i in range(3)
        ]
        products, failed = [], []
        for l in listings:
            p, f = ad.normalize(l)
            (products.append(p) if p else failed.append(f))
        assert products == []
        assert len(failed) == 3
        assert all(f["reason"] == "price_missing" for f in failed)
        assert all(f["platform"] == "taobao" for f in failed)


# ---------- FR-A2：单平台故障隔离 ----------

class TestPlatformGap:
    def test_one_platform_fails_others_continue(self, ds):
        pdd_products = [p for p in ds.products if p.platform == "pdd"][:5]

        class ExplodingAdapter(PlatformAdapter):
            platform = "taobao"

            def search(self, query=None):
                raise RuntimeError("simulated_api_timeout")

            def normalize(self, listing):
                raise NotImplementedError

        res = collect_all([ExplodingAdapter(), MockAdapter("pdd", pdd_products)])
        assert len(res.products) == 5
        assert all(p.platform == "pdd" for p in res.products)
        assert len(res.platform_errors) == 1
        assert res.platform_errors[0]["platform"] == "taobao"
        assert "timeout" in res.platform_errors[0]["error"]


# ---------- 构造校验 ----------

class TestContracts:
    def test_mock_adapter_is_platform_adapter(self):
        assert isinstance(MockAdapter("pdd", []), PlatformAdapter)

    def test_normalize_returns_product_or_failure(self, ds):
        ad = MockAdapter("taobao", [p for p in ds.products if p.platform == "taobao"])
        listing = ad.search()[0]
        p, f = ad.normalize(listing)
        assert isinstance(p, Product) and f is None
