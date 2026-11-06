"""模拟数据生成器（FR-E1 确定性 / FR-E2 构成 / FR-A2 故障注入 / FR-R4 价格序列）。

构造规则对齐技术方案 9.3：
- 每品类 7 组常规同款族（3~5 listings 跨平台，标题 SEO 改写、图片变体、平台价格带差异）
  + 前 6 品类各 1 组「异常价族」（8 淘宝密簇 + 1 拼多多钓鱼价，z ≤ −2.5）
  + 15 个独立填充品 + 2 对陷阱对（高相似非同款，hard 属性不同）
- 风险注入：每品类 1 个品牌变体词样本、6 个异常低价、8 个劣质卖家
- 全部商品携带 ground truth（gt_group_id / gt_tags），供 F1 / trap-FPR 评测
"""

from __future__ import annotations

import itertools
import random
import statistics
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from src.datagen.images import VARIANTS, render_listing_image
from src.models import Product, Seller

PLATFORMS = ("taobao", "pdd", "xianyu")
N_PERIODS = 7
PLATFORM_PRICE_FACTOR = {"pdd": (0.70, 0.85), "taobao": (0.95, 1.15), "xianyu": (0.60, 1.00)}

PREFIXES = ["【厂家直供】", "【包邮秒发】", "【现货直发】", "【爆款返场】", "【特惠清仓】", "【品质甄选】"]
SUFFIXES = ["现货运费险", "七天无理由", "仓库直发", "拍下秒发", "正品保障"]

CATEGORY_DEFS: dict[str, dict] = {
    "保温杯": dict(base=(15, 60), specs={"capacity": ["300ml", "350ml", "500ml", "650ml", "750ml"], "material": ["201不锈钢", "304不锈钢", "316不锈钢", "钛"], "shape": ["直身", "圆润", "带提手"], "color": ["黑色", "白色", "蓝色", "粉色", "绿色"]}, syn=["保温杯", "焖茶杯", "真空水杯"], hard="capacity"),
    "数据线": dict(base=(5, 25), specs={"length": ["0.5米", "1米", "1.5米", "2米", "3米"], "interface": ["Type-C", "Lightning", "USB-A", "双Type-C"], "快充": ["18W", "20W", "66W", "100W", "120W"]}, syn=["数据线", "充电线", "编织线"], hard="interface"),
    "收纳盒": dict(base=(10, 45), specs={"层数": ["1层", "2层", "3层", "4层", "5层"], "材质": ["塑料", "竹制", "帆布", "亚克力"], "容量": ["5L", "10L", "20L", "35L"], "场景": ["桌面", "抽屉", "车载", "浴室"]}, syn=["收纳盒", "整理箱", "置物箱"], hard="层数"),
    "手机壳": dict(base=(8, 35), specs={"model": ["iPhone13", "iPhone14", "iPhone15", "iPhone16", "华为Mate60", "华为Mate70", "小米14", "小米15"], "材质": ["液态硅胶", "磨砂壳", "凯夫拉", "皮革"], "工艺": ["纯色", "渐变", "插画"]}, syn=["手机壳", "保护壳", "防摔壳"], hard="model"),
    "蓝牙耳机": dict(base=(30, 120), specs={"version": ["蓝牙5.2", "蓝牙5.3", "蓝牙5.4"], "类型": ["入耳式", "半入耳", "骨传导", "头戴式"], "续航": ["20小时", "30小时", "40小时", "60小时"]}, syn=["蓝牙耳机", "无线耳机", "运动耳麦"], hard="类型"),
    "充电器": dict(base=(15, 70), specs={"power": ["20W", "30W", "33W", "45W", "67W", "100W", "120W"], "port": ["单口", "双口", "三口"], "协议": ["PD", "QC", "PPS"]}, syn=["充电器", "快充头", "氮化镓充电器"], hard="power"),
    "毛巾": dict(base=(6, 30), specs={"size": ["30×60cm", "34×76cm", "50×90cm", "70×140cm"], "克重": ["100g", "120g", "180g", "220g"], "材质": ["纯棉", "竹纤维", "纱布"]}, syn=["毛巾", "面巾", "浴巾"], hard="size"),
    "雨伞": dict(base=(12, 55), specs={"折叠": ["三折", "五折", "直杆", "自动"], "直径": ["95cm", "98cm", "105cm", "110cm"], "涂层": ["黑胶", "银胶", "无涂层"]}, syn=["雨伞", "晴雨伞", "折叠伞"], hard="折叠"),
}

