"""机会评分与策略生成（FR-O1/O3/O4/O5/O6）：四因子评分 + 囤货/代发/观察决策树。

技术方案 4.5：评分与策略均为确定性计算（可解释、可复算），四因子独立落库
供 Dashboard 下钻「这个机会为什么 87 分」；方案卡片的 LLM 展开在报告任务实现，
本模块产出结构化六要素执行清单模板（plan 的数据底座）。
"""

from __future__ import annotations

import math

from src.config import get_config
from src.models import Opportunity, Product


class OpportunityScorer:
    def __init__(self, config: dict | None = None):
        cfg = config or get_config()
        self.score_cfg = cfg["scoring"]
        self.strategy_cfg = cfg["strategy"]

    # ---------- FR-O1：四因子评分 ----------

    def score(self, opp: Opportunity, competition: int = 0) -> Opportunity:
        """score = norm_margin × risk_free × demand × (1 − competition_penalty)，就地写回。"""
        sc = self.score_cfg
        norm_margin = max(0.0, min(1.0, opp.margin / sc["margin_cap"]))
        demand = max(0.0, min(1.0, math.log10(1 + opp.est_monthly_sales) / sc["demand_log_base"]))
        risk_free = max(0.0, 1.0 - opp.risk_score)
        penalty = min(sc["competition_penalty_max"], competition / sc["competition_scale"])
        opp.score_factors = {
            "norm_margin": round(norm_margin, 6),
            "risk_free": round(risk_free, 6),
            "demand": round(demand, 6),
            "competition_penalty": round(penalty, 6),
            "competition": competition,
        }
        opp.score = round(norm_margin * risk_free * demand * (1 - penalty), 6)
        return opp

    def rank(self, opps: list[Opportunity], top_n: int | None = None) -> list[Opportunity]:
        """按综合分降序输出 Top-N（FR-O1）。"""
        ranked = sorted(opps, key=lambda o: o.score or 0.0, reverse=True)
        return ranked[:top_n] if top_n else ranked

    # ---------- FR-O3/O4/O5：策略决策树 ----------

    def decide_strategy(self, opp: Opportunity, src: Product | None = None) -> Opportunity:
        """阈值语义按测试计划 TC-O3-01/02 校准为含边界：月销 ≥300 / CV ≤0.2 / R_seller ≤0.3。
        代发线保持严格 <（0.5 即观察，TC-O5-01）。
        """
        sp = self.strategy_cfg["stockpile"]
        risk = opp.risk_detail or {}
        seller_risk = risk.get("seller", {}).get("score")
        cv = risk.get("price", {}).get("evidence", {}).get("cv")
        purchase = next((c.amount for c in opp.cost_items if c.key == "purchase_price"), 0.0)

        if seller_risk is None or cv is None:
            opp.strategy, detail = "watch", {
                "reason": "风险档案不完整（缺卖家分或价格 CV），暂列观察名单"}
        elif (opp.est_monthly_sales >= sp["monthly_sales_min"] and cv <= sp["cv_max"]
                and seller_risk <= sp["seller_risk_max"]):
            batch = max(1, round(opp.est_monthly_sales / 4 * sp["first_batch_weeks"]))
            budget = round(batch * purchase, 2)
            opp.strategy = "stockpile"
            detail = {
                "first_batch": batch,
                "reason": None,
                "checklist": {
                    "采购入口": self._entry(opp, src),
                    "上架定价": self._pricing(opp),
                    "首批量": f"{batch} 件（预估周销 × {sp['first_batch_weeks']}）",
                    "首批预算": f"¥{budget:.2f}（{batch} 件 × ¥{purchase:.2f}）",
                    "监控点": "采购价上涨 ≥10% 或链接缺货 → 告警；日销环比 −30% → 预警",
                    "复测条件": "首周转化率 < 1% → 降价 10% 复测；连续 2 周稳定出单 → 补货",
                },
            }
        elif seller_risk < self.strategy_cfg["dropship"]["seller_risk_max"]:
            opp.strategy = "dropship"
            detail = {
                "first_batch": None,
                "reason": None,
                "checklist": {
                    "采购入口": self._entry(opp, src),
                    "上架定价": self._pricing(opp),
                    "首批量": "按单代发（零库存试销）",
                    "首批预算": f"¥0 起（单件采购成本 ¥{purchase:.2f}，出单后垫付）",
                    "监控点": "代发履约超时或缺货 → 立即下架；纠纷 → 停单",
                    "复测条件": f"代发月销 ≥ {sp['monthly_sales_min']} 且零纠纷 → 转囤货"
                                f"（首批 = 周销 × {sp['first_batch_weeks']}）",
                },
            }
        else:
            opp.strategy = "watch"
            detail = {
                "reason": f"供应商风险 {seller_risk:.2f} ≥ "
                          f"{self.strategy_cfg['dropship']['seller_risk_max']}，不介入；"
                          "已加入价格与卖家动态监控",
                "checklist": {
                    "采购入口": self._entry(opp, src),
                    "上架定价": self._pricing(opp),
                    "首批量": "暂不采购",
                    "首批预算": "—",
                    "监控点": "周度复查卖家风险分与采购价",
                    "复测条件": "卖家风险 < 0.5 且价格 CV 收敛 → 重评",
                },
            }
        opp.strategy_detail = detail
        return opp

    # ---------- 清单要素 ----------

    @staticmethod
    def _entry(opp: Opportunity, src: Product | None) -> str:
        if src is not None:
            shop = src.seller.shop_name if src.seller else ""
            return f"{src.platform} {shop} ¥{src.price}（{src.product_id}）"
        return f"商品 {opp.src_product_id}（详情见匹配对）"

    @staticmethod
    def _pricing(opp: Opportunity) -> str:
        samples = (opp.profit_detail or {}).get("median_samples") or []
        basis = f"市场中位 × 0.95（样本 {len(samples)} 个：{samples}）" if samples else "市场对标"
        return f"¥{opp.sell_price}（{basis}）"
