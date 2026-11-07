"""Agent CLI：python -m src.agent --keywords 保温杯 手机壳 [--seed 42] [--limit N]

一次完整六节点运行：采集 → 匹配 → 利润 → 风险 → 报告。
真实 DeepSeek 终审（密钥仅从环境变量/.env 读取，绝不硬编码）；
报告 JSON 落 data/agent_report.json，机会写入结果库。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.agent.graph import run_pipeline
from src.agent.state import Task
from src.storage import Storage


def main() -> None:
    ap = argparse.ArgumentParser(description="多平台选品侦察 Agent（六节点主干）")
    ap.add_argument("--keywords", nargs="*", default=[], help="选品关键词（空格分隔）")
    ap.add_argument("--platforms", nargs="*", default=[],
                    help="平台子集，缺省三平台全开")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--limit", type=int, default=0, help=">0 时仅取前 N 个商品（冒烟）")
    ap.add_argument("--top-n", type=int, default=20)
    ap.add_argument("--db", default="data/dataset.db")
    ap.add_argument("--out", default="data/agent_report.json")
    args = ap.parse_args()

    task = Task(keywords=args.keywords, platforms=tuple(args.platforms) or (),
                seed=args.seed, limit=args.limit, top_n=args.top_n)

    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    storage = Storage(db_path)
    storage.init_schema()

    final = run_pipeline(task, storage=storage)

    report = final["report"]
    # report 节点自身日志在 report dict 生成之后追加，此处补齐（FR-W4 完整性）
    report["steps"] = [lg.to_dict() for lg in final.get("logs", [])]

    # FR-E6：MD/HTML 双导出（内容一致）；FR-E7 首行合规横幅
    from src.agent.report import render_html, render_markdown

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    stem = out_path.with_suffix("")
    md_path = stem.with_suffix(".md")
    html_path = stem.with_suffix(".html")
    json_path = stem.with_suffix(".json")
    md_text = render_markdown(report)
    md_path.write_text(md_text, encoding="utf-8")
    html_path.write_text(render_html(report), encoding="utf-8")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    run, cost = report["run"], report["cost_summary"]
    print(f"[run] 商品 {run['products']} | 对 {run['pairs_total']} | 机会 {run['opportunities']}"
          f" | 否决 {run['vetoed']} | 弃案 {run.get('abandoned', 0)} | 失败样本 {run['failed_items']}"
          f" | 路由 {run['route_after_risk']}")
    print(f"[quality] F1={report['match_quality']['f1']}"
          f" targets_met={report['match_quality']['targets_met']}")
    print(f"[cost] {cost['calls']} 次调用 ¥{cost['total_cost_cny']} / 预算 ¥{cost['budget']}")
    for o in report["top_opportunities"][:5]:
        print(f"  - {o['opp_id']} | 售价 {o['sell_price']} | 毛利 {o['gross_profit']}"
              f" | 月利 {o['est_monthly_profit']} | score {o['score']} | {o['strategy']}")
    print(f"[out] {md_path} | {html_path} | {json_path}")
    storage.close()


if __name__ == "__main__":
    main()
