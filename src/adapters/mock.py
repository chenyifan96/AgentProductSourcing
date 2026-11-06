"""MockAdapter（FR-A1/A4）：把 T3 统一数据「反归一化」回各平台原始报文形态，
再走与真实适配器相同的 normalize 路径——采集链路的字段映射因此被测试真实覆盖。

数据质量约定（FR-A4）：
- 业务字段缺失 → None（specs / seller 指标），绝不编造默认值
- 价格缺失 → 整条剔除，写入 failed_items（reason=price_missing）
"""

from __future__ import annotations

import json

from src.adapters.base import CollectResult, PlatformAdapter, RawListing, collect_all  # noqa: F401
from src.models import Product, Seller

PLATFORM_TITLE_KEY = {"taobao": "auction_title", "pdd": "goods_name", "xianyu": "title"}


# ---------- 反归一化：统一 Product → 平台原始报文 ----------

def _native_id(p: Product) -> str:
    return p.product_id.split("_", 1)[1]


def _seller_fields(p: Product, keys: dict[str, str]) -> dict:
    """按平台报文键名输出卖家信息；seller 为空则不出 shop 键。"""
    if p.seller is None:
        return {}
    s = p.seller
    mapping = {
        "nick": s.shop_name, "mall_name": s.shop_name,
        "open_months": s.shop_age_months, "idle_months": s.shop_age_months,
        "rating": s.rating, "credit_score": s.rating,
        "sold_30d": s.sales_30d, "sales_30d": s.sales_30d,
        "dispute_rate": s.dispute_rate,
        "buyer_show_ratio": s.review_img_ratio, "review_img_ratio": s.review_img_ratio,
    }
    return {out: mapping[out] for out, src in keys.items() if mapping[out] is not None}


def _denorm_taobao(p: Product) -> dict:
    d = {
        "item_id": _native_id(p),
        "auction_title": p.title,
        "reserve_price": p.price,
        "pic_urls": p.images,
        "cat_name": p.category,
        "crawl_time": p.crawl_time,
    }
    if p.specs:
        d["sku_props"] = ";".join(f"{k}:{v}" for k, v in p.specs.items())
    shop = _seller_fields(p, {"nick": "shop_name", "open_months": "shop_age_months",
                              "rating": "rating", "sold_30d": "sales_30d",
                              "dispute_rate": "dispute_rate", "buyer_show_ratio": "review_img_ratio"})
    if shop:
        d["shop"] = shop
    if p.extra:
        d["extra_json"] = json.dumps(p.extra, ensure_ascii=False)
    ann = {"gt_group_id": p.gt_group_id, "gt_tags": list(p.gt_tags)}
    if any(ann.values()):
        d["mock_annotation"] = ann
    return d


def _denorm_pdd(p: Product) -> dict:
    d = {
        "goods_id": _native_id(p),
        "goods_name": p.title,
        "min_group_price": p.price,
        "thumb_url": p.images,
        "cat_name": p.category,
        "crawl_time": p.crawl_time,
    }
    if p.specs:
        d["goods_property"] = ",".join(f"{k} {v}" for k, v in p.specs.items())
    mall = _seller_fields(p, {"mall_name": "shop_name", "open_months": "shop_age_months",
                              "rating": "rating", "sales_30d": "sales_30d",
                              "dispute_rate": "dispute_rate", "review_img_ratio": "review_img_ratio"})
    if mall:
        d["mall"] = mall
    if p.extra:
        d["extra_json"] = json.dumps(p.extra, ensure_ascii=False)
    ann = {"gt_group_id": p.gt_group_id, "gt_tags": list(p.gt_tags)}
    if any(ann.values()):
        d["mock_annotation"] = ann
    return d


def _denorm_xianyu(p: Product) -> dict:
    d = {
        "item_id": _native_id(p),
        "title": p.title,
        "sold_price": p.price,
        "pic_urls": p.images,
        "cat_name": p.category,
        "crawl_time": p.crawl_time,
    }
    if p.specs:
        d["props"] = dict(p.specs)
    seller_info = _seller_fields(p, {"nick": "shop_name", "idle_months": "shop_age_months",
                                     "credit_score": "rating"})
    if seller_info:
        d["seller_info"] = seller_info
    if p.extra:
        d["extra_json"] = json.dumps(p.extra, ensure_ascii=False)
    ann = {"gt_group_id": p.gt_group_id, "gt_tags": list(p.gt_tags)}
    if any(ann.values()):
        d["mock_annotation"] = ann
    return d


_DENORM = {"taobao": _denorm_taobao, "pdd": _denorm_pdd, "xianyu": _denorm_xianyu}


# ---------- 归一化：平台原始报文 → 统一 Product ----------

def _fail(listing: RawListing, reason: str) -> dict:
    native_id = listing.data.get("item_id") or listing.data.get("goods_id")
    return {"platform": listing.platform, "native_id": native_id, "reason": reason}


