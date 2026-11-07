"""利润计算引擎（FR-P1~P5）：竞争力定价 → 7 项成本分解 → 假设标记 → 月利估算 → 敏感度。

纯确定性计算（技术方案 4.3，规则引擎层，无 LLM）：
- FR-P1 全项成本：采购价/采购运费/发货运费/包装/平台佣金/支付手续费/预计推广费；
- FR-P2 目标售价 = median(销售平台同款在售价) × 竞争力系数，样本集随结果留存；
- FR-P3 未显式提供的费率 → 平台费率表/全局默认，对应成本项标记 assumption=True；
- FR-P4 margin ∈ [5%, 40%] 临界带内输出推广 ±2pp、售价 ±10% 利润区间与脆弱度；
- FR-P5 月销 = 销售平台同款 30 天销量 × 新店份额假设，口径写入明细。
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime

from src.config import get_config
from src.models import CostItem, MatchPair, Opportunity, Product


@dataclass
class ProfitResult:
    """单匹配对的利润计算结果（Opportunity 的利润侧字段 + 审计明细）。"""

    sell_price: float
    cost_items: list[CostItem]
    total_cost: float
    gross_profit: float
    margin: float
    est_monthly_sales: int
    est_monthly_profit: float
    detail: dict = field(default_factory=dict)  # median_samples/competitiveness_factor/sales_basis/sensitivity


class ProfitEngine:
    def __init__(self, config: dict | None = None):
        self.cfg = (config or get_config())["profit"]

    # ---------- 对外 ----------

    def calculate(
        self,
        src: Product,
        dst: Product,
        *,
        sell_price: float | None = None,
        sell_price_samples: list[float] | None = None,
        commission_rate: float | None = None,
        payment_rate: float | None = None,
        ad_rate: float | None = None,
        packaging_cost: float | None = None,
        shipping_in: float | None = None,
        shipping_out: float | None = None,
    ) -> ProfitResult:
        """src=低价采购侧、dst=高价销售侧。显式参数优先于费率表默认（FR-P3 标记假设值）。"""
        price, samples = self._sell_price(dst, sell_price, sell_price_samples)
        fees = self.cfg.get("platform_fees", {}).get(dst.platform, {})

        def _resolve(explicit, default):
            # 返回 (值, 是否假设)：显式传入 → 事实；落回默认 → 假设（FR-P3）
            if explicit is not None:
                return float(explicit), False
            return float(default), True

        comm, comm_a = _resolve(commission_rate, fees.get("commission", 0.0))
        pay, pay_a = _resolve(payment_rate, fees.get("payment", self.cfg["payment_rate_default"]))
        ad, ad_a = _resolve(ad_rate, fees.get("ad", self.cfg["ad_rate_default"]))
        pack, pack_a = _resolve(packaging_cost, self.cfg["packaging_cost"])
        ship_in, si_a = _resolve(shipping_in, self.cfg.get("shipping_in_default", 0.0))
        ship_out, so_a = _resolve(shipping_out, self.cfg.get("shipping_out_default", 0.0))

        items = [
            CostItem("purchase_price", "采购价", round(src.price, 4), False),  # 来自商品数据，非假设
            CostItem("shipping_in", "采购运费", round(ship_in, 4), si_a),
            CostItem("shipping_out", "发货运费", round(ship_out, 4), so_a),
            CostItem("packaging", "包装耗材", round(pack, 4), pack_a),
            CostItem("commission", "平台佣金", round(price * comm, 4), comm_a),
            CostItem("payment", "支付手续费", round(price * pay, 4), pay_a),
            CostItem("ad", "预计推广费", round(price * ad, 4), ad_a),
        ]
        total = round(sum(c.amount for c in items), 4)
        gross = round(price - total, 4)
        margin = gross / price if price > 0 else 0.0

        monthly, basis = self._monthly_sales(dst)
        detail = {
            "median_samples": [round(float(s), 2) for s in samples],
            "competitiveness_factor": float(self.cfg["competitiveness_factor"]),
            "sales_basis": basis,
            "sensitivity": self._sensitivity(price, items, comm, pay, ad, margin),
        }
        return ProfitResult(
            sell_price=price, cost_items=items, total_cost=total,
            gross_profit=gross, margin=margin,
            est_monthly_sales=monthly, est_monthly_profit=round(gross * monthly, 4),
            detail=detail,
        )

    def build_opportunity(self, pair: MatchPair, src: Product, dst: Product,
                          **params) -> Opportunity:
        """匹配对 → 机会实体（利润侧字段填齐；风险/评分/策略留给 T9/T11）。"""
        r = self.calculate(src, dst, **params)
        return Opportunity(
            opp_id=f"opp_{pair.pair_id}", pair_id=pair.pair_id,
            src_product_id=src.product_id, dst_product_id=dst.product_id,
            sell_price=r.sell_price, cost_items=r.cost_items,
            gross_profit=r.gross_profit, margin=r.margin,
            est_monthly_sales=r.est_monthly_sales,
            est_monthly_profit=r.est_monthly_profit,
            profit_detail=r.detail,
            created_at=datetime.now().isoformat(timespec="seconds"),
        )

    # ---------- 内部 ----------

    def _sell_price(self, dst: Product, explicit: float | None,
                    samples: list[float] | None) -> tuple[float, list[float]]:
        """FR-P2：显式售价 > 样本集中位数×竞争力系数；无样本以销售侧现价为样本。"""
        factor = float(self.cfg["competitiveness_factor"])
        if explicit is not None:
            return round(float(explicit), 2), [round(float(s), 2) for s in (samples or [])]
        pool = [float(p) for p in (samples if samples else [dst.price])]
        return round(statistics.median(pool) * factor, 2), pool

    def _monthly_sales(self, dst: Product) -> tuple[int, str]:
        """FR-P5：30 天销量 × 新店份额假设；口径字段随明细落库。"""
        share = float(self.cfg["new_seller_share"])
        sales_30d = dst.seller.sales_30d if dst.seller and dst.seller.sales_30d else None
        if sales_30d is None:
            return 0, "销售侧 30 天销量缺失，按 0 估算"
        return round(sales_30d * share), f"30d×{share:g}"

    def _sensitivity(self, price: float, items: list[CostItem],
                     comm: float, pay: float, ad: float, margin: float) -> dict | None:
        """FR-P4：临界带内机会的利润区间。固定成本=前 4 项（不随售价/推广费率变化）。"""
        lo, hi = self.cfg["margin_critical_band"]
        if not lo <= margin <= hi:
            return None
        pp = float(self.cfg["sensitivity"]["ad_rate_pp"])
        pct = float(self.cfg["sensitivity"]["sell_price_pct"])
        fixed = round(sum(c.amount for c in items[:4]), 4)

        def _profit(p: float, a: float) -> float:
            return round(p * (1 - comm - pay - a) - fixed, 4)

        out = {
            "profit_ad_up": _profit(price, ad + pp),
            "profit_ad_down": _profit(price, max(0.0, ad - pp)),  # 费率不为负
            "profit_price_up": _profit(price * (1 + pct), ad),
            "profit_price_down": _profit(price * (1 - pct), ad),
        }
        out["min_profit"] = min(out.values())
        out["fragility"] = "脆弱" if out["min_profit"] <= 0 else "稳健"
        out["perturbation"] = {"ad_rate_pp": pp, "sell_price_pct": pct}
        return out