BRAND_VARIANT_WORDS = {
    "保温杯": "膳魔师同款", "数据线": "倍思平替", "收纳盒": "无印良品风", "手机壳": "OtterBox同款",
    "蓝牙耳机": "AirPods平替", "充电器": "安克同款", "毛巾": "洁丽雅正品清仓", "雨伞": "天堂牌外贸尾单",
}

SHOP_NAME_A = ["优品", "臻选", "百汇", "恒达", "锦程", "悦享", "沃德", "晨光"]
SHOP_NAME_B = {"taobao": ["旗舰店", "专营店"], "pdd": ["官方店", "直营店"], "xianyu": ["闲置屋", "二手优选"]}


@dataclass
class Dataset:
    products: list[Product]
    fault_report: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


def _build_title(rng: random.Random, specs: dict, noun: str, idx: int) -> str:
    """同款族内品名固定、只轮换 SEO 前后缀（真实平台改写方式）；
    品类同义词（焖茶杯/真空水杯）只出现在不同款之间。"""
    prefix = PREFIXES[idx % len(PREFIXES)]
    suffix = SUFFIXES[(idx * 3) % len(SUFFIXES)]
    spec_str = " ".join(str(v) for v in specs.values())
    return f"{prefix}{spec_str}{noun} {suffix}"


def _make_seller(rng: random.Random, platform: str, bad: bool = False) -> Seller:
    if bad:
        return Seller(
            shop_name=f"新开{rng.choice(SHOP_NAME_A)}店",
            shop_age_months=rng.randint(1, 5),
            rating=round(rng.uniform(3.8, 4.4), 1),
            sales_30d=rng.randint(5, 200),
            dispute_rate=round(rng.uniform(0.025, 0.06), 4),
            review_img_ratio=round(rng.uniform(0.05, 0.2), 2),
        )
    return Seller(
        shop_name=f"{rng.choice(SHOP_NAME_A)}{rng.choice(SHOP_NAME_B[platform])}",
        shop_age_months=rng.randint(12, 96),
        rating=round(rng.uniform(4.5, 5.0), 1),
        sales_30d=rng.randint(100, 30000),
        dispute_rate=round(rng.uniform(0.001, 0.015), 4),
        review_img_ratio=round(rng.uniform(0.3, 0.8), 2),
    )


def _history(rng: random.Random, current: float, cluster: str) -> list[float]:
    sigma = {"low": 0.03, "high": 0.55, "tight": 0.01}[cluster]
    factors = [max(0.2, rng.gauss(1.0, sigma)) for _ in range(N_PERIODS - 1)] + [1.0]
    return [round(current * f, 2) for f in factors]


class _Ids:
    def __init__(self):
        self._c = Counter()

    def next(self, platform: str) -> str:
        self._c[platform] += 1
        return f"{platform}_{self._c[platform]:04d}"


