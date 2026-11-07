"""Dashboard 数据层：五页全部从结果库直读，无演示硬编码（T15 验收项）。

纯函数、不 import streamlit——离线单测直接喂 Storage / 报告文件。
页面渲染在 app.py；数据口径在这里集中，便于测试与口径审计。
"""

from __future__ import annotations

import json
from pathlib import Path

from src.models import Opportunity
from src.storage import Storage

DEFAULT_DB = "data/dataset.db"
DEFAULT_REPORT_GLOB = "data/*report*.json"

# 毛利率/风险分/评分直方图分桶（区间左闭右开，末桶含右端）
MARGIN_BINS = [0, 0.05, 0.10, 0.15, 0.20, 0.30, 1.01]
RISK_BINS = [0, 0.1, 0.2, 0.3, 0.4, 0.6, 1.01]
SCORE_BINS = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 1.01]


def _hist(values: list[float], bins: list[float]) -> dict[str, int]:
    labels = [f"[{bins[i]:g},{bins[i+1]:g})" for i in range(len(bins) - 1)]
    out = dict.fromkeys(labels, 0)
    for v in values:
        for i, lab in enumerate(labels):
            if bins[i] <= v < bins[i + 1] or (i == len(labels) - 1 and v == bins[i + 1]):
                out[lab] += 1
                break
    return out


def overview(storage: Storage) -> dict:
    """总览页数据：机会数/毛利率分布/风险分布/评分分布 + 库内基础计数。"""
    opps = storage.get_opportunities()
    return {
        "n_opportunities": len(opps),
        "margin_hist": _hist([o.margin for o in opps], MARGIN_BINS),
        "risk_hist": _hist([o.risk_score for o in opps], RISK_BINS),
        "score_hist": _hist([o.score for o in opps], SCORE_BINS),
        "n_products": len(storage.get_products()),
        "n_pairs": len(storage.get_pairs()),
        "avg_margin": round(sum(o.margin for o in opps) / len(opps), 4) if opps else 0.0,
        "avg_risk": round(sum(o.risk_score for o in opps) / len(opps), 4) if opps else 0.0,
        "strategy_counts": {
            s: sum(1 for o in opps if o.strategy == s)
            for s in ("stockpile", "dropship", "watch")},
    }


def opportunity_rows(storage: Storage, top_n: int | None = None) -> list[Opportunity]:
    """机会页数据：按评分降序（storage 已排序）。"""
    return storage.get_opportunities(top_n=top_n)


def product_info(storage: Storage) -> dict[str, dict]:
    """商品名片：卡片上给人看的信息（标题/平台中文名/价格）。pair_id 是内部编号。"""
    platform_cn = {"pdd": "拼多多", "taobao": "淘宝", "xianyu": "闲鱼"}
    return {p.product_id: {"title": p.title,
                           "platform": platform_cn.get(p.platform, p.platform),
                           "price": float(p.price)}
            for p in storage.get_products()}


def score_factor_stats(storage: Storage) -> dict:
    """评分四因子均值（NFR-1 下钻：榜是怎么算出来的）。"""
    opps = storage.get_opportunities()
    keys = ("norm_margin", "risk_free", "demand", "competition_penalty")
    stats = {}
    for k in keys:
        vals = [o.score_factors.get(k, 0) for o in opps if o.score_factors]
        stats[k] = round(sum(vals) / len(vals), 4) if vals else 0.0
    return stats


def match_quality(storage: Storage) -> dict | None:
    """匹配质量页数据：最新一次评测（eval_run 表）。"""
    return storage.get_latest_eval()


def review_queue(storage: Storage) -> list:
    """复核页数据（T16 实装 HITL 回路；先展示队列现状）。"""
    return storage.get_pairs(status="review_queue")


def latest_steps(report_glob: str = DEFAULT_REPORT_GLOB) -> list[dict] | None:
    """轨迹页数据：最新报告 JSON 里的 steps（节点/耗时/LLM 调用/成本）。

    报告文件按 mtime 取最新；无报告返回 None（页面出占位）。
    """
    files = sorted(Path().glob(report_glob), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files:
        try:
            rep = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        steps = rep.get("steps")
        if steps:
            return steps
    return None