def _parse_sku_props(s: str | None) -> dict | None:
    """淘宝 sku_props：『容量:500ml;材质:316不锈钢』→ dict；缺失/空 → None。"""
    if not s:
        return None
    out = {}
    for part in s.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out or None


def _parse_goods_property(s: str | None) -> dict | None:
    """拼多多 goods_property：『功率 67W,接口 双口』→ dict；缺失/空 → None。"""
    if not s:
        return None
    out = {}
    for part in s.split(","):
        if " " in part:
            k, v = part.split(" ", 1)
            out[k.strip()] = v.strip()
    return out or None


def _parse_extra(s: str | None) -> dict:
    if not s:
        return {}
    try:
        return json.loads(s)
    except ValueError:
        return {}


def _build(listing: RawListing, *, product_id: str, title: str, price_key: str,
           images_key: str, specs: dict | None, seller: Seller | None) -> Product:
    d = listing.data
    ann = d.get("mock_annotation") or {}
    return Product(
        product_id=product_id, platform=listing.platform,
        title=title, price=float(d[price_key]),
        images=list(d.get(images_key) or []),
        specs=specs, seller=seller,
        category=d.get("cat_name") or "",
        extra=_parse_extra(d.get("extra_json")),
        source="mock", crawl_time=d.get("crawl_time") or "",
        gt_group_id=ann.get("gt_group_id"), gt_tags=list(ann.get("gt_tags") or []),
    )


def _norm_taobao(listing: RawListing):
    d = listing.data
    if d.get("reserve_price") is None:
        return None, _fail(listing, "price_missing")
    seller = None
    if d.get("shop"):
        s = d["shop"]
        seller = Seller(
            shop_name=s.get("nick") or "",
            shop_age_months=s.get("open_months"),
            rating=s.get("rating"),
            sales_30d=s.get("sold_30d"),
            dispute_rate=s.get("dispute_rate"),
            review_img_ratio=s.get("buyer_show_ratio"),
        )
    p = _build(listing, product_id=f"taobao_{d.get('item_id', '')}",
               title=d.get("auction_title") or "", price_key="reserve_price",
               images_key="pic_urls", specs=_parse_sku_props(d.get("sku_props")),
               seller=seller)
    return p, None


def _norm_pdd(listing: RawListing):
    d = listing.data
    if d.get("min_group_price") is None:
        return None, _fail(listing, "price_missing")
    seller = None
    if d.get("mall"):
        s = d["mall"]
        seller = Seller(
            shop_name=s.get("mall_name") or "",
            shop_age_months=s.get("open_months"),
            rating=s.get("rating"),
            sales_30d=s.get("sales_30d"),
            dispute_rate=s.get("dispute_rate"),
            review_img_ratio=s.get("review_img_ratio"),
        )
    p = _build(listing, product_id=f"pdd_{d.get('goods_id', '')}",
               title=d.get("goods_name") or "", price_key="min_group_price",
               images_key="thumb_url", specs=_parse_goods_property(d.get("goods_property")),
               seller=seller)
    return p, None


def _norm_xianyu(listing: RawListing):
    d = listing.data
    if d.get("sold_price") is None:
        return None, _fail(listing, "price_missing")
    seller = None
    if d.get("seller_info"):
        s = d["seller_info"]
        # 闲鱼无纠纷率/月销/评价图占比 → None，不编造（FR-A4）
        seller = Seller(
            shop_name=s.get("nick") or "",
            shop_age_months=s.get("idle_months"),
            rating=s.get("credit_score"),
        )
    props = d.get("props") or None
    p = _build(listing, product_id=f"xianyu_{d.get('item_id', '')}",
               title=d.get("title") or "", price_key="sold_price",
               images_key="pic_urls", specs=props if props else None,
               seller=seller)
    return p, None


_NORMALIZE = {"taobao": _norm_taobao, "pdd": _norm_pdd, "xianyu": _norm_xianyu}


class MockAdapter(PlatformAdapter):
    """读 T3 数据集：初始化时反归一化成平台报文，search/normalize 走真实链路。"""

    def __init__(self, platform: str, products: list[Product]):
        if platform not in _DENORM:
            raise ValueError(f"未知平台: {platform}")
        self.platform = platform
        self._listings = [RawListing(platform, _DENORM[platform](p)) for p in products]

    def search(self, query: str | None = None) -> list[RawListing]:
        if query is None:
            return list(self._listings)
        title_key = PLATFORM_TITLE_KEY[self.platform]
        return [
            l for l in self._listings
            if query in (l.data.get(title_key) or "") or l.data.get("cat_name") == query
        ]

    def normalize(self, listing: RawListing) -> tuple[Product | None, dict | None]:
        return _NORMALIZE[self.platform](listing)
