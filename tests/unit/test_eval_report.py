"""T11 匹配质量评测报告先行测试（FR-M7/M8 + 分信号消融 + 权重 grid search）。

对应 test-plan：TC-M7-01（F1 达标且写入结果库）、TC-M8-01（trap-FPR 单独披露）。
全部离线，无 LLM。
"""

from __future__ import annotations

import pytest

from src.config import get_config
from src.matching.evaluate import meets_targets, signal_ablation
from src.matching.grid import grid_search_weights
from src.models import MatchPair, Product, Seller
from src.storage import Storage


def _p(pid, platform, title, group, cat="保温杯", specs=None):
    return Product(product_id=pid, platform=platform, title=title, price=10.0,
                   specs=specs or {"color": "黑"}, seller=Seller(shop_name="店"),
                   category=cat, gt_group_id=group, gt_tags=[])


# ---------- TC-M7-01/M8-01：达标判定 ----------

class TestMeetsTargets:
    def test_pass(self):
        ok, detail = meets_targets({"f1": 0.951, "trap_fpr": 0.0})
        assert ok and detail["f1_ok"] and detail["trap_ok"]

    def test_f1_below_target_fails(self):
        q = get_config()["quality"]
        ok, detail = meets_targets({"f1": q["f1_target"] - 0.001, "trap_fpr": 0.0})
        assert not ok and not detail["f1_ok"]

    def test_trap_fpr_above_max_fails(self):
        ok, detail = meets_targets({"f1": 0.95, "trap_fpr": 0.21})
        assert not ok and not detail["trap_ok"]


# ---------- 分信号消融 ----------

class TestSignalAblation:
    def test_per_signal_recall(self):
        """A/B 同款同标题 → 文本可召回；C/D 同款但标题无关 → 文本召不回、类目兜底。"""
        products = [
            _p("pdd_1", "pdd", "保温杯 300ml 黑色", "g1"),
            _p("taobao_1", "taobao", "保温杯 300ml 黑色", "g1"),
            _p("pdd_2", "pdd", "蓝牙耳机 5.3 入耳式", "g2", cat="蓝牙耳机"),
            _p("taobao_2", "taobao", "手机壳 液态硅胶", "g2", cat="蓝牙耳机"),  # 同组跨平台
        ]
        cfg = get_config()
        cfg2 = {"match": {**cfg["match"], "recall": {**cfg["match"]["recall"], "top_k": 0}}}
        ab = signal_ablation(products, config=cfg2)
        # GT 对：g1 的 (pdd_1,taobao_1) + g2 的 (pdd_2,taobao_2)
        assert ab["text"]["recall"] == pytest.approx(0.5)   # 仅同标题对被 top-1 召回
        assert ab["image"]["recall"] == 0.0                 # 无图片 → 该信号无贡献
        assert ab["phash"]["recall"] == 0.0
        assert ab["category"]["recall"] == pytest.approx(1.0)  # 类目并集兜底全覆盖
        assert ab["union"]["recall"] == pytest.approx(1.0)
        assert ab["gt_pairs"] == 2


# ---------- 权重 grid search（T7 顺延项） ----------

class TestGridSearch:
    def _fixture(self):
        products = [
            _p("pdd_1", "pdd", "A", "g1"),
            _p("taobao_1", "taobao", "B", "g1"),
            _p("taobao_2", "taobao", "C", "g2"),
            _p("xianyu_1", "xianyu", "D", "g3"),
        ]
        pairs = [
            MatchPair(pair_id="pdd_1::taobao_1", src_id="pdd_1", dst_id="taobao_1",
                      sim_img=0.9, sim_txt=0.9, sim_attr=1.0),      # 真同款：全信号高
            MatchPair(pair_id="pdd_1::taobao_2", src_id="pdd_1", dst_id="taobao_2",
                      sim_img=0.9, sim_txt=0.0, sim_attr=1.0),      # 图像陷阱：仅图相似
            MatchPair(pair_id="pdd_1::xianyu_1", src_id="pdd_1", dst_id="xianyu_1",
                      sim_img=0.0, sim_txt=0.2, sim_attr=1.0),      # 噪声对
        ]
        return products, pairs

    def test_best_combo_favors_txt(self):
        out = grid_search_weights(*self._fixture())
        by_combo = {(r["img"], r["txt"], r["attr"]): r for r in out["combos"]}
        # 图权重拉满 → 图像陷阱混进预测 → F1 < 1
        img_heavy = by_combo[(0.6, 0.2, 0.2)]
        assert img_heavy["f1"] < 1.0
        # 文本权重高 → 陷阱被压在阈值下 → F1 = 1
        txt_heavy = by_combo[(0.2, 0.6, 0.2)]
        assert txt_heavy["f1"] == pytest.approx(1.0)
        assert out["best"]["f1"] == pytest.approx(1.0)
        # 当前生产权重也在网格内且可复算
        assert out["current_weights"] == {"img": 0.4, "txt": 0.3, "attr": 0.3}
        assert out["current_f1"] == pytest.approx(by_combo[(0.4, 0.3, 0.3)]["f1"])

    def test_grid_respects_sum_one_and_range(self):
        out = grid_search_weights(*self._fixture())
        for r in out["combos"]:
            assert abs(r["img"] + r["txt"] + r["attr"] - 1.0) < 1e-9
            assert 0.2 - 1e-9 <= min(r["img"], r["txt"], r["attr"])
            assert max(r["img"], r["txt"], r["attr"]) <= 0.6 + 1e-9


# ---------- TC-M7-01：评测结果写入结果库 ----------

class TestEvalPersistence:
    def test_insert_and_get_latest(self, tmp_path):
        st = Storage(tmp_path / "t.db")
        st.init_schema()
        st.insert_eval_run(metrics={"f1": 0.95, "trap_fpr": 0.0, "tp": 290},
                           ablation={"union": {"recall": 1.0}}, grid=None, seed=42)
        st.insert_eval_run(metrics={"f1": 0.90, "trap_fpr": 0.0}, ablation=None,
                           grid=None, seed=43)
        latest = st.get_latest_eval()
        assert latest["seed"] == 43                      # 取最新一次
        assert latest["metrics"]["f1"] == 0.90
        assert latest["ablation"] is None                # 缺省字段往返保真
        first = st.conn.execute("SELECT seed FROM eval_run ORDER BY id LIMIT 1").fetchone()
        assert first["seed"] == 42
        st.close()

    def test_reset_products_snapshot_semantics(self, tmp_path):
        """快照重写：旧运行的孤儿商品不得残留（防 GT 污染，T11 实测踩坑）。"""
        st = Storage(tmp_path / "t.db")
        st.init_schema()
        st.upsert_products([_p("pdd_1", "pdd", "A", "g1"), _p("taobao_1", "taobao", "B", "g1")])
        st.reset_products([_p("pdd_9", "pdd", "C", "g2")])  # 新运行只有 1 个商品
        n = st.conn.execute("SELECT COUNT(*) FROM product").fetchone()[0]
        assert n == 1  # 旧行被清，不残留
        st.close()
