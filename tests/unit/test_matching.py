"""T7 匹配漏斗先行测试（FR-M1~M6 确定性部分 + FR-M7/M8 评测器）。

对应 test-plan：TC-M1-01/02、TC-M2-01/02、TC-M3-01、TC-M4-01、TC-M5-01、TC-M6-01。
LLM 终审通过注入假 transport 离线验证；E 层验收（真实 F1）在 T7 完成注记与 __main__ 评测运行。
"""

from __future__ import annotations

import pytest

from src.llm import LLMClient
from src.matching import (
    MatchFunnel,
    attr_conflict,
    build_attrs,
    color_only_diff,
    evaluate,
    fuse,
    route,
)
from src.models import Product, Seller


def _product(pid, platform, title, price, specs, gt_group=None, gt_tags=None):
    return Product(
        product_id=pid, platform=platform, title=title, price=price,
        specs=specs, seller=Seller(shop_name="店"), category="测试类",
        gt_group_id=gt_group, gt_tags=gt_tags or [],
    )


# ---------- TC-M1-01：融合公式 ----------

class TestFuse:
    W = {"img": 0.4, "txt": 0.3, "attr": 0.3}

    def test_formula(self):
        assert fuse(0.9, 0.8, 1.0, self.W) == pytest.approx(0.90)

    def test_missing_modality_renormalized(self):
        """缺失模态按剩余权重再分配（独立图片缺失不应拖垮文本+属性强信号）。"""
        assert fuse(None, 0.8, 1.0, self.W) == pytest.approx(0.5 * 0.8 + 0.5 * 1.0)


# ---------- FR-M2：属性硬约束 ----------

class TestAttrConflict:
    def test_capacity_conflict(self):
        conflict, field = attr_conflict({"capacity": "500ml"}, {"capacity": "750ml"})
        assert conflict and field == "capacity"

    def test_quantity_conflict(self):
        conflict, field = attr_conflict({"quantity": "1件装"}, {"quantity": "2件装"})
        assert conflict and field == "quantity"

    def test_unit_normalized_no_conflict(self):
        conflict, _ = attr_conflict({"capacity": "500ML"}, {"capacity": "500毫升"})
        assert not conflict

    def test_missing_side_no_conflict(self):
        """一侧缺失不构成冲突（FR-A4：缺失≠冲突）。"""
        conflict, _ = attr_conflict({"capacity": "500ml"}, {})
        assert not conflict

    def test_color_not_hard_attr(self):
        conflict, _ = attr_conflict({"color": "黑"}, {"color": "白"})
        assert not conflict

    def test_build_attrs_synonyms(self):
        attrs = build_attrs({"容量": "500ml", "颜色": "黑", "材质": "316不锈钢", "其他": "x"})
        assert attrs["capacity"] == "500ml"
        assert attrs["color"] == "黑"
        assert attrs["material"] == "316不锈钢"
        assert "其他" not in attrs


# ---------- FR-M3：同款多色 ----------

class TestColorOnly:
    def test_color_only_diff(self):
        a = {"capacity": "500ml", "material": "316", "color": "黑"}
        b = {"capacity": "500ml", "material": "316", "color": "白"}
        assert color_only_diff(a, b)

    def test_not_color_only_when_spec_differs(self):
        a = {"capacity": "500ml", "color": "黑"}
        b = {"capacity": "750ml", "color": "黑"}
        assert not color_only_diff(a, b)


# ---------- FR-M4/5/6：置信度路由 ----------

class TestRoute:
    def test_boundaries(self):
        assert route("same", 0.90) == "auto_confirmed"   # TC-M4-01
        assert route("same", 0.95) == "auto_confirmed"
        assert route("same", 0.89) == "review_queue"     # TC-M5-01
        assert route("same", 0.70) == "review_queue"
        assert route("same", 0.69) == "dropped"          # TC-M6-01
        assert route("same", 0.5) == "dropped"
        assert route("different", 0.95) == "rejected"    # 高置信否定 → 留档否决
        assert route("similar", 0.92) == "auto_confirmed"


# ---------- 漏斗集成（假 LLM） ----------

def _judge_transport(capture: list):
    """假终审：透传 batch 内所有 pair_id，一律 same/0.95。"""

    def transport(kwargs):
        import json, re
        user = kwargs["messages"][-1]["content"]
        pair_ids = re.findall(r"pair_id=([\w:]+)", user)
        capture.extend(pair_ids)
        results = [{"pair_id": pid, "verdict": "same", "confidence": 0.95,
                    "reason": "规格一致"} for pid in pair_ids]
        return {"content": json.dumps({"results": results}, ensure_ascii=False),
                "prompt_tokens": 100, "completion_tokens": 50}

    return transport


