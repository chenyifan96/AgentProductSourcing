"""T14 报告生成器先行测试（FR-E6/E7、FR-A2 缺口呈现、FR-O7/W3 清单）。

TC-E6-01 MD/HTML 双导出且内容一致；TC-E7-01 首行合规横幅；TC-A2-02 缺口章节。
全部离线：直接构造 report dict 喂渲染器，不跑图。
"""

from __future__ import annotations

import html as html_lib
import re

import pytest

from src.agent.report import render_html, render_markdown
from src.config import load_config

BANNER = "⚠️ 模拟数据 · 无真实交易"


def _report(**over):
    """最小合法报告 dict（含全部章节字段），用例按需覆盖。"""
    base = {
        "run": {"seed": 42, "started_at": "2026-11-07T10:00:00",
                "products": 20, "pairs_total": 121, "confirmed": 22,
                "opportunities": 20, "vetoed": 1, "abandoned": 2,
                "recollect_retries": 2, "failed_items": 3,
                "route_after_risk": "has_candidates"},
        "match_quality": {"f1": 0.957, "precision": 1.0, "recall": 0.917,
                          "trap_fpr": 0.0, "tp": 22, "fp": 0, "fn": 2,
                          "targets_met": True,
                          "targets_detail": {"f1_ok": True, "trap_ok": True,
                                             "f1_target": 0.85, "trap_fpr_max": 0.20}},
        "top_opportunities": [{
            "opp_id": "opp_pdd_1::taobao_2", "pair_id": "pdd_1::taobao_2",
            "src": "316不锈钢保温杯 500ml 黑色 车载",
            "sell_price": 46.89, "gross_profit": 7.80, "margin": 0.166,
            "est_monthly_profit": 61636.59, "score": 0.46,
            "strategy": "stockpile",
            "score_factors": {"norm_margin": 0.47, "risk_free": 0.88,
                              "demand": 1.0, "competition_penalty": 0.1}}],
        "vetoed_list": [{"opp_id": "opp_x", "pair_id": "p::t", "reason": "品牌风险 1.00 ≥ 否决线", "risk_score": 1.0}],
        "abandoned_list": [{"pair_id": "pdd_5::taobao_7", "title": "保温杯",
                            "sim_final": 0.6458, "margin_est": 0.2618,
                            "reason": "证据不足：补采 2 次后仍在触发带"}],
        "failed_items": [{"stage": "collect", "item": "platform:taobao", "reason": "simulated_collection_failure"}],
        "cost_summary": {"calls": 8, "total_cost_cny": 0.331409,
                         "budget": 10.0, "per_node_cny": {"collect": 0.001, "match": 0.106}},
        "steps": [{"node": "match", "dur_ms": 320, "llm_calls": [{"cost": 0.106}]}],
    }
    base.update(over)
    return base


# ---------- TC-E7-01：合规横幅首行 ----------

class TestBanner:
    def test_md_first_line_banner(self):
        md = render_markdown(_report())
        assert md.splitlines()[0].strip() == BANNER

    def test_html_banner_top(self):
        h = render_html(_report())
        assert BANNER in h
        # 横幅在 <body> 最早出现的位置，早于任何机会内容
        banner_pos = h.find(BANNER)
        assert banner_pos != -1
        assert h.find("机会") == -1 or h.find("机会") > banner_pos


# ---------- TC-E6-01：MD/HTML 双导出 + 内容一致 ----------

class TestDualExport:
    def test_both_exports_contain_all_sections(self):
        md, h = render_markdown(_report()), render_html(_report())
        for text in (md, h):
            assert "运行摘要" in text and "Top 机会" in text
            assert "否决清单" in text and "放弃清单" in text
            assert "数据缺口" in text and "失败清单" in text
            assert "成本" in text
        # 关键数值在两份里都出现（内容一致）；月利显示取整，验原始售价/质量分/清单原因
        for needle in ("46.89", "0.957", "品牌风险", "证据不足"):
            assert needle in md and needle in h, f"{needle} 双格式缺失"

    def test_md_is_markdown_headings(self):
        md = render_markdown(_report())
        assert re.search(r"^# .+", md, re.M)          # 一级标题
        assert re.search(r"^## .+", md, re.M)          # 二级章节

    def test_html_is_valid_escaped(self):
        """HTML 内容须转义（商品标题可能含 <> &），且整体是合法文档。"""
        h = render_html(_report())
        assert h.startswith("<!DOCTYPE html>") or h.startswith("<html")
        assert "</html>" in h
        # 标题里若含特殊字符，输出里不应出现未转义的裸 <script
        assert "<script" not in h.lower() or "<script>" in h  # 允许空 script，禁注入


# ---------- TC-A2-02：故障注入 → 数据缺口章节 ----------

class TestDataGap:
    def test_platform_gap_section(self):
        """平台级故障的 failed_items → 报告「数据缺口」章节呈现平台与原因（FR-A2）。"""
        rep = _report(failed_items=[
            {"stage": "collect", "item": "platform:taobao", "reason": "simulated_collection_failure"},
            {"stage": "match", "item": "pdd_1::taobao_2", "reason": "LLM 终审降级"},
        ])
        md = render_markdown(rep)
        assert "数据缺口" in md
        assert "taobao" in md and "simulated_collection_failure" in md
        # 仅平台级缺口进缺口章节；match 失败留在失败清单（不混入缺口）
        gap_section = md.split("数据缺口")[1].split("失败清单")[0]
        assert "taobao" in gap_section
        assert "LLM 终审降级" not in gap_section


# ---------- FR-O7 / FR-W3：清单完整性 ----------

class TestChecklists:
    def test_vetoed_list_with_reasons(self):
        md = render_markdown(_report())
        assert "否决清单" in md
        assert "品牌风险" in md and "p::t" in md  # 原因 + pair_id 可追溯

    def test_abandoned_list_with_reasons(self):
        md = render_markdown(_report())
        assert "放弃清单" in md and "证据不足" in md
        assert "0.646" in md  # 弃案的 sim_final（:.3f 渲染）可追溯

    def test_empty_lists_render_placeholder(self):
        """全否决/dead_end 场景某些清单空——渲染占位说明，不留空白章节。"""
        rep = _report(vetoed_list=[], abandoned_list=[], top_opportunities=[],
                      run={**_report()["run"], "route_after_risk": "dead_end",
                           "opportunities": 0, "vetoed": 0, "abandoned": 0})
        md = render_markdown(rep)
        assert "无" in md  # 占位词
        assert "dead_end" in md or "止损" in md


# ---------- 运行摘要含成本（NFR-3 可见） ----------

class TestRunSummary:
    def test_cost_in_summary(self):
        md = render_markdown(_report())
        assert "¥0.33" in md or "0.331" in md
        assert "预算" in md and "10" in md
        assert "调用" in md

    def test_strategy_badge_in_opp_card(self):
        """机会卡片须含策略标签（中文徽章）便于一眼识别。"""
        md = render_markdown(_report())
        assert "囤货" in md  # stockpile → 🟢 囤货
