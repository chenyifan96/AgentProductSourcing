"""T12 LangGraph 编排主干集成测试（FR-W1 流程确定性 / FR-W4 步骤日志 /
FR-W7 成本汇总 / FR-O7 全否决仍出报告 / NFR-4 失败样本汇总）。

离线：终审注入假 transport（透传 pair_id，一律 same/0.95），零真实 API 调用。
数据 seed=42 limit=40，全链路真实跑：采集→匹配→利润→风险→报告。
"""

from __future__ import annotations

import json
import re

import pytest

from src.agent.graph import run_pipeline
from src.agent.state import Task
from src.config import load_config
from src.llm import LLMClient

NODE_ORDER = ["plan", "collect", "match", "profit", "risk", "report"]


def _fake_transport(capture: list | None = None):
    """假终审 transport：从 prompt 提取 pair_id，一律 same/0.95（同单测模式）。"""
    capture = capture if capture is not None else []

    def transport(kwargs):
        user = kwargs["messages"][-1]["content"]
        pair_ids = re.findall(r"pair_id=([\w:]+)", user)
        capture.extend(pair_ids)
        results = [{"pair_id": pid, "verdict": "same", "confidence": 0.95,
                    "reason": "规格一致"} for pid in pair_ids]
        return {"content": json.dumps({"results": results}, ensure_ascii=False),
                "prompt_tokens": 100, "completion_tokens": 50}

    return transport


def _dual_transport(judge_capture: list | None = None):
    """双分发假 transport：关键词改写请求 → 关键词 JSON；终审 → 一律 same/0.95。

    T13 补采循环里同一 LLM 客户端既要干改写（collect 节点）又要干终审（match 节点）。
    """
    judge_capture = judge_capture if judge_capture is not None else []

    def transport(kwargs):
        user = kwargs["messages"][-1]["content"]
        if "关键词" in user:
            return {"content": json.dumps({"keywords": ["500ml", "不锈钢"]},
                                          ensure_ascii=False),
                    "prompt_tokens": 50, "completion_tokens": 20}
        pair_ids = re.findall(r"pair_id=([\w:]+)", user)
        judge_capture.extend(pair_ids)
        results = [{"pair_id": pid, "verdict": "same", "confidence": 0.95,
                    "reason": "规格一致"} for pid in pair_ids]
        return {"content": json.dumps({"results": results}, ensure_ascii=False),
                "prompt_tokens": 100, "completion_tokens": 50}

    return transport


@pytest.fixture()
def cfg():
    # 本模块 T12 用例验证直线主干：触发带压到几乎不可能命中（T13 循环行为另测）
    return load_config(overrides={"match": {"trap_margin_band": [0.99999, 1.0]}})


# ---------- TC-W1-01：六节点主干顺序执行 ----------

class TestHappyPath:
    def test_happy_path(self, cfg):
        llm = LLMClient(transport=_fake_transport(), config=cfg)
        final = run_pipeline(Task(seed=42, limit=40), llm=llm, config=cfg)

        # FR-W1：节点序列与声明完全一致（无跳过、无重复）
        assert [lg.node for lg in final["logs"]] == NODE_ORDER
        assert final["route_after_risk"] == "has_candidates"

        # 产出非空：商品/匹配对/机会逐级传递成功
        assert len(final["products"]) > 0
        assert any(m.verdict == "same" for m in final["pairs"])
        assert len(final["opportunities"]) > 0

        # 机会档案字段完整（FR-O2）：利润+风险+评分+策略
        o = final["opportunities"][0]
        for attr in ("sell_price", "gross_profit", "margin", "risk_detail",
                     "score", "strategy", "score_factors"):
            assert getattr(o, attr) is not None

        # FR-W4：每节点 StepLog 有时间戳/耗时，LLM 调用记在 match 节点名下
        for lg in final["logs"]:
            assert lg.ts and lg.dur_ms >= 0 and lg.error is None
        match_log = next(lg for lg in final["logs"] if lg.node == "match")
        assert match_log.llm_calls, "终审调用应记入 match 节点日志"
        assert all(c["ok"] for c in match_log.llm_calls)

        # 报告结构（FR-E6 雏形）：run 摘要 + top 机会 + 步骤日志
        rep = final["report"]
        assert rep["run"]["products"] == len(final["products"])
        assert rep["run"]["route_after_risk"] == "has_candidates"
        assert len(rep["top_opportunities"]) == min(20, len(final["opportunities"]))
        assert len(rep["steps"]) >= 5  # report 自身日志在 dict 生成后追加


# ---------- TC-W6-01 / FR-O7：全否决 → all_filtered 边 → 仍出报告 ----------

class TestAllFiltered:
    def test_all_filtered_report(self):
        # 否决线压到 0.0001：任一维风险 > 0 即否决 → 三维全 0 才幸存（确定性构造）
        # 触发带同步钉死，保持直线主干（本用例只测 all_filtered 边）
        cfg = load_config(overrides={"risk": {"veto_threshold": 0.0001},
                                     "match": {"trap_margin_band": [0.99999, 1.0]}})
        llm = LLMClient(transport=_fake_transport(), config=cfg)
        final = run_pipeline(Task(seed=42, limit=40), llm=llm, config=cfg)

        assert len(final["vetoed"]) > 10, "前置：正常阈值下确有机会进入风控被否决"
        assert final["route_after_risk"] == "all_filtered"
        assert final["opportunities"] == []

        # 否决原因清单非空且带原因（FR-O7）
        assert final["vetoed"], "全否决必须保留否决原因清单"
        assert all(v["reason"] for v in final["vetoed"])

        # 全否决仍出报告：六节点齐全 + 空机会列表 + 否决清单随报告输出
        assert [lg.node for lg in final["logs"]] == NODE_ORDER
        rep = final["report"]
        assert rep["run"]["route_after_risk"] == "all_filtered"
        assert rep["run"]["vetoed"] == len(final["vetoed"])
        assert rep["top_opportunities"] == []
        assert rep["vetoed_list"] == final["vetoed"]


