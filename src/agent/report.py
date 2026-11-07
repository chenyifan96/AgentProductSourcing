"""报告生成器（FR-E6/E7、FR-A2 缺口呈现、FR-O7/W3 清单）。

把 run_pipeline 产出的 report dict 渲染成 Markdown 与 HTML：
- 首行合规横幅「⚠️ 模拟数据 · 无真实交易」（FR-E7 红线）
- 章节：运行摘要（含成本 NFR-3）/ Top 机会卡片（策略标签）/ 否决清单 /
  证据不足放弃清单 / 数据缺口（FR-A2 平台级故障）/ 失败清单 / 运行轨迹
HTML 内容转义防注入；空清单出占位不留白。
"""

from __future__ import annotations

import html as _html
from datetime import datetime

BANNER = "⚠️ 模拟数据 · 无真实交易"

_STRATEGY_LABEL = {
    "stockpile": "🟢 囤货",
    "dropship": "🟡 代发",
    "watch": "🔵 观察",
}


def _gap_items(failed_items: list[dict]) -> list[dict]:
    """FR-A2 数据缺口 = 平台级采集故障（item 形如 platform:xxx）。"""
    return [f for f in (failed_items or []) if str(f.get("item", "")).startswith("platform:")]


def _other_failures(failed_items: list[dict]) -> list[dict]:
    return [f for f in (failed_items or []) if not str(f.get("item", "")).startswith("platform:")]


def _cost_str(cost: dict) -> str:
    return f"{cost.get('calls', 0)} 次调用 ¥{cost.get('total_cost_cny', 0):.4f} / 预算 ¥{cost.get('budget', 0):.2f}"


# ---------- Markdown ----------

def render_markdown(report: dict) -> str:
    run = report.get("run", {})
    mq = report.get("match_quality", {})
    cost = report.get("cost_summary", {})
    lines = [BANNER, "", f"# 多平台选品侦察报告",
             f"_生成于 {datetime.now():%Y-%m-%d %H:%M} · seed={run.get('seed')} · "
             f"路由={run.get('route_after_risk')}_", ""]

    # 运行摘要
    lines += ["## 运行摘要",
              f"- 商品 {run.get('products', 0)} | 匹配对 {run.get('pairs_total', 0)} | "
              f"确认 {run.get('confirmed', 0)} | 机会 {run.get('opportunities', 0)} | "
              f"否决 {run.get('vetoed', 0)} | 弃案 {run.get('abandoned', 0)} | "
              f"失败样本 {run.get('failed_items', 0)}",
              f"- 补采轮次 {run.get('recollect_retries', 0)}",
              f"- 成本：{_cost_str(cost)}",
              f"- 匹配质量：F1={mq.get('f1', 0):.3f} (P={mq.get('precision', 0):.3f} "
              f"R={mq.get('recall', 0):.3f}) | 陷阱误判率={mq.get('trap_fpr', 0):.3f} | "
              f"达标={'是' if mq.get('targets_met') else '否'}", ""]

    # Top 机会
    tops = report.get("top_opportunities", [])
    lines.append("## Top 机会")
    if not tops:
        lines.append("_无机会（可能全否决或 dead_end 止损）_")
    else:
        for o in tops:
            badge = _STRATEGY_LABEL.get(o.get("strategy"), o.get("strategy", ""))
            lines.append(f"### {badge} {o['opp_id']}  ·  score {o.get('score', 0):.3f}")
            lines.append(f"- 商品：{o.get('src', '')}")
            lines.append(f"- 售价 ¥{o.get('sell_price', 0)} | 毛利 ¥{o.get('gross_profit', 0)} "
                         f"| 毛利率 {o.get('margin', 0)*100:.1f}% | 预估月利 ¥{o.get('est_monthly_profit', 0):.0f}")
            sf = o.get("score_factors", {})
            if sf:
                lines.append(f"- 评分因子：毛利 {sf.get('norm_margin', 0):.2f} / "
                             f"无风险 {sf.get('risk_free', 0):.2f} / "
                             f"需求 {sf.get('demand', 0):.2f} / "
                             f"竞争惩罚 {sf.get('competition_penalty', 0):.2f}")
            lines.append("")

    # 否决清单
    lines.append("## 否决清单")
    vetoed = report.get("vetoed_list", [])
    if vetoed:
        lines += ["| 机会 | 匹配对 | 风险分 | 原因 |", "|---|---|---|---|"]
        for v in vetoed:
            lines.append(f"| {v.get('opp_id', '')} | {v.get('pair_id', '')} | "
                         f"{v.get('risk_score', 0):.2f} | {v.get('reason', '')} |")
    else:
        lines.append("_无_")
    lines.append("")

    # 放弃清单
    lines.append("## 证据不足放弃清单")
    abandoned = report.get("abandoned_list", [])
    if abandoned:
        lines += ["| 匹配对 | 相似度 | 预估毛利 | 原因 |", "|---|---|---|---|"]
        for a in abandoned:
            lines.append(f"| {a.get('pair_id', '')} | {a.get('sim_final', 0):.3f} | "
                         f"{a.get('margin_est', 0)*100:.1f}% | {a.get('reason', '')} |")
    else:
        lines.append("_无_")
    lines.append("")

    # 数据缺口（FR-A2）
    lines.append("## 数据缺口")
    gaps = _gap_items(report.get("failed_items", []))
    if gaps:
        lines += ["| 平台/项 | 原因 |", "|---|---|"]
        for g in gaps:
            lines.append(f"| {g.get('item', '')} | {g.get('reason', '')} |")
    else:
        lines.append("_无平台级数据缺口_")
    lines.append("")

    # 失败清单
    lines.append("## 失败清单")
    others = _other_failures(report.get("failed_items", []))
    if others:
        lines += ["| 环节 | 样本 | 原因 |", "|---|---|---|"]
        for f in others:
            lines.append(f"| {f.get('stage', '')} | {f.get('item', '')} | {f.get('reason', '')} |")
    else:
        lines.append("_无_")
    lines.append("")

    # 运行轨迹
    lines.append("## 运行轨迹")
    for s in report.get("steps", []):
        llm_n = len(s.get("llm_calls", []))
        c = sum(e.get("cost", 0) for e in s.get("llm_calls", []))
        err = f" ❌ {s['error']}" if s.get("error") else ""
        lines.append(f"- `{s.get('node')}` {s.get('dur_ms', 0)}ms · LLM {llm_n} 次 ¥{c:.4f}{err}")
    lines.append("")
    return "\n".join(lines)


# ---------- HTML ----------

def render_html(report: dict) -> str:
    # HTML 复用 Markdown 正文，转义后包一层样式——保证双格式内容一致（TC-E6-01）
    md = render_markdown(report)
    body = _html.escape(md).replace("\n", "<br>\n")
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<title>多平台选品侦察报告</title>\n"
        "<style>\n"
        "body{font-family:-apple-system,'PingFang SC',sans-serif;max-width:900px;"
        "margin:2rem auto;padding:0 1rem;line-height:1.6;color:#222}\n"
        ".banner{background:#fff3cd;border:1px solid #ffc107;padding:.75rem 1rem;"
        "border-radius:6px;font-weight:bold;text-align:center;margin-bottom:1.5rem}\n"
        "pre{white-space:pre-wrap;font-family:inherit;font-size:14px}\n"
        "</style>\n</head>\n<body>\n"
        f"<div class=\"banner\">{_html.escape(BANNER)}</div>\n"
        f"<pre>{body}</pre>\n"
        "</body>\n</html>\n"
    )
