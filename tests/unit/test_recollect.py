"""T13 自纠错补采先行测试（FR-W2/W3）。

TC-W2-01 触发真值表：毛利(25%/24%)×sim(0.5/0.49/0.7)×预算(0/2) 组合，
仅「毛利>25% ∧ sim_final∈[0.5,0.7) ∧ 预算未耗尽」触发补采。
TC-W3-01 路由：预算耗尽仍无合格匹配 → dead_end。
关键词改写：LLM 成功路径 + 降级兜底路径（NFR 鲁棒性）。全部离线。
"""

from __future__ import annotations

import json

import pytest

from src.agent.recollect import (
    find_triggers,
    rewrite_keywords,
    route_after_match,
)
from src.config import load_config
from src.llm import LLMClient
from src.models import MatchPair, Product, Seller


def _prod(pid, platform, title, price, cat="保温杯"):
    return Product(product_id=pid, platform=platform, title=title, price=price,
                   specs={"容量": "500ml"}, seller=Seller(shop_name="店"),
                   category=cat, gt_group_id="g", gt_tags=[])


def _pair(pid, src, dst, sim):
    return MatchPair(pair_id=pid, src_id=src.product_id, dst_id=dst.product_id,
                     sim_final=sim)


# ---------- TC-W2-01：触发真值表 ----------

class TestFindTriggers:
    def _run(self, sim, src_price, dst_price, band=None):
        cfg = load_config()
        if band:
            cfg["match"]["trap_margin_band"] = band
        src = _prod("pdd_1", "pdd", "保温杯 500ml", src_price)
        dst = _prod("taobao_1", "taobao", "保温杯 500ml 同款", dst_price)
        pairs = [_pair("pdd_1::taobao_1", src, dst, sim)]
        return find_triggers(pairs, {p.product_id: p for p in (src, dst)}, cfg), src, dst

    def test_truth_table(self):
        """sim 边界 [0.5, 0.7)：0.5 触发 / 0.49 不 / 0.69 触发 / 0.7 不。"""
        pend, *_ = self._run(sim=0.50, src_price=30, dst_price=100)   # 毛利 70%
        assert len(pend) == 1 and pend[0]["pair_id"] == "pdd_1::taobao_1"
        assert self._run(sim=0.49, src_price=30, dst_price=100)[0] == []
        assert len(self._run(sim=0.69, src_price=30, dst_price=100)[0]) == 1
        assert self._run(sim=0.70, src_price=30, dst_price=100)[0] == []

    def test_margin_boundary_strict(self):
        """毛利 > 25% 严格：25% 不触发，24% 不触发，26% 触发（sim 均在带内）。"""
        assert self._run(sim=0.6, src_price=75, dst_price=100)[0] == []    # 恰 25%
        assert self._run(sim=0.6, src_price=76, dst_price=100)[0] == []    # 24%
        assert len(self._run(sim=0.6, src_price=74, dst_price=100)[0]) == 1  # 26%

    def test_negative_or_missing_margin_skipped(self):
        """dst 更贵才可能是机会：dst ≤ src 不触发；sim 缺失（未精排）不触发。"""
        assert self._run(sim=0.6, src_price=100, dst_price=80)[0] == []
        assert self._run(sim=None, src_price=30, dst_price=100)[0] == []

    def test_trigger_entry_fields(self):
        pend, src, dst = self._run(sim=0.55, src_price=40, dst_price=100)
        e = pend[0]
        assert e["margin_est"] == pytest.approx(0.6, abs=1e-6)
        assert e["sim_final"] == pytest.approx(0.55)
        assert e["title"] == src.title


# ---------- 路由决策（含 TC-W3-01 预算耗尽） ----------

def _state(pending, retry, confirmed=0):
    pairs = []
    for i in range(confirmed):
        m = MatchPair(pair_id=f"c{i}", src_id="s", dst_id="d",
                      verdict="same", status="auto_confirmed")
        pairs.append(m)
    return {"pairs": pairs, "pending_recollect": pending,
            "retry_count": retry, "products": []}


class TestRouteAfterMatch:
    def test_pending_and_budget_left_routes_recollect(self):
        assert route_after_match(_state([{"pair_id": "x"}], retry=0)) == "need_more_data"
        assert route_after_match(_state([{"pair_id": "x"}], retry=1)) == "need_more_data"

    def test_no_pending_routes_ok(self):
        assert route_after_match(_state([], retry=0)) == "ok"

    def test_budget_exhausted_no_confirmed_routes_dead_end(self):
        """TC-W3-01：retry ≥ 2 仍未合格匹配 → dead_end 止损。"""
        assert route_after_match(_state([{"pair_id": "x"}], retry=2)) == "dead_end"

    def test_budget_exhausted_with_confirmed_routes_ok(self):
        """FR-W3 是按候选放弃：其他候选已确认 → 继续正常流程，弃案进清单。"""
        assert route_after_match(_state([{"pair_id": "x"}], retry=2, confirmed=1)) == "ok"

    def test_budget_bound_is_config_max_recollect(self):
        st = _state([{"pair_id": "x"}], retry=1)
        cfg = load_config()
        assert cfg["agent"]["max_recollect"] == 2
        assert route_after_match(st) == "need_more_data"   # 1 < 2 仍可补采


# ---------- 关键词改写（LLM 成功 + 降级兜底） ----------

class TestRewriteKeywords:
    def _pending(self):
        src = _prod("pdd_1", "pdd", "316不锈钢保温杯 500ml 黑色 车载", 39.0)
        return [{"pair_id": "p", "src_id": "pdd_1", "dst_id": "taobao_1",
                 "title": src.title}]

    def test_llm_rewrite_success(self):
        def transport(kwargs):
            assert "保温杯" in kwargs["messages"][-1]["content"]
            return {"content": json.dumps({"keywords": ["316保温杯", "500ml 车载杯"]}),
                    "prompt_tokens": 50, "completion_tokens": 20}

        llm = LLMClient(transport=transport, retry_backoff=0)
        kws, mode = rewrite_keywords(llm, self._pending(), base=["保温杯"])
        assert mode == "llm" and kws == ["316保温杯", "500ml 车载杯"]

    def test_llm_rewrite_low_tier_model(self):
        """NFR-3 分档：改写是廉价任务 → 走低档 extract 模型。"""
        seen = {}

        def transport(kwargs):
            seen["model"] = kwargs["model"]
            return {"content": json.dumps({"keywords": ["x"]}),
                    "prompt_tokens": 10, "completion_tokens": 5}

        llm = LLMClient(transport=transport, retry_backoff=0)
        rewrite_keywords(llm, self._pending(), base=["保温杯"])
        assert seen["model"] == llm.extract_model

    def test_fallback_on_llm_failure(self):
        """LLM 失败降级：从候选标题确定性提取规格词，不阻塞补采。"""
        def transport(kwargs):
            raise RuntimeError("api down")

        llm = LLMClient(transport=transport, retry_backoff=0)
        kws, mode = rewrite_keywords(llm, self._pending(), base=["保温杯"])
        assert mode == "fallback"
        assert kws, "兜底关键词非空"
        assert any("500ml" in k for k in kws)   # 规格词从标题提取
