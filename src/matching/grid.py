"""融合权重 grid search（T7 顺延项；技术方案：权重调参 0.2~0.6 网格）。

离线复算：只用已落库的相似度（sim_img/sim_txt/sim_attr）+ 属性否决 + 融合门槛
重建「漏斗第 1~3 层」预测，不调 LLM——衡量纯融合层的可分性，作为权重调参依据；
LLM 终审与置信度路由不参与（线上最终 F1 由 evaluate() 披露）。
"""

from __future__ import annotations

from src.config import get_config
from src.matching.evaluate import _gt_positive_pairs
from src.matching.rules import attr_conflict, build_attrs, fuse
from src.models import MatchPair, Product

DEFAULT_GRID = {"min": 0.2, "max": 0.6, "step": 0.1}


def _f1_of(pred: set, gt: set) -> dict:
    tp, fp, fn = len(pred & gt), len(pred - gt), len(gt - pred)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 4), "recall": round(recall, 4),
            "f1": round(f1, 4), "pred_pairs": len(pred)}


def grid_search_weights(products: list[Product], pairs: list[MatchPair],
                        config: dict | None = None, grid: dict | None = None) -> dict:
    """遍历权重网格，输出各组合的融合层 F1（降序）+ 最优组合 + 当前生产权重复算。"""
    cfg = config or get_config()
    g = grid or DEFAULT_GRID
    steps = [round(g["min"] + i * g["step"], 4)
             for i in range(int(round((g["max"] - g["min"]) / g["step"])) + 1)]
    combos = [(i, t, a) for i in steps for t in steps for a in steps
              if abs(i + t + a - 1.0) < 1e-9]

    gt = _gt_positive_pairs(products)
    attrs = {p.product_id: build_attrs(p.specs) for p in products}
    sim_min = cfg["match"]["recall"]["sim_final_min"]

    def _pred(w: tuple[float, float, float]) -> set:
        out = set()
        for m in pairs:
            a, b = attrs.get(m.src_id), attrs.get(m.dst_id)
            if not a or not b:
                continue
            conflict, _ = attr_conflict(a, b)
            if conflict:  # 属性硬否决与权重无关，先行剔除（FR-M2）
                continue
            s = fuse(m.sim_img, m.sim_txt, m.sim_attr,
                     {"img": w[0], "txt": w[1], "attr": w[2]})
            if s is not None and s >= sim_min:
                out.add(frozenset({m.src_id, m.dst_id}))
        return out

    rows = [{"img": w[0], "txt": w[1], "attr": w[2], **_f1_of(_pred(w), gt)}
            for w in combos]
    rows.sort(key=lambda r: (-r["f1"], -r["precision"]))
    current_w = cfg["match"]["weights"]
    current = next((r for r in rows
                    if (r["img"], r["txt"], r["attr"])
                    == (current_w["img"], current_w["txt"], current_w["attr"])), None)
    return {
        "grid": g, "combos": rows, "best": rows[0] if rows else None,
        "current_weights": current_w, "current_f1": current["f1"] if current else None,
        "note": "融合层离线复算（属性否决+融合门槛），不含 LLM 终审与置信度路由",
    }
