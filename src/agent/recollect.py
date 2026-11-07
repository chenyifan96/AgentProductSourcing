"""自纠错补充采集（FR-W2/W3，技术方案 5.3 反思与重试）。

- 触发：采购候选的最佳匹配对 sim_final ∈ [0.5, 0.7)（差一点够着）且
  预估毛利率 > 25%（值得再花一次采集成本）且补采预算未耗尽（≤2 次）
- 动作：LLM 改写关键词（同义词/规格词补全）→ 定向补采 → 重跑匹配
- 止损：预算耗尽仍未合格 → 该候选进「证据不足放弃」清单（FR-W3，
  Agent 知道自己不知道什么，比硬给低置信结果更重要）
"""

from __future__ import annotations

import re

from src.config import get_config
from src.models import MatchPair, Product

CONFIRMED = ("auto_confirmed", "review_queue")

# 兜底改写：从标题提取规格词（数量+单位），LLM 不可用时保证补采仍可进行
_SPEC_TOKEN = re.compile(r"[\d.]+\s*(?:ml|L|g|kg|mm|cm|寸|瓦|W|mAh|英寸|支|个|包|块|条)")


def est_margin(src_price: float, dst_price: float) -> float:
    """预估毛利率（廉价代理，不进成本模型）：(售价−采购价)/售价。"""
    if dst_price <= 0:
        return -1.0
    return (float(dst_price) - float(src_price)) / float(dst_price)


def find_triggers(pairs: list[MatchPair], products: dict[str, Product],
                  config: dict) -> list[dict]:
    """扫描匹配结果，返回满足补采三条件（毛利/带宽）的候选清单。

    带宽与毛利线来自配置（match.trap_margin_band / agent.recollect_margin_min）；
    预算条件在路由层判定（route_after_match）。
    """
    band = config["match"]["trap_margin_band"]
    margin_min = config["agent"].get("recollect_margin_min", 0.25)
    pending = []
    for m in pairs:
        if m.sim_final is None or not (band[0] <= m.sim_final < band[1]):
            continue
        src, dst = products.get(m.src_id), products.get(m.dst_id)
        if src is None or dst is None:
            continue
        margin = est_margin(src.price, dst.price)
        if margin <= margin_min:
            continue
        pending.append({"pair_id": m.pair_id, "src_id": m.src_id, "dst_id": m.dst_id,
                        "sim_final": round(m.sim_final, 4),
                        "margin_est": round(margin, 4), "title": src.title})
    return pending


def route_after_match(state: dict) -> str:
    """match 后路由：ok | need_more_data | dead_end。

    - 有待补候选且预算未耗尽 → need_more_data（回 collect 换词补采）
    - 预算耗尽仍无任何合格匹配 → dead_end（短路直报，FR-W3 止损）
    - 预算耗尽但其余候选已确认 → ok（弃案进清单，正常流程继续——FR-W3 按候选放弃）
    """
    pending = state.get("pending_recollect") or []
    if not pending:
        return "ok"
    max_retry = get_config()["agent"]["max_recollect"]
    if state.get("retry_count", 0) < max_retry:
        return "need_more_data"
    has_confirmed = any(m.verdict == "same" and m.status in CONFIRMED
                        for m in state.get("pairs", []))
    return "ok" if has_confirmed else "dead_end"


def rewrite_keywords(llm, pending: list[dict], base: list[str]) -> tuple[list[str], str]:
    """改写关键词：LLM 同义词/规格补全（低档模型，NFR-3 分档）。

    失败降级 → 从候选标题确定性提取规格词（fallback），保证补采不因 LLM 故障卡死。
    返回 (新关键词列表, "llm"|"fallback")。
    """
    titles = [p["title"] for p in pending if p.get("title")]
    prompt = (
        "以下是跨平台选品中「疑似同款但匹配证据不足」的商品标题，"
        "请生成 3~6 个改写搜索关键词（同义词、规格词补全，用于召回更多可比商品），"
        f"原始关键词：{base}。标题：\n" + "\n".join(f"- {t}" for t in titles) +
        '\n仅输出 JSON：{"keywords": ["关键词1", "关键词2"]}'
    )
    out = llm.chat_json([{"role": "user", "content": prompt}], model=llm.extract_model)
    if out and isinstance(out.get("keywords"), list) and out["keywords"]:
        kws = [str(k).strip() for k in out["keywords"] if str(k).strip()]
        if kws:
            return kws, "llm"
    # 兜底：标题规格词（如 500ml / 316不锈钢）——确定性、无外部依赖
    fallback: list[str] = []
    for t in titles:
        fallback.extend(_SPEC_TOKEN.findall(t))
    return list(dict.fromkeys(fallback)), "fallback"