def generate_dataset(
    seed: int = 42,
    with_images: bool = False,
    images_dir: Path | str | None = None,
    fault_injection: dict | None = None,
) -> Dataset:
    """生成模拟数据集。fault_injection={"platform": "pdd", "rate": 1.0} 模拟平台级采集失败。"""
    rng = random.Random(seed)
    ids = _Ids()
    products: list[Product] = []
    img_dir = Path(images_dir) if images_dir else None
    if with_images and img_dir:
        img_dir.mkdir(parents=True, exist_ok=True)

    def _add(category: str, platform: str, title: str, price: float, specs: dict,
             seller: Seller, gt_group_id: str, gt_tags: list[str], listing_idx: int,
             cluster: str, extra_brand_word: str | None = None) -> Product:
        product_id = ids.next(platform)
        extra: dict = {"price_history": _history(rng, price, cluster), "cluster": cluster}
        if extra_brand_word:
            extra["brand_word"] = extra_brand_word
        p = Product(
            product_id=product_id, platform=platform, title=title, price=round(price, 2),
            images=[], specs=dict(specs), seller=seller, category=category,
            extra=extra, source="mock",
            crawl_time=f"2026-11-06T{10 + (len(products) % 8):02d}:{(len(products) * 7) % 60:02d}:00+08:00",
            gt_group_id=gt_group_id, gt_tags=gt_tags,
        )
        if with_images and img_dir:
            variant = VARIANTS[listing_idx % len(VARIANTS)]
            path = img_dir / f"{product_id}.jpg"
            path.write_bytes(
                render_listing_image(f"{seed}:{product_id}", variant, extra_brand_word)
            )
            p.images = [str(path)]
        products.append(p)
        return p

    for cat_idx, (cat, cdef) in enumerate(CATEGORY_DEFS.items()):
        # 硬属性组合独占分配（颜色等软属性除外）：跨组必差 ≥1 硬属性 → 属性否决层可零成本
        # 分离真同款与不同款——ground truth 从商品内容可学习（评测有效性前提）。
        hard_names = [k for k in cdef["specs"] if k not in ("color", "颜色")]
        color_key = "color" if "color" in cdef["specs"] else ("颜色" if "颜色" in cdef["specs"] else None)
        color_pool = cdef["specs"].get(color_key, []) if color_key else []
        all_combos = list(itertools.product(*(cdef["specs"][k] for k in hard_names)))
        rng.shuffle(all_combos)
        used_combos: set[tuple] = set()

        def take_combo() -> tuple:
            for combo in all_combos:
                if combo not in used_combos:
                    used_combos.add(combo)
                    return combo
            raise RuntimeError(f"{cat} 硬属性组合空间耗尽（请扩选项池）")

        def full_specs(hard_combo: tuple, color: str) -> dict:
            specs = dict(zip(hard_names, hard_combo))
            if color_key:
                specs[color_key] = color
            return specs

        noun = cdef["syn"][0]

        # —— 常规同款族 ×7 ——
        for fam in range(7):
            hard_combo = take_combo()
            multi_color = color_pool and rng.random() < 0.4  # 40% 多色族（FR-M3 评测来源）
            fam_colors = rng.sample(color_pool, 2) if multi_color else [rng.choice(color_pool)] if color_pool else [None]
            base_price = rng.uniform(*cdef["base"])
            n = rng.randint(3, 5)
            fam_platforms = ["taobao", "pdd"] + (["xianyu"] if rng.random() < 0.6 else [])
            cluster = "high" if rng.random() < 0.25 else "low"
            gid = f"{cat}-fam{fam}"
            for idx in range(n):
                fam_specs = full_specs(hard_combo, fam_colors[idx % len(fam_colors)])
                plat = fam_platforms[idx % len(fam_platforms)]
                lo, hi = PLATFORM_PRICE_FACTOR[plat]
                price = base_price * rng.uniform(lo, hi) * rng.uniform(0.97, 1.03)
                tags: list[str] = []
                brand_word = None
                if fam == 0 and idx == 0:  # 每品类 1 个品牌风险样本
                    tags.append("brand_risk")
                    brand_word = BRAND_VARIANT_WORDS[cat]
                _add(cat, plat,
                     _build_title(rng, fam_specs, noun, idx) if not brand_word
                     else f"{PREFIXES[idx % 6]}{brand_word} " + _build_title(rng, fam_specs, noun, idx),
                     price, fam_specs, _make_seller(rng, plat), gid, tags, idx, cluster, brand_word)

        # —— 异常价族（前 6 品类）：8 淘宝密簇 + 1 拼多多钓鱼价 ——
        if cat_idx < 6:
            hard_combo = take_combo()
            fam_specs = full_specs(hard_combo, rng.choice(color_pool) if color_pool else None)
            base_price = rng.uniform(*cdef["base"])
            gid = f"{cat}-fam-anomaly"
            for idx in range(9):
                if idx < 8:
                    price = base_price * rng.uniform(0.98, 1.02)
                    tags = []
                else:
                    price = base_price * 0.30
                    tags = ["price_anomaly"]
                _add(cat, "taobao" if idx < 8 else "pdd",
                     _build_title(rng, fam_specs, noun, idx),
                     price, fam_specs, _make_seller(rng, "taobao" if idx < 8 else "pdd"),
                     gid, tags, idx, "tight")

        # —— 陷阱对 ×2：同硬组合仅 hard 属性不同 → 高相似非同款 ——
        for pair in range(2):
            hard = cdef["hard"]
            hard_i = hard_names.index(hard)
            base = take_combo()
            variant = None
            for v in cdef["specs"][hard]:
                cand = base[:hard_i] + (v,) + base[hard_i + 1:]
                if v != base[hard_i] and cand not in used_combos:
                    variant = cand
                    used_combos.add(cand)
                    break
            if variant is None:  # 组合空间不足时退化为重取基组
                variant = take_combo()
            base_price = rng.uniform(*cdef["base"])
            color = rng.choice(color_pool) if color_pool else None
            plat_pair = rng.sample(["taobao", "pdd", "xianyu"], 2)
            for side, (plat, combo) in enumerate(zip(plat_pair, [base, variant])):
                specs = full_specs(combo, color)
                _add(cat, plat,
                     _build_title(rng, specs, noun, side),
                     base_price * rng.uniform(0.95, 1.05),
                     specs, _make_seller(rng, plat),
                     f"{cat}-trap{pair}{'ab'[side]}", ["trap"], side, "low")

        # —— 独立填充品 ×15 ——
        for i in range(15):
            specs = full_specs(take_combo(), rng.choice(color_pool) if color_pool else None)
            plat = rng.choice(PLATFORMS)
            lo, hi = PLATFORM_PRICE_FACTOR[plat]
            bad = (i == 0 and cat_idx < 8)  # 每品类首个填充品注入劣质卖家
            _add(cat, plat,
                 _build_title(rng, specs, noun, i),
                 rng.uniform(*cdef["base"]) * rng.uniform(lo, hi),
                 specs, _make_seller(rng, plat, bad=bad),
                 f"{cat}-solo{i}", ["bad_seller"] if bad else [], i,
                 "low" if rng.random() < 0.9 else "high")

    # —— 故障注入（FR-A2）：模拟平台级采集失败 ——
    fault_report: list[dict] = []
    if fault_injection:
        plat, rate = fault_injection["platform"], float(fault_injection.get("rate", 1.0))
        pool = [p for p in products if p.platform == plat]
        k = round(len(pool) * rate)
        if k:
            rng_f = random.Random(f"{seed}:{plat}")
            dropped = {p.product_id for p in rng_f.sample(pool, k)}
            products = [p for p in products if p.product_id not in dropped]
            fault_report.append({"platform": plat, "reason": "simulated_collection_failure", "dropped": k})

    tag_counts = Counter(t for p in products for t in p.gt_tags)
    meta = {
        "seed": seed,
        "total": len(products),
        "per_platform": dict(Counter(p.platform for p in products)),
        "categories": len({p.category for p in products}),
        "families": sum(1 for g in _group_by(products).values() if len(g) >= 3),
        "tags": dict(tag_counts),
        "with_images": bool(with_images),
    }
    return Dataset(products=products, fault_report=fault_report, meta=meta)


def _group_by(products: list[Product]) -> dict[str, list[Product]]:
    groups: dict[str, list[Product]] = {}
    for p in products:
        groups.setdefault(p.gt_group_id or p.product_id, []).append(p)
    return groups
