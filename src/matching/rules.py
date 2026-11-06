"""匹配确定性规则层（FR-M1 融合 / FR-M2 硬约束 / FR-M3 同款多色 / FR-M4/5/6 路由）。

纯函数、无 IO、无 LLM——全部可离线 TDD。
"""

from __future__ import annotations

# FR-M2/FR-M3 边界：仅颜色为软属性（差异→同款多色规则）；工艺/场景/款式定义产品变体，属硬属性
SOFT_KEYS = {"color", "颜色"}

# 中文规格键 → 规范英文键；未映射的中文键丢弃（无法对齐比较）
SPEC_KEY_MAP = {
    "容量": "capacity", "型号": "model", "数量": "quantity", "材质": "material",
    "颜色": "color", "品牌": "brand", "接口": "interface", "功率": "power",
    "尺寸": "size", "折叠": "fold", "直径": "diameter", "涂层": "coating",
    "克重": "weight", "层数": "layers", "类型": "type", "续航": "battery_life",
    "长度": "length", "快充": "fast_charge", "版本": "version",
}

_UNIT_MAP = [
    ("毫升", "ml"), ("瓦特", "w"), ("厘米", "cm"), ("毫米", "mm"),
    ("克", "g"), ("瓦", "w"), ("米", "m"),
]


def normalize_attr_value(value: str) -> str:
    """单位同义归一：大小写/空格/单位别名（500ML=500ml=500毫升）。"""
    v = str(value).strip().lower().replace("×", "x").replace(" ", "")
    for cn, en in _UNIT_MAP:
        v = v.replace(cn, en)
    return v


def build_attrs(specs: dict | None, extracted: dict | None = None) -> dict:
    """specs（平台规格）+ extracted（LLM 抽取，可选）→ 规范属性字典。"""
    attrs: dict[str, str] = {}
    for k, v in {**(specs or {}), **(extracted or {})}.items():
        key = SPEC_KEY_MAP.get(k, k if str(k).isascii() else None)
        if key is None:
            continue
        normalized = normalize_attr_value(v)
        if normalized:
            attrs[key] = normalized
    return attrs


def attr_conflict(attrs_a: dict, attrs_b: dict) -> tuple[bool, str]:
    """FR-M2：任一关键属性（软性键除外）双方都有且归一后不同 → 冲突。缺失≠冲突。"""
    for key in set(attrs_a) & set(attrs_b) - SOFT_KEYS:
        if normalize_attr_value(attrs_a[key]) != normalize_attr_value(attrs_b[key]):
            return True, key
    return False, ""


def color_only_diff(attrs_a: dict, attrs_b: dict) -> bool:
    """FR-M3：仅颜色不同（其余关键属性一致，含单侧缺失视为未知一致）。"""
    hard_keys = (set(attrs_a) | set(attrs_b)) - SOFT_KEYS
    for key in hard_keys:
        va, vb = attrs_a.get(key), attrs_b.get(key)
        if va is not None and vb is not None and va != vb:
            return False
    ca, cb = attrs_a.get("color"), attrs_b.get("color")
    return ca is not None and cb is not None and ca != cb


def attr_similarity(attrs_a: dict, attrs_b: dict) -> float:
    """属性一致性 ∈ [0,1]：相同=1，不同=0，单侧缺失=0.5（未知），无交集=0.5。"""
    keys = set(attrs_a) | set(attrs_b)
    if not keys:
        return 0.5
    scores = []
    for key in keys:
        va, vb = attrs_a.get(key), attrs_b.get(key)
        if va is None or vb is None:
            scores.append(0.5)
        else:
            scores.append(1.0 if va == vb else 0.0)
    return sum(scores) / len(scores)


def fuse(sim_img: float | None, sim_txt: float | None, sim_attr: float | None,
         weights: dict) -> float | None:
    """FR-M1 融合：sim_final = Σ wᵢ·simᵢ；缺失模态按剩余权重再分配。"""
    parts = [(sim_img, weights["img"]), (sim_txt, weights["txt"]), (sim_attr, weights["attr"])]
    present = [(s, w) for s, w in parts if s is not None]
    if not present:
        return None
    total_w = sum(w for _, w in present)
    return sum(s * (w / total_w) for s, w in present)


def route(verdict: str | None, confidence: float | None, routing: dict | None = None) -> str:
    """FR-M4/5/6 置信度路由：different→rejected；≥auto_confirm→auto_confirmed；
    ∈[review_min, auto_confirm)→review_queue；<review_min→dropped。"""
    if routing is None:
        from src.config import get_config
        routing = get_config()["match"]["routing"]
    if verdict == "different":
        return "rejected"
    if confidence is None:
        return "dropped"
    if confidence >= routing["auto_confirm"]:
        return "auto_confirmed"
    if confidence >= routing["review_min"]:
        return "review_queue"
    return "dropped"