# ---------- FR-W7：成本汇总（调用数/总成本/节点归属） ----------

class TestCostSummary:
    def test_cost_summary(self, cfg):
        llm = LLMClient(transport=_fake_transport(), config=cfg)
        final = run_pipeline(Task(seed=42, limit=40), llm=llm, config=cfg)

        cost = final["report"]["cost_summary"]
        assert cost["calls"] > 0
        assert cost["total_cost_cny"] > 0
        assert cost["budget"] == cfg["llm"]["budget_per_run"]
        # LLM 只在 match 终审发生 → 成本归属到节点（FR-W4/W7 可解释性）
        assert cost["per_node_cny"].get("match", 0) == pytest.approx(cost["total_cost_cny"])
        assert set(cost["per_node_cny"]) <= set(NODE_ORDER)


# ---------- NFR-4：故障注入 → 失败样本进汇总 ----------

class TestFailedItems:
    def test_failed_items_reported(self, cfg):
        llm = LLMClient(transport=_fake_transport(), config=cfg)
        task = Task(seed=42, limit=40,
                    fault_injection={"platform": "taobao", "rate": 1.0})
        final = run_pipeline(task, llm=llm, config=cfg)

        failed = final["failed_items"]
        assert failed, "平台级故障必须进入失败清单"
        assert any(f["stage"] == "collect" and "taobao" in f["item"] for f in failed)
        assert all(set(f) >= {"stage", "item", "reason"} for f in failed)

        # 故障隔离（FR-A2）：taobao 全挂，其余平台照常出结果
        assert all(p.platform != "taobao" for p in final["products"])
        assert final["route_after_risk"] == "has_candidates"

        # NFR-4：失败样本随报告输出
        rep = final["report"]
        assert rep["failed_items"] == failed
        assert rep["run"]["failed_items"] == len(failed)


# ---------- FR-W2：补采循环（触发带放宽 → 强制两轮补采） ----------

class TestRecollectLoop:
    def test_recollect_loop_and_abandon_list(self):
        cfg2 = load_config(overrides={"match": {"trap_margin_band": [0.0, 1.0]}})
        llm = LLMClient(transport=_dual_transport(), config=cfg2, retry_backoff=0)
        final = run_pipeline(Task(seed=42, limit=20), llm=llm, config=cfg2)

        # plan + (collect↔match)×(1+2 轮补采) + profit/risk/report
        nodes = [lg.node for lg in final["logs"]]
        assert nodes == ["plan"] + ["collect", "match"] * 3 + ["profit", "risk", "report"]
        assert final["retry_count"] == 2, "补采预算 max_recollect=2 恰好用满"

        # 定向补采扩池：改写关键词在全量池召回 → 商品数超过首轮 limit
        assert len(final["products"]) > 20
        assert final["task"].keywords, "关键词已累积改写词"

        # 预算耗尽后仍在触发带的候选 → 按候选放弃进清单（FR-W3），不拖垮整跑
        rep = final["report"]
        assert rep["abandoned_list"]
        assert all("证据不足" in a["reason"] for a in rep["abandoned_list"])
        assert rep["run"]["recollect_retries"] == 2
        assert rep["top_opportunities"], "其余确认对照常出机会"

        # 改写调用（低档模型）记在 collect 节点日志（FR-W4 成本归属）
        collect_calls = [c for lg in final["logs"] if lg.node == "collect"
                         for c in lg.llm_calls]
        assert collect_calls


# ---------- TC-W3-01：预算耗尽止损 → dead_end 短路 + 放弃清单入报告 ----------

class TestDeadEnd:
    def test_dead_end_recorded(self):
        # 置信分档抬到 0.999+（假终审 0.95 永远过不了）→ 全程零确认对，
        # 叠加全带宽触发 → 两轮补采后仍无合格匹配 → dead_end
        cfg3 = load_config(overrides={
            "match": {"trap_margin_band": [0.0, 1.0],
                      "routing": {"auto_confirm": 1.0, "review_min": 0.999}}})
        llm = LLMClient(transport=_dual_transport(), config=cfg3, retry_backoff=0)
        final = run_pipeline(Task(seed=42, limit=20), llm=llm, config=cfg3)

        nodes = [lg.node for lg in final["logs"]]
        assert nodes == ["plan"] + ["collect", "match"] * 3 + ["report"], \
            "dead_end 短路：profit/risk 不再执行"

        rep = final["report"]
        assert rep["run"]["route_after_risk"] == "dead_end"
        assert rep["run"]["opportunities"] == 0
        assert rep["top_opportunities"] == []
        # FR-W3：证据不足放弃清单必须入报告，且逐条带原因
        assert rep["abandoned_list"]
        assert all(a["reason"] and a["pair_id"] for a in rep["abandoned_list"])
        assert final.get("opportunities", []) == []
