"""检索基建包：pHash + 图/文向量索引。"""

from src.retrieval.embedding import (
    IMG_DIM,
    TXT_DIM,
    ImageEmbedder,
    TextEmbedder,
    pack_vec,
    product_text,
    unpack_vec,
)
from src.retrieval.index import VectorIndex, build_indexes
from src.retrieval.phash import compute_phash, hamming_distance

__all__ = [
    "IMG_DIM",
    "TXT_DIM",
    "ImageEmbedder",
    "TextEmbedder",
    "pack_vec",
    "product_text",
    "unpack_vec",
    "VectorIndex",
    "build_indexes",
    "compute_phash",
    "hamming_distance",
]
