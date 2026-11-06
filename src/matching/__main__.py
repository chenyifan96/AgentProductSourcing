"""评测 CLI：python -m src.matching [--seed 42] [--limit 0]

在标注集上跑完整漏斗（真实 DeepSeek 终审），输出 P/R/F1 + trap-FPR，
匹配对与指标落盘（结果库 / JSON）。FR-M7/M8 验收入口。
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from src.config import get_config
from src.llm import LLMClient
from src.matching.evaluate import evaluate
from src.matching.funnel import MatchFunnel
from src.storage import Storage


def main() -> None:
    ap = argparse.ArgumentParser(description="同款匹配漏斗评测（FR-M7/M8）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--limit", type=int, default=0, help=">0 时仅取前 N 个商品（快速冒烟）")
    ap.add_argument("--db", default="data/dataset.db")
    ap.add_argument("--out", default="data/match_report.json")
    args = ap.parse_args()

    from src.datagen.generator import generate_dataset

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

    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    storage = Storage(db_path)
    storage.init_schema()
    storage.upsert_pairs(pairs)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2))
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
