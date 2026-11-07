"""T12.5 真实 DeepSeek 全链路冒烟（20 商品，seed=42）。

- NFR-3 成本核算：LLM 总花费 ≤ 预算，且全部调用走终审高档模型（分档策略）
- NFR-5 温度 0 复跑一致性：同 seed 同配置跑两遍，逐对 verdict 一致率 + 结论级一致
  （规格允许：温度 0 仍有边界抖动时，降级为「结论分布可复现」并记录原始结果审计）
- NFR-7 密钥安全：密钥不得出现在报告/成本日志任何输出里

module 级 fixture 跑两次完整流水线供全部用例共享（API 成本 ×2 只付一次）。
CLI 同口径人工跑过：¥0.127/次，F1 0.979 / 0.957，Top-20 机会集合两次一致。
"""

from __future__ import annotations

import json
import os

import pytest

pytestmark = [
    pytest.mark.llm,
    pytest.mark.skipif(not os.environ.get("DEEP_SEEK_API_KEY"),
                       reason="需要环境变量 DEEP_SEEK_API_KEY"),
]


@pytest.fixture(scope="module")
def two_runs():
    """同输入（seed=42, limit=20, 同配置）跑两遍完整六节点流水线。"""
    from src.agent.graph import run_pipeline
    from src.agent.state import Task
    from src.llm import LLMClient

    runs = []
    for _ in range(2):
        llm = LLMClient()
        final = run_pipeline(Task(seed=42, limit=20), llm=llm)
        runs.append({"llm": llm, "final": final})
    return runs


# ---------- NFR-3：成本核算与分档 ----------

class TestCost:
    def test_cost_within_budget_and_high_model(self, two_runs):
        budget = two_runs[0]["final"]["report"]["cost_summary"]["budget"]
        for run in two_runs:
            assert run["llm"].calls > 0
            assert 0 < run["llm"].cost_total <= budget
            # 分档（NFR-3）：终审走高档 judge；补采改写走低档 extract（T13 起）——不越档
            models = {e["model"] for e in run["llm"].cost_log}
            assert run["llm"].judge_model in models
            assert models <= {run["llm"].judge_model, run["llm"].extract_model}
            assert all(e["ok"] for e in run["llm"].cost_log)


# ---------- NFR-5：温度 0 复跑一致性 ----------

class TestReproducibility:
    def test_verdict_agreement(self, two_runs):
        """逐对 verdict 一致率 ≥ 0.95（温度 0 允许边界抖动，全对齐则 1.0）。"""
        v1 = {p.pair_id: p.verdict for p in two_runs[0]["final"]["pairs"] if p.verdict}
        v2 = {p.pair_id: p.verdict for p in two_runs[1]["final"]["pairs"] if p.verdict}
        common = set(v1) & set(v2)
        assert len(common) > 0
        agree = sum(v1[k] == v2[k] for k in common)
        rate = agree / len(common)
        mismatches = sorted(k for k in common if v1[k] != v2[k])
        print(f"\n[repro] 终审对 {len(common)}，一致 {agree}，一致率 {rate:.3f}，"
              f"不一致: {mismatches}")
        assert rate >= 0.95

    def test_conclusion_level_reproducible(self, two_runs):
        """结论级可复现：两次均达标（F1≥目标），且 Top 机会集合一致。"""
        reps = [r["final"]["report"] for r in two_runs]
        for rep in reps:
            assert rep["match_quality"]["targets_met"] is True
        top1 = {o["opp_id"] for o in reps[0]["top_opportunities"]}
        top2 = {o["opp_id"] for o in reps[1]["top_opportunities"]}
        assert top1 == top2, f"Top 机会集合不一致: 仅run1={top1 - top2} 仅run2={top2 - top1}"


# ---------- 输出质量抽查 ----------

class TestQuality:
    def test_judged_pairs_well_formed(self, two_runs):
        final = two_runs[0]["final"]
        judged = [p for p in final["pairs"] if p.verdict]
        assert judged, "应有送终审的对"
        for p in judged:
            assert p.verdict in ("same", "similar", "different")
            assert p.confidence is not None and 0 <= p.confidence <= 1
        confirmed = [p for p in judged
                     if p.verdict == "same" and p.status in ("auto_confirmed", "review_queue")]
        assert confirmed and all(p.judge_reason for p in confirmed), \
            "确认对必须带可读判定理由（下钻展示用）"
        print(f"\n[quality] 抽查理由示例: {confirmed[0].judge_reason[:60]}")


# ---------- NFR-7：密钥不落任何输出 ----------

class TestSecretSafety:
    def test_no_secret_in_outputs(self, two_runs):
        key = os.environ["DEEP_SEEK_API_KEY"]
        for run in two_runs:
            blob = json.dumps(run["final"]["report"], ensure_ascii=False, default=str)
            blob += json.dumps(run["llm"].cost_log, ensure_ascii=False, default=str)
            assert key not in blob
