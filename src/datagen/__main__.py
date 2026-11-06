"""CLI 入口：python -m src.datagen --seed 42 --db data/dataset.db --images"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.datagen.generator import generate_dataset
from src.storage import Storage


def main() -> None:
    ap = argparse.ArgumentParser(description="生成模拟数据集（FR-E1/E2）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--db", default="data/dataset.db")
    ap.add_argument("--images", action="store_true", help="生成合成图片（供 T5 向量化）")
    ap.add_argument("--images-dir", default="data/images")
    ap.add_argument("--fault-injection", default=None, metavar="PLATFORM:RATE",
                    help="模拟平台采集失败，如 pdd:1.0（FR-A2）")
    args = ap.parse_args()

    fi = None
    if args.fault_injection:
        plat, rate = args.fault_injection.split(":")
        fi = {"platform": plat, "rate": float(rate)}

    ds = generate_dataset(seed=args.seed, with_images=args.images,
                          images_dir=args.images_dir, fault_injection=fi)

    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    storage = Storage(db_path)
    storage.init_schema()
    storage.upsert_products(ds.products)

    print(json.dumps({**ds.meta, "db": str(db_path),
                      "fault_report": ds.fault_report}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
