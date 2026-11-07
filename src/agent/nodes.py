"""六节点实现（技术方案 5.2）：plan → collect → match → profit → risk → report。

节点为闭包工厂 make_nodes(deps)——依赖（LLM 客户端/存储/配置）注入，
节点函数只读写 AgentState；同款簇用「确认对的连通分量」内容化计算，
不依赖 gt 标注（gt 仅供离线评测，生产路径不可用）。
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime

from src.adapters.base import collect_all
from src.adapters.mock import MockAdapter
from src.config import get_config
from src.llm import LLMClient
from src.matching import evaluate as match_evaluate  # noqa: F401 — report 节点使用
from src.matching.evaluate import evaluate, meets_targets
from src.matching.funnel import MatchFunnel
from src.models import MatchPair, Opportunity, Product
from src.profit import ProfitEngine
from src.risk import RiskEngine
from src.scoring import OpportunityScorer
from src.storage import Storage
from src.agent.recollect import find_triggers, rewrite_keywords
from src.agent.state import AgentState, StepLog, Task

CONFIRMED = ("auto_confirmed", "review_queue")


@dataclass
class Deps:
    """节点依赖注入：离线集成测试注入假 transport / 临时库；线上为真实实现。"""

    llm: LLMClient | None = None
    storage: Storage | None = None
    config: dict | None = None  # None → get_config()


def _same_clusters(pairs: list[MatchPair]) -> dict[str, set[str]]:
    """内容化同款簇：verdict=same 且过置信分档的对做无向连通分量。"""
    adj: dict[str, set[str]] = defaultdict(set)
    for m in pairs:
        if m.verdict == "same" and m.status in CONFIRMED:
            adj[m.src_id].add(m.dst_id)
            adj[m.dst_id].add(m.src_id)
    clusters, seen = {}, set()
    for start in adj:
        if start in seen:
            continue
        comp, queue = set(), deque([start])
        while queue:
            cur = queue.popleft()
            if cur in comp:
                continue
            comp.add(cur)
            queue.extend(adj[cur] - comp)
        seen |= comp
        for pid in comp:
            clusters[pid] = comp
    return clusters


def make_nodes(deps: Deps):
    cfg = deps.config or get_config()

    def _logged(node: str):
        """FR-W4：计时 + IO 摘要 + 本窗口 LLM 调用增量；异常记录后原样上抛。"""
        def deco(fn):
            def wrapped(state: dict) -> dict:
                ts = datetime.now().isoformat(timespec="milliseconds")
                started = time.perf_counter()
                n0 = len(deps.llm.cost_log)
                error, updates = None, {}
                try:
                    updates = fn(state) or {}
                except Exception as e:  # 记录后上抛：图级异常不应被静默吞掉
                    error = f"{type(e).__name__}: {e}"
                    raise
                finally:
                    io = updates.pop("_io", ({}, {}))
                    log = StepLog(
                        node=node, ts=ts, dur_ms=round((time.perf_counter() - started) * 1000),
                        in_summary=io[0], out_summary=io[1],
                        llm_calls=[{k: e2[k] for k in ("model", "prompt_tokens",
                                                       "completion_tokens", "cost", "ok")}
                                  for e2 in deps.llm.cost_log[n0:]],
                        error=error,
                    )
                    updates["logs"] = state.get("logs", []) + [log]
                return updates
            return wrapped
        return deco

    # ---------- 1. plan：任务规划 ----------

    @_logged("plan")
    def plan_node(state: dict) -> dict:
        task = state["task"]
        if isinstance(task, dict):
            task = Task(**task)
        if not task.platforms:
            task.platforms = tuple(cfg.get("demo", {}).get("platforms", ())) or ("taobao", "pdd", "xianyu")
        return {"task": task, "retry_count": 0,
                "_io": ({"keywords": task.keywords, "platforms": task.platforms,
                         "seed": task.seed, "limit": task.limit},
                        {"n_keywords": len(task.keywords),
                         "n_platforms": len(task.platforms)})}

    # ---------- 2. collect：多平台采集（FR-A2 故障隔离；重入=补采 FR-W2） ----------

    @_logged("collect")
    def collect_node(state: dict) -> dict:
        task: Task = state["task"]
        from src.datagen.generator import generate_dataset

        # FR-W2 重入：上次匹配有「高毛利但证据不足」候选 → LLM 改写关键词定向补采
        prev_products = state.get("products", [])
        pending = state.get("pending_recollect") or []
        retry = state.get("retry_count", 0)
        recollecting = bool(pending) and retry < cfg["agent"]["max_recollect"]
        rewrite_mode = None
        if recollecting:
            new_kws, rewrite_mode = rewrite_keywords(deps.llm, pending, list(task.keywords))
            task.keywords = list(dict.fromkeys([*task.keywords, *new_kws]))
            retry += 1

        ds = generate_dataset(seed=task.seed, fault_injection=task.fault_injection)
        # 补采时放开 limit 用全量池（limit 是首轮冒烟截断，定向关键词才是筛子）
        universe = ds.products if (recollecting or not task.limit) else ds.products[: task.limit]
        pool = [p for p in universe if p.platform in task.platforms]
        if task.keywords:  # 关键词过滤（标题/类目包含），改写后只会扩池不会缩
            pool = [p for p in pool
                    if any(k in p.title or k == p.category for k in task.keywords)]

        adapters = [MockAdapter(plat, [p for p in pool if p.platform == plat])
                    for plat in task.platforms]
        result = collect_all(adapters)
        failed = [{"stage": "collect", "item": f"{f.get('platform')}/{f.get('native_id')}",
                   "reason": f.get("reason", "")} for f in result.failed_items]
        failed += [{"stage": "collect", "item": f"platform:{pe['platform']}",
                    "reason": pe["error"]} for pe in result.platform_errors]
        failed += [{"stage": "collect", "item": f"platform:{fr['platform']}",
                    "reason": fr["reason"]} for fr in ds.fault_report]
        # 合并旧池（重入时旧商品保留，只增不减）；失败清单跨轮累积
        have = {p.product_id for p in result.products}
        merged = result.products + [p for p in prev_products if p.product_id not in have]
        return {"products": merged, "task": task, "retry_count": retry,
                "failed_items": state.get("failed_items", []) + failed,
                "_io": ({"seed": task.seed, "recollect": recollecting,
                         "fault_injection": task.fault_injection},
                        {"products": len(merged), "new": len(result.products),
                         "per_platform": dict(__import__("collections").Counter(
                             p.platform for p in merged)),
                         "retry_count": retry, "rewrite_mode": rewrite_mode,
                         "failed": len(failed)})}

    # ---------- 3. match：四级漏斗（LLM 终审） ----------

    @_logged("match")
    def match_node(state: dict) -> dict:
        products: list[Product] = state["products"]
        funnel = MatchFunnel(products, config=cfg, llm=deps.llm)
        pairs = funnel.run()
        confirmed = [m for m in pairs if m.verdict == "same" and m.status in CONFIRMED]
        # FR-W2 触发判定：高毛利 ∧ sim_final 落触发带 → 待补采候选（路由层再判预算）
        pending = find_triggers(pairs, {p.product_id: p for p in products}, cfg)
        # NFR-4：终审降级/预算耗尽是「处理失败样本」；sim_final 低于阈值是漏斗正常筛选，不计
        failed = [{"stage": "match", "item": m.pair_id, "reason": m.judge_reason or m.status}
                  for m in pairs if m.status == "dropped" and m.verdict is None
                  and not (m.judge_reason or "").startswith("sim_final")]
        return {"pairs": pairs, "pending_recollect": pending,
                "failed_items": state.get("failed_items", []) + failed,
                "_io": ({"products": len(products)},
                        {"pairs_total": len(pairs), "confirmed": len(confirmed),
                         "rejected": sum(1 for m in pairs if m.status == "rejected"),
                         "recollect_pending": len(pending),
                         "dropped_failed": len(failed)})}

    # ---------- 4. profit：成本模型（FR-P 组） ----------

    @_logged("profit")
    def profit_node(state: dict) -> dict:
        products = {p.product_id: p for p in state["products"]}
        clusters = _same_clusters(state["pairs"])
        engine = ProfitEngine(config=cfg)
        opps = []
        for m in state["pairs"]:
            if m.verdict != "same" or m.status not in CONFIRMED:
                continue
            src, dst = products.get(m.src_id), products.get(m.dst_id)
            if not src or not dst:
                continue
            samples = [products[pid].price for pid in clusters.get(src.product_id, {src.product_id})
                       if pid in products and products[pid].platform == dst.platform]
            opps.append(engine.build_opportunity(m, src, dst, sell_price_samples=samples))
        return {"opportunities": opps,
                "_io": ({"confirmed_pairs": sum(1 for m in state["pairs"]
                                                if m.verdict == "same" and m.status in CONFIRMED)},
                        {"opportunities": len(opps)})}

    # ---------- 5. risk：三维风控 + 一票否决（FR-R2/O7） ----------

    @_logged("risk")
    def risk_node(state: dict) -> dict:
        products = {p.product_id: p for p in state["products"]}
        clusters = _same_clusters(state["pairs"])
        engine = RiskEngine(config=cfg)
        surviving, vetoed = [], []
        for opp in state["opportunities"]:
            src, dst = products[opp.src_product_id], products[opp.dst_product_id]
            group = [products[pid].price for pid in clusters.get(src.product_id, {src.product_id})
                     if pid in products]
            detail = engine.assess(src, dst, group)
            opp.risk_detail, opp.risk_score = detail, detail["risk_score"]
            if detail["vetoed"]:
                vetoed.append({"opp_id": opp.opp_id, "pair_id": opp.pair_id,
                               "reason": detail["veto_reason"],
                               "risk_score": detail["risk_score"]})
            else:
                surviving.append(opp)
        route = "has_candidates" if surviving else "all_filtered"
        return {"opportunities": surviving, "vetoed": vetoed, "route_after_risk": route,
                "_io": ({"opportunities_in": len(state["opportunities"])},
                        {"surviving": len(surviving), "vetoed": len(vetoed), "route": route})}

    # ---------- 6. report：评分 + 策略 + 落盘（FR-O1/O7、FR-W7） ----------

    @_logged("report")
    def report_node(state: dict) -> dict:
        products = {p.product_id: p for p in state["products"]}
        clusters = _same_clusters(state["pairs"])
        scorer = OpportunityScorer(config=cfg)
        task: Task = state["task"]
        # dead_end 短路路径没有 profit/risk 产出 → 全部容缺（FR-W3）
        opportunities = state.get("opportunities", [])
        vetoed = state.get("vetoed", [])
        retries = state.get("retry_count", 0)
        leftover = state.get("pending_recollect") or []
        band = cfg["match"]["trap_margin_band"]
        abandoned = [{"pair_id": e["pair_id"], "title": e["title"],
                      "sim_final": e["sim_final"], "margin_est": e["margin_est"],
                      "reason": f"证据不足：补采 {retries} 次后最佳匹配 sim_final="
                                f"{e['sim_final']} 仍在触发带 [{band[0]}, {band[1]}) 内"}
                     for e in leftover]
        route_label = (state.get("route_after_risk")
                       or ("dead_end" if leftover else "has_candidates"))
        scored = []
        for opp in opportunities:
            src = products.get(opp.src_product_id)
            comp = len({products[pid].seller.shop_name
                        for pid in clusters.get(opp.src_product_id, set())
                        if pid in products and products[pid].platform == opp.dst_product_id
                        and products[pid].seller}) or 0
            scorer.score(opp, competition=comp)
            scorer.decide_strategy(opp, src=src)
            scored.append(opp)
        top = scorer.rank(scored, top_n=task.top_n)

        metrics = evaluate(state["pairs"], state["products"])
        ok, targets = meets_targets(metrics, config=cfg)
        logs = state.get("logs", [])
        cost_by_node = {lg.node: round(sum(c["cost"] for c in lg.llm_calls), 6) for lg in logs}
        report = {
            "run": {"seed": task.seed, "started_at": logs[0].ts if logs else "",
                    "products": len(state["products"]), "pairs_total": len(state["pairs"]),
                    "confirmed": metrics["tp"], "opportunities": len(scored),
                    "vetoed": len(vetoed), "abandoned": len(abandoned),
                    "recollect_retries": retries,
                    "failed_items": len(state.get("failed_items", [])),
                    "route_after_risk": route_label},
            "match_quality": {**metrics, "targets_met": ok, "targets_detail": targets},
            "top_opportunities": [{
                "opp_id": o.opp_id, "pair_id": o.pair_id,
                "src": products[o.src_product_id].title if o.src_product_id in products else "",
                "sell_price": o.sell_price, "gross_profit": o.gross_profit,
                "margin": round(o.margin, 4), "est_monthly_profit": o.est_monthly_profit,
                "score": o.score, "strategy": o.strategy, "score_factors": o.score_factors,
            } for o in top],
            "vetoed_list": vetoed,
            "abandoned_list": abandoned,       # FR-W3：证据不足放弃清单
            "failed_items": state.get("failed_items", []),
            "cost_summary": {"calls": deps.llm.calls, "total_cost_cny": deps.llm.cost_total,
                             "budget": cfg["llm"]["budget_per_run"],
                             "per_node_cny": cost_by_node},
            "steps": [lg.to_dict() for lg in logs] + [],  # report 自身日志由 _logged 追加后由 CLI 序列化
            "route_after_risk": route_label,
        }
        if deps.storage is not None:
            deps.storage.upsert_opportunities(scored)
        return {"report": report,
                "_io": ({"opportunities": len(scored), "vetoed": len(vetoed),
                         "abandoned": len(abandoned)},
                        {"top_n": len(top), "targets_met": ok,
                         "cost_cny": deps.llm.cost_total})}
    return {"plan": plan_node, "collect": collect_node, "match": match_node,
            "profit": profit_node, "risk": risk_node, "report": report_node}


def route_after_risk(state: dict) -> str:
    return state.get("route_after_risk", "has_candidates")
