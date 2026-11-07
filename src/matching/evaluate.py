"""匹配质量评测（FR-M7 P/R/F1 + FR-M8 trap-FPR 单独披露）。

Ground truth 口径：
- 正例对 = 同 gt_group（同款族）的跨平台无序对（族 ≥2 成员）
- 陷阱对 = trap 标注组 a/b 两侧（gid 以 trap 开头，去尾字母配对）
- 预测正例 = verdict==same 且 status ∈ {auto_confirmed, review_queue}（review 仍是机器判同款）
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from src.config import get_config
from src.models import MatchPair, Product
from src.retrieval import build_indexes, hamming_distance, unpack_vec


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


def meets_targets(metrics: dict, config: dict | None = None) -> tuple[bool, dict]:
    """FR-M7/M8 验收判定：F1 ≥ f1_target 且 trap-FPR ≤ trap_fpr_max。"""
    q = (config or get_config())["quality"]
    f1_ok = metrics.get("f1", 0.0) >= q["f1_target"]
    trap_ok = metrics.get("trap_fpr", 1.0) <= q["trap_fpr_max"]
    return f1_ok and trap_ok, {"f1_ok": f1_ok, "trap_ok": trap_ok,
                               "f1_target": q["f1_target"],
                               "trap_fpr_max": q["trap_fpr_max"]}


def signal_ablation(products: list[Product], config: dict | None = None) -> dict:
    """分信号消融：各召回信号对 GT 同款对的独立召回率（漏斗第 1 层质量归因）。

    与 funnel._candidates 完全同口径：文本/图像向量 top-(k+1)（双向任一命中）、
    pHash 距离 ≤ 阈值、同类目；union 为四路并集（即漏斗召回上限）。
    """
    cfg = (config or get_config())["match"]
    top_k = cfg["recall"]["top_k"]
    phash_max = cfg["recall"]["phash_hamming_max"]
    img_idx, txt_idx = build_indexes(products)
    neighbors: dict[str, dict[str, set[str]]] = {}
    for p in products:
        hit_txt = set()
        if p.txt_emb:
            hit_txt = set(i for i, _ in txt_idx.search(
                unpack_vec(p.txt_emb, 1024), k=top_k + 1, exclude=p.product_id))
        hit_img: set[str] = set()
        if p.img_emb:
            hit_img = set(i for i, _ in img_idx.search(
                unpack_vec(p.img_emb, 512), k=top_k + 1, exclude=p.product_id))
        hit_phash = {
            q.product_id for q in products
            if q.phash and p.phash and q.product_id != p.product_id
            and hamming_distance(p.phash, q.phash) <= phash_max
        }
        hit_cat = {q.product_id for q in products
                   if q.category and q.category == p.category and q.product_id != p.product_id}
        neighbors[p.product_id] = {"text": hit_txt, "image": hit_img,
                                   "phash": hit_phash, "category": hit_cat,
                                   "union": hit_txt | hit_img | hit_phash | hit_cat}

    def _recall(signal: str, either_direction: bool = True) -> float:
        gt = _gt_positive_pairs(products)
        if not gt:
            return 0.0
        hits = 0
        for pair in gt:
            a, b = tuple(pair)
            a_hit = b in neighbors.get(a, {}).get(signal, set())
            b_hit = a in neighbors.get(b, {}).get(signal, set())
            if (a_hit or b_hit) if either_direction else (a_hit and b_hit):
                hits += 1
        return hits / len(gt)

    signals = ["text", "image", "phash", "category"]
    return {
        **{s: {"recall": round(_recall(s), 4)} for s in signals},
        "union": {"recall": round(_recall("union"), 4)},
        "gt_pairs": len(_gt_positive_pairs(products)),
        "top_k": top_k,
    }
