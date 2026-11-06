"""pHash 感知哈希（FR-A3 图片粗召回）。

流程：灰度 32×32 → 全局去均值（抗整体亮度/换色）→ 4×4 均值池化到 8×8
→ 二维 DCT-II → 64 系数对中位数取阈值 → 64-bit 指纹（16 hex）。
纯 Python 实现即可满足规模（数百商品）；无需 numpy。
"""

from __future__ import annotations

import io
import math

from PIL import Image

_SIZE = 32      # 输入缩放尺寸
_BLOCK = 4      # 4×4 均值池化 → 8×8
_N = _SIZE // _BLOCK  # 8


def _dct_matrix(n: int) -> list[list[float]]:
    """DCT-II 基矩阵：M[u][x] = cos(pi*(2x+1)*u/(2n))。"""
    return [
        [math.cos(math.pi * (2 * x + 1) * u / (2 * n)) for x in range(n)]
        for u in range(n)
    ]


_MAT = _dct_matrix(_N)


def _dct2(block: list[list[float]]) -> list[list[float]]:
    """可分离二维 DCT：先行变换再列变换。"""
    rows = [
        [sum(block[r][x] * _MAT[u][x] for x in range(_N)) for u in range(_N)]
        for r in range(_N)
    ]
    return [
        [sum(rows[r][v] * _MAT[u][r] for r in range(_N)) for v in range(_N)]
        for u in range(_N)
    ]


def compute_phash(data: bytes) -> str:
    """图片字节 → 64-bit hex 指纹；同图恒等，换色/压缩等扰动汉明距离小。"""
    img = Image.open(io.BytesIO(data)).convert("L").resize((_SIZE, _SIZE))
    px = list(img.tobytes())
    mean = sum(px) / len(px)
    # 去均值 + 均值池化
    block = [
        [
            sum(
                px[(r * _BLOCK + dr) * _SIZE + (c * _BLOCK + dc)] - mean
                for dr in range(_BLOCK) for dc in range(_BLOCK)
            ) / (_BLOCK * _BLOCK)
            for c in range(_N)
        ]
        for r in range(_N)
    ]
    flat = [v for row in _dct2(block) for v in row]
    sorted_coeffs = sorted(flat)
    median = sorted_coeffs[len(sorted_coeffs) // 2]
    value = 0
    for i, c in enumerate(flat):
        if c > median:
            value |= 1 << (63 - i)
    return f"{value:016x}"


def hamming_distance(h1: str, h2: str) -> int:
    return (int(h1, 16) ^ int(h2, 16)).bit_count()
