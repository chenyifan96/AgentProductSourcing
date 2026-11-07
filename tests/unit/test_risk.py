"""T9 风险评估引擎先行测试（FR-R1~R7）。

对应 test-plan：TC-R1-01/02、TC-R2-01/02、TC-R3-01~04、TC-R4-01/02、
TC-R5-01/02、TC-R6-01、TC-R7-01/02/03。纯规则引擎，无 LLM/网络。
"""

from __future__ import annotations

import statistics

import pytest

from src.config import get_config
from src.models import Product, Seller
from src.risk import BRAND_LEXICON, RiskEngine, composite, find_brand_hit, grade, veto_check
from src.risk.lexicon import ALL_TERMS

W = get_config()["risk"]["weights"]


def _product(title="白牌 直身保温杯 300ml", price=10.0, specs=None, seller=None,
             history=None, platform="pdd") -> Product:
    extra = {"price_history": history} if history else {}
    return Product(product_id=f"{platform}_0001", platform=platform, title=title,
                   price=price, specs=specs, seller=seller, category="保温杯", extra=extra)


def _good_seller(**kw) -> Seller:
    base = dict(shop_name="老店", shop_age_months=36, rating=4.9, sales_30d=20000,
                dispute_rate=0.005, review_img_ratio=0.6)
    base.update(kw)
    return Seller(**base)


# ---------- 词库规模与关键词条 ----------

class TestLexicon:
    def test_lexicon_size(self):
        assert len(ALL_TERMS) >= 100  # 100+ 种子+变体

    def test_generator_brand_words_covered(self):
        """生成器注入的 8 个品牌风险词必须可命中（管线回归前提）。"""
        for word in ("膳魔师", "倍思", "无印良品", "otterbox", "airpods",
                     "安克", "洁丽雅", "天堂"):
            assert find_brand_hit(f"{word}同款 保温杯") is not None

    def test_variant_and_case_insensitive(self):
        assert find_brand_hit("平替耐ke 卫衣") is not None       # 拆字/拼音变体
        assert find_brand_hit("NIKEe 拼色卫衣") is not None      # 大小写不敏感


# ---------- TC-R1-01/02 + TC-R6-01：品牌命中与白牌不误杀 ----------

class TestBrandHit:
    def test_title_hit_vetoes(self):
        d = RiskEngine().assess(_product(title="【平替耐ke】运动水杯"), _product(), [10.0])
        assert d["brand"]["score"] == 1.0
        ev = d["brand"]["evidence"]
        assert ev["term"] == "耐ke"
        assert ev["field"] == "title"
        assert d["vetoed"] is True and "品牌" in d["veto_reason"]

    def test_specs_hit(self):
        d = RiskEngine().assess(_product(), _product(specs={"brand": "airpods平替"}), [10.0])
        assert d["brand"]["score"] == 1.0
        assert d["brand"]["evidence"]["field"] == "specs.brand"

    def test_white_label_clean(self):
        d = RiskEngine().assess(_product(), _product(), [10.0])
        assert d["brand"]["score"] == 0.0
        assert d["brand"]["evidence"] == {} or d["brand"]["evidence"] is None

    def test_model_compatibility_exempt(self):
        """「iPhone13 手机壳」为适配型号（兼容性描述）而非侵权主张，整品类不误杀。"""
        src = _product(title="【包邮秒发】iPhone13 液态硅胶 纯色 手机壳 七天无理由",
                       price=10.0, specs={"model": "iPhone13", "材质": "液态硅胶"})
        d = RiskEngine().assess(src, src, [10.0])
        assert d["brand"]["score"] == 0.0
        assert d["vetoed"] is False

    def test_case_brand_claim_still_hits(self):
        """壳类目里的「品牌同款」主张（OtterBox 同款壳）依然命中。"""
        src = _product(title="【特惠清仓】OtterBox同款 iPhone14 手机壳", price=10.0,
                       specs={"model": "iPhone14"})
        d = RiskEngine().assess(src, src, [10.0])
        assert d["brand"]["score"] == 1.0
        assert d["brand"]["evidence"]["term"] == "otterbox"


# ---------- TC-R2-01/02：一票否决边界 ----------

class TestVeto:
    def test_veto_at_threshold(self):
        vetoed, reason = veto_check(brand=0.0, price=0.80, seller=0.0,
                                    threshold=get_config()["risk"]["veto_threshold"])
        assert vetoed and reason

    def test_no_veto_below_threshold(self):
        vetoed, reason = veto_check(brand=0.0, price=0.79, seller=0.0,
                                    threshold=get_config()["risk"]["veto_threshold"])
        assert not vetoed and reason is None


# ---------- TC-R3-01~04：价格异常检测 ----------

def _risk_cfg(**over):
    r = dict(get_config()["risk"])
    r["price"] = {**r["price"], **over}  # 价格参数在嵌套段 risk.price
    return {"risk": r}


