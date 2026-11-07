"""评测 CLI：python -m src.matching [--seed 42] [--limit 0] [--grid] [--eval-only]

- 默认：标注集完整漏斗（真实 DeepSeek 终审）→ 指标 + 匹配对 + eval_run 落库
- --eval-only：不跑漏斗，从结果库复算指标/消融/达标判定（验收复算入口，零 LLM 成本）
- --grid：附带融合权重 grid search（离线复算，零 LLM 成本）
FR-M7/M8 验收入口；结果库 eval_run 供 Dashboard 匹配页消费。
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from src.config import get_config
from src.matching.evaluate import evaluate, meets_targets, signal_ablation
from src.storage import Storage


def _finalize(storage: Storage, metrics: dict, products, pairs,
              seed: int | None, with_grid: bool) -> dict:
    """消融 + 可选 grid + 达标判定 + eval_run 落库。"""
    from src.matching.grid import grid_search_weights

    metrics["ablation"] = signal_ablation(products)
    if with_grid:
        metrics["grid_search"] = grid_search_weights(products, pairs)
    ok, targets = meets_targets(metrics)
    metrics["targets_met"] = ok
    metrics["targets_detail"] = targets
    storage.insert_eval_run(metrics=metrics, ablation=metrics["ablation"],
                            grid=metrics.get("grid_search"), seed=seed)
    return metrics


def main() -> None:
    ap = argparse.ArgumentParser(description="同款匹配漏斗评测（FR-M7/M8）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--limit", type=int, default=0, help=">0 时仅取前 N 个商品（快速冒烟）")
    ap.add_argument("--db", default="data/dataset.db")
    ap.add_argument("--out", default="data/match_report.json")
    ap.add_argument("--grid", action="store_true", help="附带权重 grid search（离线）")
    ap.add_argument("--eval-only", action="store_true",
                    help="不跑漏斗，从结果库复算并落库（验收复算）")
    args = ap.parse_args()

    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    storage = Storage(db_path)
    storage.init_schema()

    if args.eval_only:
        products, pairs = storage.get_products(), storage.get_pairs()
        metrics = evaluate(pairs, products)
        metrics.update({"seed": args.seed, "products": len(products),
                        "pairs_total": len(pairs), "mode": "eval_only"})
        metrics = _finalize(storage, metrics, products, pairs, args.seed, args.grid)
        out = json.dumps(metrics, ensure_ascii=False, indent=2)
        Path(args.out).write_text(out)
        print(out)
        return

    from src.datagen.generator import generate_dataset
    from src.llm import LLMClient
    from src.matching.funnel import MatchFunnel

    ds = generate_dataset(seed=args.seed)
    products = ds.products[: args.limit] if args.limit else ds.products

    llm = LLMClient()
    started = time.time()
    funnel = MatchFunnel(products, llm=llm)
    pairs = funnel.run()
    elapsed = time.time() - started
    metrics = evaluate(pairs, products)
    metrics.update({
        "seed": args.seed, "products": len(products), "pairs_total": len(pairs),
        "elapsed_sec": round(elapsed, 1),
        "llm_cost_cny": llm.cost_total, "llm_calls": llm.calls,
        "llm_degraded": llm.degraded_count,
        "budget": get_config()["llm"]["budget_per_run"],
    })
    status_counts = {}
    for p in pairs:
        status_counts[p.status] = status_counts.get(p.status, 0) + 1
    metrics["status_counts"] = status_counts

    storage.reset_products(products)  # 快照语义：清掉历史运行的孤儿行
    storage.clear_pairs()
    storage.upsert_pairs(pairs)
    metrics = _finalize(storage, metrics, products, pairs, args.seed, args.grid)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2))
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
