"""T3 模拟数据生成器单元测试。

覆盖用例：TC-E1-01（seed 确定性）、TC-E2-01（数据集构成）、
FR-A2（故障注入）、FR-R4（价格序列簇）数据支撑。
"""

import json
import statistics
from collections import defaultdict
from dataclasses import asdict

import pytest

from src.datagen.generator import generate_dataset


def _dump(ds) -> str:
    return json.dumps([asdict(p) for p in ds.products], ensure_ascii=False, sort_keys=True)


def _cv(values: list[float]) -> float:
    m = statistics.mean(values)
    return statistics.pstdev(values) / m if m else 0.0


@pytest.fixture(scope="module")
def ds():
    return generate_dataset(seed=42)


class TestDeterminism:
    def test_seed_determinism(self):
        """FR-E1/TC-E1-01: 同 seed 两次生成逐条一致。"""
        d1 = generate_dataset(seed=42)
        d2 = generate_dataset(seed=42)
        assert _dump(d1) == _dump(d2)

    def test_different_seed_differs(self):
        """FR-E1: 不同 seed 产出不同数据集。"""
        assert _dump(generate_dataset(seed=43)) != _dump(generate_dataset(seed=42))


class TestComposition:
    def test_volume_and_categories(self, ds):
        """FR-E2/TC-E2-01: 商品 ≥400、品类 ≥8。"""
        assert len(ds.products) >= 400
        assert len({p.category for p in ds.products}) >= 8

    def test_ground_truth_complete(self, ds):
        """FR-E2/TC-E2-01: 全部商品携带 ground truth 与系统字段。"""
        for p in ds.products:
            assert p.gt_group_id
            assert p.source == "mock"
            assert p.crawl_time
            assert p.seller is not None

    def test_families_per_category(self, ds):
        """FR-E2/TC-E2-01: 每品类同款族（≥3 成员跨 ≥2 平台）≥3 组。"""
        fam = defaultdict(list)
        for p in ds.products:
            fam[p.gt_group_id].append(p)
        per_cat = defaultdict(int)
        for members in fam.values():
            if len(members) >= 3 and len({m.platform for m in members}) >= 2:
                per_cat[members[0].category] += 1
        assert len(per_cat) >= 8
        assert all(n >= 3 for n in per_cat.values()), dict(per_cat)

    def test_title_rewrite_within_family(self, ds):
        """FR-E2: 同款族内标题经 SEO 改写，互不相同。"""
        fam = defaultdict(list)
        for p in ds.products:
            fam[p.gt_group_id].append(p.title)
        for group_id, titles in fam.items():
            if len(titles) >= 3:
                assert len(set(titles)) == len(titles), group_id

    def test_platform_price_band(self, ds):
        """FR-E2: 同款族内拼多多价格带低于淘宝（套利方向成立）。"""
        fam = defaultdict(list)
        for p in ds.products:
            fam[p.gt_group_id].append(p)
        checked = 0
        for members in fam.values():
            pdd = [m.price for m in members if m.platform == "pdd"]
            tb = [m.price for m in members if m.platform == "taobao"]
            if pdd and tb:
                checked += 1
                assert statistics.mean(pdd) < statistics.mean(tb)
        assert checked >= 40  # 覆盖足够多的族才有统计意义


class TestRiskSamples:
    def test_risk_sample_counts(self, ds):
        """FR-E2/TC-E2-01: 品牌变体 ≥5、异常低价 ≥5、劣质卖家 ≥5。"""
        tags = defaultdict(int)
        for p in ds.products:
            for t in p.gt_tags:
                tags[t] += 1
        assert tags["brand_risk"] >= 5
        assert tags["price_anomaly"] >= 5
        assert tags["bad_seller"] >= 5

    def test_bad_seller_profile(self, ds):
        """FR-E2: 劣质卖家样本的指标确实劣质（FR-R5 检测前提）。"""
        bad = [p for p in ds.products if "bad_seller" in p.gt_tags]
        for p in bad:
            s = p.seller
            assert (s.shop_age_months < 6) or (s.dispute_rate > 0.02) or ((s.rating or 5) < 4.5)

    def test_price_anomaly_zscore(self, ds):
        """FR-E2/FR-R3: 异常低价样本在同款族内 z ≤ −2.5。"""
        fam = defaultdict(list)
        for p in ds.products:
            fam[p.gt_group_id].append(p.price)
        anomalies = [p for p in ds.products if "price_anomaly" in p.gt_tags]
        assert len(anomalies) >= 5
        for p in anomalies:
            prices = fam[p.gt_group_id]
            z = (p.price - statistics.mean(prices)) / statistics.pstdev(prices)
            assert z <= -2.5, f"{p.product_id} z={z:.2f}"


class TestTraps:
    def test_trap_pairs_per_category(self, ds):
        """FR-E2/FR-M8: 每品类陷阱对 ≥2（成对出现、组内标注互不相同）。"""
        per_cat = defaultdict(list)
        for p in ds.products:
            if "trap" in p.gt_tags:
                per_cat[p.category].append(p)
        assert len(per_cat) >= 8
        for cat, traps in per_cat.items():
            assert len(traps) >= 4, cat  # 2 对 × 2 个
            assert len(traps) % 2 == 0, cat
            assert len({t.gt_group_id for t in traps}) == len(traps)  # 互不为同款


class TestPriceHistory:
    def test_history_present_and_clusters(self, ds):
        """FR-R4: 每商品 7 期价格序列，低波动簇 CV<0.1、高波动簇 CV>0.4。"""
        cvs = []
        for p in ds.products:
            hist = p.extra.get("price_history")
            assert isinstance(hist, list) and len(hist) == 7, p.product_id
            cvs.append(_cv(hist))
        assert sum(c < 0.1 for c in cvs) >= 200   # 低波动为主体
        assert sum(c > 0.4 for c in cvs) >= 10    # 高波动簇存在


class TestFaultInjection:
    def test_platform_gap(self, ds):
        """FR-A2: fault_injection 丢弃整平台 → 缺口可识别、其余平台不受影响。"""
        injected = generate_dataset(seed=42, fault_injection={"platform": "pdd", "rate": 1.0})
        assert all(p.platform != "pdd" for p in injected.products)
        assert injected.fault_report == [
            {"platform": "pdd", "reason": "simulated_collection_failure", "dropped": 132}
        ] or (
            injected.fault_report[0]["platform"] == "pdd"
            and injected.fault_report[0]["dropped"] > 0
        )
        # 其余平台商品数与基线一致
        base_by_pf = defaultdict(int)
        for p in ds.products:
            base_by_pf[p.platform] += 1
        for pf in ("taobao", "xianyu"):
            n = sum(1 for p in injected.products if p.platform == pf)
            assert n == base_by_pf[pf], pf


class TestImages:
    def test_images_generated(self, tmp_path):
        """FR-E2: 开启图片生成时每商品落一个图片文件（供 T5 向量化）。"""
        ds = generate_dataset(seed=7, with_images=True, images_dir=tmp_path)
        files = {f.name for f in tmp_path.iterdir()}
        assert len(files) == len(ds.products)
        for p in ds.products:
            assert p.images and p.images[0].endswith(f"{p.product_id}.jpg")
