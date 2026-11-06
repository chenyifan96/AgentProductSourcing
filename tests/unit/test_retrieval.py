"""T5 检索基建先行测试（FR-A3：pHash 指纹 + 图/文双向量索引）。

对应 test-plan：TC-A3-01（维度契约）、TC-A3-02（改图召回率 ≥0.9，E 层下沉为可重复单测）。
"""

from __future__ import annotations

import math
from collections import Counter

import pytest

from src.datagen.generator import generate_dataset
from src.datagen.images import VARIANTS, render_listing_image
from src.retrieval import (
    ImageEmbedder,
    TextEmbedder,
    VectorIndex,
    build_indexes,
    compute_phash,
    hamming_distance,
    pack_vec,
    product_text,
    unpack_vec,
)

PERTURBATIONS = ("recolor", "logo", "crop", "compress")
# 分层召回：pHash 只承诺色彩/压缩域扰动（不改变构图）；构图扰动（角标/裁剪）由图像向量层兜底
PHASH_PERTURBATIONS = ("recolor", "compress")


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


# ---------- pHash：指纹与鲁棒性 ----------

class TestPHash:
    def test_same_image_zero_distance(self):
        img = render_listing_image("t:1", "base")
        h1, h2 = compute_phash(img), compute_phash(img)
        assert h1 == h2 and len(h1) == 16  # 64-bit hex
        assert hamming_distance(h1, h2) == 0

    @pytest.mark.parametrize("variant", PHASH_PERTURBATIONS)
    def test_perturbed_distance_small(self, variant):
        for i in range(3):
            base = render_listing_image(f"t:{i}", "base")
            mod = render_listing_image(f"t:{i}", variant)
            assert hamming_distance(compute_phash(base), compute_phash(mod)) <= 10, f"token t:{i} {variant}"

    def test_different_images_far(self):
        h1 = compute_phash(render_listing_image("t:a", "base"))
        h2 = compute_phash(render_listing_image("t:b", "base"))
        assert hamming_distance(h1, h2) >= 12


# ---------- 向量嵌入：维度契约（TC-A3-01）与相似度单调性 ----------

class TestEmbedders:
    def test_dimensions_and_norm(self):
        img_vec = ImageEmbedder().embed(render_listing_image("t:1", "base"))
        assert len(img_vec) == 512
        assert math.isclose(_cos(img_vec, img_vec), 1.0, abs_tol=1e-6)

        ds = generate_dataset(seed=42)
        te = TextEmbedder([p.title for p in ds.products])
        txt_vec = te.embed(ds.products[0].title)
        assert len(txt_vec) == 1024
        assert math.isclose(_cos(txt_vec, txt_vec), 1.0, abs_tol=1e-6)

    def test_image_variant_similarity(self):
        emb = ImageEmbedder()
        base = emb.embed(render_listing_image("t:9", "base"))
        assert _cos(base, emb.embed(render_listing_image("t:9", "compress"))) >= 0.90
        assert _cos(base, emb.embed(render_listing_image("t:9", "recolor"))) >= 0.80
        other = emb.embed(render_listing_image("t:other", "base"))
        assert _cos(base, other) <= 0.60

    def test_text_family_ranked_above_unrelated(self):
        ds = generate_dataset(seed=42)
        te = TextEmbedder([product_text(p) for p in ds.products])
        # 同族（共享规格串）相似度应高于跨类目
        fam = next(g for g in _groups(ds).values() if len(g) >= 3 and "anomaly" not in g[0].gt_group_id)
        cross = next(p for p in ds.products if p.category != fam[0].category)
        s_same = _cos(te.embed(product_text(fam[0])), te.embed(product_text(fam[1])))
        s_cross = _cos(te.embed(product_text(fam[0])), te.embed(product_text(cross)))
        assert s_same > s_cross


# ---------- 向量索引：增删查 ----------

class TestVectorIndex:
    def _unit(self, dim, i):
        v = [0.0] * dim
        v[i % dim] = 1.0
        return v

    def test_add_search(self):
        idx = VectorIndex(dim=8)
        idx.add("a", self._unit(8, 0))
        idx.add("b", self._unit(8, 3))
        hits = idx.search(self._unit(8, 3), k=2)
        assert hits[0][0] == "b" and hits[0][1] > 0.99

    def test_incremental_add(self):
        idx = VectorIndex(dim=8)
        idx.add("a", self._unit(8, 1))
        idx.add("b", self._unit(8, 2))
        assert len(idx) == 2
        idx.add("c", self._unit(8, 5))
        assert [i for i, _ in idx.search(self._unit(8, 5), k=1)] == ["c"]
        assert len(idx) == 3

    def test_k_and_exclude(self):
        idx = VectorIndex(dim=4)
        for i, name in enumerate("abcd"):
            idx.add(name, self._unit(4, i))
        hits = idx.search(self._unit(4, 0), k=10, exclude="a")
        assert "a" not in [i for i, _ in hits]
        assert len(hits) == 3

    def test_pack_roundtrip(self):
        vec = [0.5, -0.25, 0.0, 1.0]
        blob = pack_vec(vec)
        assert isinstance(blob, bytes)
        assert unpack_vec(blob, 4) == pytest.approx(vec)


