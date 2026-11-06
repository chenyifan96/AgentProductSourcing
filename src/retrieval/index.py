"""向量索引与商品索引构建（FR-A3）。

VectorIndex：精确余弦暴力检索。当前数据规模（数百商品）下暴力即最优解；
接口对齐 FAISS 用法（add / search），数据量上万时可在不改调用方的前提下替换。
（偏离说明：技术方案写 FAISS，演示环境 Python 3.14 无 faiss-cpu wheel，
自研等价索引——功能与测试契约不变。）
"""

from __future__ import annotations

import math
from pathlib import Path

from src.models import Product
from src.retrieval.embedding import (
    IMG_DIM,
    TXT_DIM,
    ImageEmbedder,
    TextEmbedder,
    pack_vec,
    product_text,
    unpack_vec,
)
from src.retrieval.phash import compute_phash


class VectorIndex:
    """单位向量余弦索引：add 幂等覆盖同 id，search 返回 [(id, cos)] 降序。"""

    def __init__(self, dim: int):
        self.dim = dim
        self._vectors: dict[str, list[float]] = {}

    def add(self, id: str, vec: list[float]) -> None:
        if len(vec) != self.dim:
            raise ValueError(f"向量维度 {len(vec)} != 索引维度 {self.dim}")
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        self._vectors[id] = [x / norm for x in vec]

    def search(self, vec: list[float], k: int = 10, exclude: str | None = None) -> list[tuple[str, float]]:
        if len(vec) != self.dim:
            raise ValueError(f"查询向量维度 {len(vec)} != 索引维度 {self.dim}")
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        q = [x / norm for x in vec]
        scores = [
            (id, sum(a * b for a, b in zip(q, v)))
            for id, v in self._vectors.items() if id != exclude
        ]
        scores.sort(key=lambda t: t[1], reverse=True)
        return scores[:k]

    def __len__(self) -> int:
        return len(self._vectors)


def build_indexes(products: list[Product]) -> tuple[VectorIndex, VectorIndex]:
    """计算并回填 phash / img_emb / txt_emb，构建图/文双索引。

    有图片文件的商品进图像索引并计算 pHash；无图商品仅进文本索引。
    """
    img_idx, txt_idx = VectorIndex(IMG_DIM), VectorIndex(TXT_DIM)
    embedder = ImageEmbedder()
    text_embedder = TextEmbedder([product_text(p) for p in products])

    for p in products:
        txt_vec = text_embedder.embed(product_text(p))
        p.txt_emb = pack_vec(txt_vec)
        txt_idx.add(p.product_id, txt_vec)
        if p.images:
            path = Path(p.images[0])
            if path.exists():
                data = path.read_bytes()
                p.phash = compute_phash(data)
                img_vec = embedder.embed(data)
                p.img_emb = pack_vec(img_vec)
                img_idx.add(p.product_id, img_vec)
    return img_idx, txt_idx