class TestPriceAnomaly:
    # 组分布契约：group_prices 含采购价自身（正常跨平台价差稀释进 std，钓鱼价仍触发）
    OTHERS = [9.8, 9.9, 10.0, 10.0, 10.1, 10.2]

    def test_z_below_minus2_triggers(self):
        # src=9.5 → 全组 [.., 9.5] z≈−2.04 ≤ −2 触发
        eng = RiskEngine(config=_risk_cfg(p5_floor=False))
        d = eng.assess(_product(price=9.5), _product(), self.OTHERS + [9.5])
        assert d["price"]["score"] >= 0.9
        assert any("假货" in f for f in d["price"]["evidence"]["flags"])
        assert d["vetoed"] is True  # ≥0.9 → 一票否决（FR-R2）

    def test_z_above_minus2_not_trigger(self):
        # src=9.55 → 全组 z≈−1.95 > −2 不触发
        eng = RiskEngine(config=_risk_cfg(p5_floor=False))
        d = eng.assess(_product(price=9.55), _product(), self.OTHERS + [9.55])
        assert d["price"]["score"] < 0.9
        assert not any("假货" in f for f in d["price"]["evidence"]["flags"])

    def test_p5_floor_triggers_without_z(self):
        """n=22 大组：z≈−0.3 不触发，但采购价低于组内 P5 分位 → 仍触发。"""
        group = [10.0] * 19 + [10.5, 11.0, 9.99]  # 末位即采购价
        d = RiskEngine().assess(_product(price=9.99), _product(), group)
        assert d["price"]["score"] >= 0.9
        assert d["price"]["evidence"]["p5"] == pytest.approx(10.0)

    def test_distribution_evidence_retained(self):
        full = self.OTHERS + [9.4]
        d = RiskEngine(config=_risk_cfg(p5_floor=False)).assess(
            _product(price=9.4), _product(), full)
        ev = d["price"]["evidence"]
        assert ev["group_prices"] == full
        expect_z = (9.4 - statistics.mean(full)) / statistics.pstdev(full)
        assert ev["z"] == pytest.approx(expect_z)
        assert "mean" in ev and "std" in ev


# ---------- TC-R4-01/02：价格不稳叠加 ----------

class TestCvUnstable:
    def test_high_cv_adds_risk(self):
        d = RiskEngine().assess(
            _product(price=100.0, history=[50.0, 150.0]),  # CV=0.5
            _product(), [98.0, 99.0, 100.0, 101.0])
        assert any("价格不稳" in f for f in d["price"]["evidence"]["flags"])
        assert d["price"]["score"] == pytest.approx(0.4)  # 基础 0 + 0.4 叠加

    def test_low_cv_no_add(self):
        d = RiskEngine().assess(
            _product(price=100.0, history=[98.0, 102.0]),  # CV=0.02
            _product(), [98.0, 99.0, 100.0, 101.0])
        assert not any("价格不稳" in f for f in d["price"]["evidence"]["flags"])
        assert d["price"]["score"] == 0.0


# ---------- TC-R5-01/02：卖家资质 ----------

class TestSellerScore:
    def test_bad_seller_high_score(self):
        s = _good_seller(shop_age_months=2, rating=4.2, dispute_rate=0.03)
        d = RiskEngine().assess(_product(price=10.0, seller=s), _product(), [10.0])
        assert d["seller"]["score"] >= 0.7

    def test_good_seller_low_score(self):
        d = RiskEngine().assess(_product(price=10.0, seller=_good_seller()),
                                _product(), [10.0])
        assert d["seller"]["score"] < 0.3

    def test_indicator_breakdown_explainable(self):
        d = RiskEngine().assess(_product(price=10.0, seller=_good_seller()),
                                _product(), [10.0])
        ind = d["seller"]["evidence"]["indicators"]
        assert set(ind) == {"shop_age_months", "rating", "sales_30d",
                            "dispute_rate", "review_img_ratio"}
        for v in ind.values():
            assert set(v) == {"value", "norm", "weight"}  # 原始值+归一+权重

    def test_missing_seller_conservative(self):
        d = RiskEngine().assess(_product(price=10.0, seller=None), _product(), [10.0])
        assert d["seller"]["score"] == 0.5


# ---------- TC-R7-01/02/03：综合分与等级 ----------

class TestCompositeGrade:
    def test_weighted_formula(self):
        assert composite(0.5, 0.4, 0.2, W) == pytest.approx(0.4 * 0.5 + 0.35 * 0.4 + 0.25 * 0.2)

    def test_grade_boundaries(self):
        assert grade(0.29) == "低"
        assert grade(0.30) == "中"
        assert grade(0.59) == "中"
        assert grade(0.60) == "高"  # ≥0.6 高风险 → 剔除推荐池
        assert grade(0.61) == "高"

    def test_assess_composite_consistent(self):
        """品牌命中（1.0）+ 其余低分 → 综合分与等级按公式合成且被否决。"""
        d = RiskEngine().assess(_product(title="膳魔师同款保温杯", price=10.0,
                                         seller=_good_seller()), _product(), [10.0])
        expect = composite(d["brand"]["score"], d["price"]["score"], d["seller"]["score"], W)
        assert d["risk_score"] == pytest.approx(expect, abs=1e-3)  # 落库前保留 4 位小数
        assert d["grade"] == grade(expect)
        assert d["vetoed"] is True
