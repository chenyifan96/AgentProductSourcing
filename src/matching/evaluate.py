"""匹配质量评测（FR-M7 P/R/F1 + FR-M8 trap-FPR 单独披露）。

Ground truth 口径：
- 正例对 = 同 gt_group（同款族）的跨平台无序对（族 ≥2 成员）
- 陷阱对 = trap 标注组 a/b 两侧（gid 以 trap 开头，去尾字母配对）
- 预测正例 = verdict==same 且 status ∈ {auto_confirmed, review_queue}（review 仍是机器判同款）
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from src.models import MatchPair, Product


def _gt_positive_pairs(products: list[Product]) -> set[frozenset[str]]:
    groups: dict[str, list[Product]] = defaultdict(list)
    for p in products:
        if p.gt_group_id:
            groups[p.gt_group_id].append(p)
    pairs = set()
    for members in groups.values():
        if len(members) < 2:
            continue
        for a, b in combinations(members, 2):
            if a.platform != b.platform:
                pairs.add(frozenset({a.product_id, b.product_id}))
    return pairs


def _trap_pairs(products: list[Product]) -> set[frozenset[str]]:
    by_base: dict[str, list[Product]] = defaultdict(list)
    for p in products:
        gid = p.gt_group_id or ""
        if "trap" in gid and gid.endswith(("a", "b")):
            by_base[f"{p.category}:{gid[:-1]}"].append(p)
    pairs = set()
    for members in by_base.values():
        for a, b in combinations(members, 2):
            if a.platform != b.platform:
                pairs.add(frozenset({a.product_id, b.product_id}))
    return pairs


def evaluate(pairs: list[MatchPair], products: list[Product]) -> dict:
    gt = _gt_positive_pairs(products)
    traps = _trap_pairs(products)
    pred = {
        frozenset({p.src_id, p.dst_id})
        for p in pairs
        if p.verdict == "same" and p.status in ("auto_confirmed", "review_queue")
    }
    tp, fp, fn = len(pred & gt), len(pred - gt), len(gt - pred)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    trap_hits = len(pred & traps)
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": precision, "recall": recall, "f1": f1,
        "gt_pairs": len(gt), "pred_pairs": len(pred),
        "trap_pairs": len(traps), "trap_false_positive": trap_hits,
        "trap_fpr": trap_hits / len(traps) if traps else 0.0,
    }