# ---------- 商品索引构建：字段回填 ----------

class TestBuildIndexes:
    def test_build_fills_retrieval_fields(self, tmp_path):
        ds = generate_dataset(seed=7, with_images=True, images_dir=tmp_path)
        products = ds.products[:20]
        img_idx, txt_idx = build_indexes(products)
        for p in products:
            assert p.phash and len(p.phash) == 16
            assert p.img_emb is not None and len(p.img_emb) == 512 * 4
            assert p.txt_emb is not None and len(p.txt_emb) == 1024 * 4
        assert len(img_idx) == len(txt_idx) == 20
        # 用自己的向量查 → 第一名是自己
        top_id, score = img_idx.search(unpack_vec(products[0].img_emb, 512), k=1)[0]
        assert top_id == products[0].product_id and score > 0.99

    def test_products_without_images(self):
        ds = generate_dataset(seed=42)  # 不生成图片文件
        products = ds.products[:10]
        img_idx, txt_idx = build_indexes(products)
        assert len(img_idx) == 0
        assert len(txt_idx) == 10
        assert products[0].phash is None and products[0].img_emb is None
        assert products[0].txt_emb is not None


# ---------- TC-A3-02：改图变体召回率 ≥0.9（② 评测下沉） ----------

class TestVariantRecall:
    def test_phash_variant_recall(self):
        """pHash 检索（TC-A3-02）：色彩/压缩域变体以距离≤10 找回原图 top-1，召回率 ≥0.9。"""
        tokens = [f"eval:{i}" for i in range(40)]
        base_hashes = {t: compute_phash(render_listing_image(t, "base")) for t in tokens}
        hits = 0
        for i, t in enumerate(tokens):
            variant = PHASH_PERTURBATIONS[i % len(PHASH_PERTURBATIONS)]
            q = compute_phash(render_listing_image(t, variant))
            best = min(tokens, key=lambda x: hamming_distance(q, base_hashes[x]))
            if best == t and hamming_distance(q, base_hashes[best]) <= 10:
                hits += 1
        assert hits / len(tokens) >= 0.90, f"pHash 变体召回率 {hits}/{len(tokens)}"

    def test_image_embedding_family_recall(self):
        """图像向量（TC-A3-03）：全变体（含构图类 crop/logo）top-1 命中同 token ≥0.9。"""
        emb = ImageEmbedder()
        tokens = [f"emb-eval:{i}" for i in range(40)]
        idx = VectorIndex(dim=512)
        for t in tokens:
            idx.add(t, emb.embed(render_listing_image(t, "base")))
        hits = 0
        for i, t in enumerate(tokens):
            variant = PERTURBATIONS[i % len(PERTURBATIONS)]
            top_id, _ = idx.search(emb.embed(render_listing_image(t, variant)), k=1)[0]
            hits += top_id == t
        assert hits / len(tokens) >= 0.90

    def test_text_family_neighbor_recall(self):
        """文本向量（标题+规格）：同族应在 top-5 邻居中出现（≥95% 的族成员）。"""
        ds = generate_dataset(seed=42)
        te = TextEmbedder([product_text(p) for p in ds.products])
        idx = VectorIndex(dim=1024)
        for p in ds.products:
            idx.add(p.product_id, te.embed(product_text(p)))
        family_products = [
            p for g in _groups(ds).values()
            if len(g) >= 3 and "trap" not in (g[0].gt_group_id or "")
            for p in g
        ]
        hit = 0
        for p in family_products:
            neighbors = [i for i, _ in idx.search(te.embed(product_text(p)), k=6, exclude=p.product_id)]
            if any(
                next(q for q in ds.products if q.product_id == n).gt_group_id == p.gt_group_id
                for n in neighbors
            ):
                hit += 1
        assert hit / len(family_products) >= 0.95, f"文本族召回 {hit}/{len(family_products)}"


def _groups(ds):
    groups: dict[str, list] = {}
    for p in ds.products:
        groups.setdefault(p.gt_group_id, []).append(p)
    return groups
