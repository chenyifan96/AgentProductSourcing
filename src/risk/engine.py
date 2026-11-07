"""风险评估引擎（FR-R1~R7）：品牌侵权 / 价格异常 / 供应商资质 三维独立打分。

技术方案 4.4：任何一类 ≥ 0.8 一票否决（FR-R2），否则 0.4/0.35/0.25 加权合成（FR-R7）；
等级 <0.3 低 / [0.3,0.6) 中 / ≥0.6 高（高风险机会在 T11 评分层剔除出推荐池）。
纯规则引擎，可解释（每个分数携带原始值/阈值/权重明细）；LLM 灰区抽检为预留位。
"""

from __future__ import annotations

import math
import statistics

from src.config import get_config
from src.models import Product
from src.risk.lexicon import find_brand_hit, iter_brand_hits

_LABELS = {"brand": "品牌", "price": "价格", "seller": "供应商"}
# 型号/适配字段：品牌词出现在其值内部属「兼容性描述」（iPhone13 手机壳 ≠ 假冒苹果），
# 与「侵权主张」（OtterBox同款 手机壳 = 假冒 OtterBox）区分，避免整品类误杀（FR-R6）
_COMPAT_SPEC_KEYS = {"model", "型号", "适配", "适用"}


def composite(brand: float, price: float, seller: float, weights: dict) -> float:
    """FR-R7：加权综合风险分（默认 0.40/0.35/0.25）。"""
    return (weights["brand"] * brand + weights["price"] * price
            + weights["seller"] * seller)


def grade(score: float, bands: dict | None = None) -> str:
    """FR-R7：风险等级（默认 <0.3 低 / [0.3,0.6) 中 / ≥0.6 高）。"""
    b = bands or get_config()["risk"]["grade_bands"]
    if score < b["low"]:
        return "低"
    if score < b["high"]:
        return "中"
    return "高"


def veto_check(brand: float, price: float, seller: float, threshold: float) -> tuple[bool, str | None]:
    """FR-R2：任一维 ≥ 否决线 → (True, 原因)；否则 (False, None)。"""
    for key, score in (("brand", brand), ("price", price), ("seller", seller)):
        if score >= threshold:
            return True, f"{_LABELS[key]}风险 {score:.2f} ≥ 否决线 {threshold}，一票否决"
    return False, None