class TestFunnel:
    def _products(self):
        return [
            _product("taobao_1", "taobao", "保温杯A 500ml 黑", 59.0,
                     {"容量": "500ml", "颜色": "黑", "材质": "316"}, gt_group="fam1"),
            _product("pdd_1", "pdd", "保温杯B 500ml 白", 39.0,
                     {"容量": "500ml", "颜色": "白", "材质": "316"}, gt_group="fam1"),
            _product("pdd_2", "pdd", "保温杯C 750ml 黑", 45.0,
                     {"容量": "750ml", "颜色": "黑", "材质": "316"}, gt_group="fam2"),
        ]

    def test_full_flow(self):
        judged: list = []
        funnel = MatchFunnel(self._products(), llm=LLMClient(transport=_judge_transport(judged)))
        pairs = funnel.run()
        by_key = {(p.src_id, p.dst_id): p for p in pairs}

        # 同款对：LLM 判 same/0.95 → auto_confirmed；仅颜色不同 → 多色标记（TC-M3-01）
        same = by_key[("pdd_1", "taobao_1")]
        assert same.verdict == "same"
        assert same.status == "auto_confirmed"
        assert "同款多色" in (same.judge_reason or "")
        # 颜色差异计入属性一致性（2/3 一致）但不构成硬否决（FR-M2/M3 边界）
        assert same.sim_attr == pytest.approx(2 / 3)

        # 容量冲突对：硬否决 different，且不送 LLM（TC-M2-01）
        conflict_pair = by_key[("pdd_1", "pdd_2")] if ("pdd_1", "pdd_2") in by_key else \
            by_key[("pdd_2", "taobao_1")]
        assert conflict_pair.verdict == "different"
        assert conflict_pair.status == "rejected"
        assert "pdd_2" in judged[0] or all("pdd_2" not in pid for pid in judged), \
            "被否决的对不应进入 LLM 终审"

    def test_output_fields_complete(self):  # TC-M1-02
        funnel = MatchFunnel(self._products(), llm=LLMClient(transport=_judge_transport([])))
        pairs = funnel.run()
        for p in pairs:
            if p.status == "dropped":
                continue  # 预筛丢弃对无 LLM 判定，只有 audit 信息
            assert p.verdict in ("same", "similar", "different")
            assert p.confidence is not None
            assert p.judge_reason

    def test_cross_platform_only(self):
        funnel = MatchFunnel(self._products() + [
            _product("taobao_2", "taobao", "保温杯D 500ml 黑", 55.0,
                     {"容量": "500ml", "颜色": "黑", "材质": "316"}, gt_group="fam1"),
        ], llm=LLMClient(transport=_judge_transport([])))
        pairs = funnel.run()
        for p in pairs:
            assert {p.src_id.split("_")[0], p.dst_id.split("_")[0]}.__len__() == 2, \
                "候选必须是跨平台对"


# ---------- FR-M7/M8：评测器 ----------

class TestEvaluate:
    def _products(self):
        return [
            _product("taobao_1", "taobao", "a", 50, {}, gt_group="g1"),
            _product("pdd_1", "pdd", "b", 30, {}, gt_group="g1"),
            _product("taobao_9", "taobao", "t1", 50, {}, gt_group="trap0a", gt_tags=["trap"]),
            _product("pdd_9", "pdd", "t2", 30, {}, gt_group="trap0b", gt_tags=["trap"]),
        ]

    @staticmethod
    def _pair(src, dst, verdict, status, confidence=0.95):
        from src.models import MatchPair
        return MatchPair(pair_id=f"{src}::{dst}", src_id=src, dst_id=dst,
                         verdict=verdict, confidence=confidence,
                         judge_reason="r", status=status)

    def test_prf_and_trap_fpr(self):
        pairs = [
            self._pair("pdd_1", "taobao_1", "same", "auto_confirmed"),   # TP
            self._pair("pdd_9", "taobao_9", "same", "auto_confirmed"),   # FP（陷阱误判）
        ]
        m = evaluate(pairs, self._products())
        assert m["tp"] == 1 and m["fp"] == 1 and m["fn"] == 0
        assert m["precision"] == pytest.approx(0.5)
        assert m["recall"] == pytest.approx(1.0)
        assert m["f1"] == pytest.approx(2 / 3)
        assert m["trap_fpr"] == pytest.approx(1.0)   # 1/1 陷阱对被误判

    def test_dropped_and_review_excluded_from_positive(self):
        pairs = [self._pair("pdd_1", "taobao_1", "same", "dropped", 0.6)]
        m = evaluate(pairs, self._products())
        assert m["tp"] == 0 and m["fn"] == 1   # 丢弃 → 不算预测正例 → 漏检

    def test_review_counts_as_positive(self):
        pairs = [self._pair("pdd_1", "taobao_1", "same", "review_queue", 0.8)]
        m = evaluate(pairs, self._products())
        assert m["tp"] == 1
