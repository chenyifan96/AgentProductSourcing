"""Agent 状态与步骤日志（技术方案 5.2 AgentState / 5.5 可观测性）。

流程确定性（FR-W1）：节点与边在 graph.py 显式声明，路径可枚举；
StepLog（FR-W4）：每节点记录 时间戳/耗时/IO 摘要/LLM 调用明细/异常。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TypedDict

from src.models import MatchPair, Opportunity, Product

PLATFORMS = ("taobao", "pdd", "xianyu")


@dataclass
class Task:
    """选品任务输入（FR-W1 任务规划节点的输入）。"""

    keywords: list[str] = field(default_factory=list)
    platforms: tuple[str, ...] = PLATFORMS
    seed: int = 42
    limit: int = 0
    top_n: int = 20
    fault_injection: dict | None = None


@dataclass
class StepLog:
    """单节点执行日志（FR-W4）。llm_calls 为该节点执行窗口内的新增调用。"""

    node: str
    ts: str
    dur_ms: int
    in_summary: dict = field(default_factory=dict)
    out_summary: dict = field(default_factory=dict)
    llm_calls: list[dict] = field(default_factory=list)  # {model, prompt_tokens, completion_tokens, cost, ok}
    error: str | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class AgentState(TypedDict, total=False):
    """LangGraph 全局状态：节点返回增量 dict，按键覆盖合并。"""

    task: Task
    products: list[Product]
    pairs: list[MatchPair]
    opportunities: list[Opportunity]
    vetoed: list[dict]        # 一票否决清单 {opp_id, pair_id, reason}（FR-O7）
    pending_recollect: list[dict]  # 待补采候选 {pair_id, src_id, dst_id, sim_final, margin_est, title}（FR-W2）
    failed_items: list[dict]  # 全链路失败样本 {stage, item, reason}（NFR-4）
    retry_count: int          # 补充采集已重试次数（FR-W2）
    logs: list[StepLog]
    route_after_risk: str     # has_candidates | all_filtered
    report: dict
