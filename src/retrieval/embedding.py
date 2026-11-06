"""图/文向量嵌入（FR-A3 精排召回；维度契约见 TC-A3-01：图 512 / 文 1024）。

演示环境（无 GPU / 不下载 CLIP·BGE 权重）下的轻量确定性实现：
- ImageEmbedder：32×16 灰度缩略 → 去均值 → L2——保留空间结构，抗全局亮度变化
- TextEmbedder：字符 3-gram TF-IDF，hashing trick 定长 1024 维
两者接口与真实实现（Chinese-CLIP / BGE）对齐：embed(bytes|str) → unit vector。
"""

from __future__ import annotations

import hashlib
import io
import math
import struct
from collections import Counter

from PIL import Image

IMG_DIM = 512   # 32×16
TXT_DIM = 1024
_NGRAMS = (2, 3)  # 2/3-gram 混合：短规格值（"黑色"）与长值（"316不锈钢"）都留痕


def _l2(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


class ImageEmbedder:
    def embed(self, data: bytes) -> list[float]:
        img = Image.open(io.BytesIO(data)).convert("L").resize((32, 16))
        px = list(img.tobytes())
        mean = sum(px) / len(px)
        return _l2([p - mean for p in px])


class TextEmbedder:
    """先 fit 语料（IDF），再 embed 单条标题。"""

    def __init__(self, corpus: list[str]):
        df: Counter = Counter()
        for text in corpus:
            df.update(set(self._ngrams(text)))
        n = max(len(corpus), 1)
        self._idf = {
            g: math.log((1 + n) / (1 + c)) + 1.0 for g, c in df.items()
        }

    @staticmethod
    def _ngrams(text: str) -> list[str]:
        text = text.strip()
        grams: list[str] = []
        for n in _NGRAMS:
            grams.extend(text[i:i + n] for i in range(max(len(text) - n + 1, 0)))
        return grams

    @staticmethod
    def _slot(gram: str) -> int:
        digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
        return int.from_bytes(digest, "big") % TXT_DIM

    def embed(self, text: str) -> list[float]:
        tf = Counter(self._ngrams(text))
        vec = [0.0] * TXT_DIM
        for gram, count in tf.items():
            weight = (1.0 + math.log(count)) * self._idf.get(gram, 1.0)
            vec[self._slot(gram)] += weight
        return _l2(vec)


def product_text(p) -> str:
    """商品嵌入文本 = 标题 + 结构化规格值（规格来自 listing 本身，非标注）。

    真实系统将结构化属性拼入文档文本再嵌入：同款族共享完整规格串，
    抵御标题 SEO 改写带来的噪声。
    """
    from src.models import Product  # 延迟导入避免循环依赖

    assert isinstance(p, Product)
    specs = " ".join(str(v) for v in p.specs.values()) if p.specs else ""
    return f"{p.title} {specs}".strip()


def pack_vec(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def unpack_vec(blob: bytes, dim: int) -> list[float]:
    return list(struct.unpack(f"<{dim}f", blob))
