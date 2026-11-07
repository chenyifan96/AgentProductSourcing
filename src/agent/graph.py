"""LangGraph 图装配（技术方案 5.2）与一次完整运行入口。

流程确定性（FR-W1）：节点与边全部显式声明——
plan → collect → match →(ok)→ profit → risk →(has_candidates|all_filtered)→ report → END
route_after_match 在 T12 恒返回 ok；T13 扩展 need_more_data / dead_end 自纠错分支。
"""

from __future__ import annotations

import os

from langgraph.graph import END, START, StateGraph

from src.agent.nodes import Deps, make_nodes, route_after_risk
from src.agent.recollect import route_after_match
from src.agent.state import AgentState, Task
from src.llm import LLMClient
from src.storage import Storage

# 关闭 LangSmith 追踪：本项目离线运行，运行数据不外发（合规红线）；
# 开发机若全局设了 LANGSMITH_TRACING，会在外网不可达时产生大量上传失败噪音。
os.environ["LANGSMITH_TRACING"] = "false"


def build_graph(deps: Deps):
    """装配并编译六节点 StateGraph。deps 决定运行形态（离线假 transport / 线上真实）。"""
    nodes = make_nodes(deps)
    g = StateGraph(AgentState)
    for name, fn in nodes.items():
        g.add_node(name, fn)
    g.add_edge(START, "plan")
    g.add_edge("plan", "collect")
    g.add_edge("collect", "match")
    g.add_conditional_edges("match", route_after_match,
                            {"ok": "profit", "need_more_data": "collect", "dead_end": "report"})
    g.add_edge("profit", "risk")
    g.add_conditional_edges("risk", route_after_risk,
                            {"has_candidates": "report", "all_filtered": "report"})
    g.add_edge("report", END)
    return g.compile()


def run_pipeline(
    task: Task | dict,
    llm: LLMClient | None = None,
    storage: Storage | None = None,
    config: dict | None = None,
) -> dict:
    """跑一次完整流水线，返回最终 AgentState（含 report 与逐节点 logs）。

    离线集成测试：llm=LLMClient(transport=fake)；线上：llm=None → 真实 DeepSeek。
    """
    deps = Deps(llm=llm or LLMClient(config=config), storage=storage, config=config)
    graph = build_graph(deps)
    final = graph.invoke({"task": task}, config={"recursion_limit": 30})
    return final
