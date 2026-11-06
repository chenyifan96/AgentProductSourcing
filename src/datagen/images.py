"""确定性合成图片渲染（技术方案 9.3：同款族图片变体，考验 CLIP 而非 pHash）。

每个商品图由 (seed, product_id, variant) 唯一决定：
- base     基图（同族共享构图基因）
- recolor  换背景色
- logo     加角标（品牌风险样本写入品牌词文字，供 OCR 路径）
- crop     裁剪边缘后回缩
- compress 强压缩（JPEG 质量 30）
"""

from __future__ import annotations

import io
import random

from PIL import Image, ImageDraw

SIZE = 224
VARIANTS = ("base", "recolor", "logo", "crop", "compress")


def render_listing_image(token: str, variant: str, brand_text: str | None = None) -> bytes:
    """渲染一张合成商品图，返回 JPEG 字节。同 token+variant 输出逐字节一致。"""
    rng = random.Random(token)
    bg = [rng.randint(30, 200) for _ in range(3)]
    if variant == "recolor":
        bg = [min(255, c + 45) for c in bg]
    img = Image.new("RGB", (SIZE, SIZE), tuple(bg))
    draw = ImageDraw.Draw(img)
    for _ in range(rng.randint(3, 6)):
        x0, x1 = sorted(rng.randint(10, SIZE - 10) for _ in range(2))
        y0, y1 = sorted(rng.randint(10, SIZE - 10) for _ in range(2))
        xy = [x0, y0, x1, y1]
        color = tuple(rng.randint(0, 255) for _ in range(3))
        if rng.random() < 0.5:
            draw.rectangle(xy, fill=color)
        else:
            draw.ellipse(xy, fill=color)
    if variant == "logo":
        draw.rectangle([SIZE - 80, SIZE - 60, SIZE - 12, SIZE - 12], fill=(255, 255, 255))
        draw.text((SIZE - 74, SIZE - 48), brand_text or "LOGO", fill=(0, 0, 0))
    if variant == "crop":
        img = img.crop((22, 22, SIZE - 22, SIZE - 22)).resize((SIZE, SIZE))
    quality = 30 if variant == "compress" else 88
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()