class RiskEngine:
    def __init__(self, config: dict | None = None):
        self.cfg = (config or get_config())["risk"]

    # ---------- 对外 ----------

    def assess(self, src: Product, dst: Product, group_prices: list[float]) -> dict:
        """评估一条采购路线：src=采购侧（卖家/价格风险主体），dst=销售侧（品牌联检）。

        group_prices = 同款组「全部成员」在售价（含采购价自身）——单点价格无法判
        异常，同款组分布即风险上下文（技术方案 4.4.2）。分布必须含自身：合法的跨
        平台价差（拼多多天然低 15~30%）会稀释进标准差（实测正常族 z ≥ −1.6），
        而 0.3 倍钓鱼价仍冲破 z ≤ −2（实测异常族 z ≈ −2.8）——若用「其他成员」
        分布，所有低价侧采购都会被误判假货。注意 z 触发要求组规模 n ≥ 5
        （单离群点 |z| 上限 = √(n−1)）。
        返回即 Opportunity.risk_detail 的完整结构。
        """
        brand = self._brand_risk(src, dst)
        price = self._price_risk(src, group_prices)
        seller = self._seller_risk(src)
        score = composite(brand["score"], price["score"], seller["score"], self.cfg["weights"])
        vetoed, reason = veto_check(brand["score"], price["score"], seller["score"],
                                    self.cfg["veto_threshold"])
        return {
            "brand": brand, "price": price, "seller": seller,
            "risk_score": round(score, 4), "grade": grade(score, self.cfg["grade_bands"]),
            "vetoed": vetoed, "veto_reason": reason,
        }

    # ---------- R1/R6：品牌 ----------

    def _brand_risk(self, src: Product, dst: Product) -> dict:
        """标题/属性（含采购与销售两侧）词库命中 → 1.0；适配型号豁免；未命中 → 0.0。"""
        for side, p in (("src", src), ("dst", dst)):
            specs = p.specs or {}
            compat_vals = [str(v).lower() for k, v in specs.items()
                           if k in _COMPAT_SPEC_KEYS and v]
            hit = self._title_hit(p.title, compat_vals)
            if hit:
                return {"score": 1.0, "evidence": {
                    "term": hit[0], "canonical": hit[1], "side": side, "field": "title"}}
            for key, value in specs.items():
                if isinstance(value, str) and key not in _COMPAT_SPEC_KEYS:
                    hit = find_brand_hit(value)
                    if hit:
                        return {"score": 1.0, "evidence": {
                            "term": hit[0], "canonical": hit[1],
                            "side": side, "field": f"specs.{key}"}}
        return {"score": 0.0, "evidence": {}}

    @staticmethod
    def _title_hit(title: str, compat_vals: list[str]) -> tuple[str, str] | None:
        """标题扫描：命中点若完整位于适配型号串覆盖区间内 → 豁免该命中。"""
        if not title:
            return None
        lowered = title.lower()
        spans: list[tuple[int, int]] = []
        for cv in compat_vals:
            start = 0
            while (i := lowered.find(cv, start)) != -1:
                spans.append((i, i + len(cv)))
                start = i + 1
        for i, term, canonical in iter_brand_hits(title):
            if not any(s <= i and i + len(term) <= e for s, e in spans):
                return term, canonical
        return None

    # ---------- R3/R4：价格 ----------

    def _price_risk(self, src: Product, group_prices: list[float]) -> dict:
        cfg = self.cfg["price"]
        prices = [float(p) for p in group_prices]
        n = len(prices)
        mean = statistics.mean(prices) if n else None
        std = statistics.pstdev(prices) if n >= 2 else None
        z = ((src.price - mean) / std) if (mean is not None and std and std > 0) else None
        sorted_prices = sorted(prices)
        # 小样本 P5 退化为组最小值附近；n≥20 时趋近真实 5% 分位
        p5 = sorted_prices[max(0, math.ceil(0.05 * n) - 1)] if n else None

        history = src.extra.get("price_history") or []
        cv = (statistics.pstdev(history) / statistics.mean(history)) if len(history) >= 2 else None

        score, flags = 0.0, []
        z_fired = z is not None and z <= cfg["z_low"]
        p5_fired = cfg.get("p5_floor", True) and p5 is not None and src.price < p5
        if z_fired or p5_fired:
            score = 0.9
            flags.append("异常低价，疑似假货/骗局")
        elif z is not None and z >= 2:
            score = 0.3
            flags.append("采购价无优势")  # 不是坑，但没肉
        if cv is not None and cv > cfg["cv_unstable"]:
            score = min(1.0, score + 0.4)
            flags.append("价格不稳")  # FR-R4 叠加

        return {"score": round(score, 4), "evidence": {
            "group_prices": prices, "n": n, "mean": mean, "std": std, "z": z,
            "p5": p5, "cv": round(cv, 4) if cv is not None else None,
            "history_n": len(history), "flags": flags,
        }}

    # ---------- R5：供应商资质 ----------

    # (字段, 权重, 归一函数：原始值 → [0,1] 资质优良度)
    _INDICATORS = (
        ("shop_age_months", 0.20, lambda v: 0.0 if v < 6 else min(1.0, v / 60)),
        ("rating", 0.20, lambda v: max(0.0, min(1.0, (v - 3.5) / 1.5))),
        ("sales_30d", 0.20, lambda v: min(1.0, v / 10000)),
        ("dispute_rate", 0.25, lambda v: max(0.0, 1.0 - v / 0.03)),  # 负向
        ("review_img_ratio", 0.15, lambda v: min(1.0, v / 0.5)),
    )

    def _seller_risk(self, src: Product) -> dict:
        """R_seller = 1 − Σ 权重·归一资质；纠纷率 >2% 直接抬到 ≥0.7（技术方案 4.4.3）。"""
        s = src.seller
        if s is None:
            return {"score": 0.5, "evidence": {"note": "卖家信息缺失，保守取中性分 0.5",
                                               "indicators": {}}}
        indicators, qualified = {}, 0.0
        for name, weight, norm in self._INDICATORS:
            raw = getattr(s, name)
            value = norm(raw) if raw is not None else 0.0
            indicators[name] = {"value": raw, "norm": round(value, 4), "weight": weight}
            qualified += weight * value
        score = 1.0 - qualified
        floor = s.dispute_rate is not None and s.dispute_rate > 0.02
        if floor:
            score = max(score, 0.7)
        return {"score": round(score, 4), "evidence": {
            "indicators": indicators, "dispute_floor_applied": floor}}
