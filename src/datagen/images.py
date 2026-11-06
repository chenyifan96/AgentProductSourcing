"""确定性合成图片渲染（技术方案 9.3：同款族图片变体，考验 CLIP 而非 pHash）。

模拟「真实商品图」形态：平滑渐变背景 + 少量大块柔和主体（非硬边拼贴），
使 pHash 对换色/压缩稳健、对裁剪轻度敏感——与真实平台图片的检索难度一致。

每个商品图由 (seed, product_id, variant) 唯一决定：
- base     基图
- recolor  背景色相偏移
- logo     右下角标（品牌风险样本写入品牌词文字，供 OCR 路径）
- crop     裁剪边缘后回缩（轻微构图变化）
- compress 强压缩（JPEG 质量 30）
"""

from __future__ import annotations

import io
import random

from PIL import Image, ImageDraw, ImageFilter

SIZE = 224
VARIANTS = ("base", "recolor", "logo", "crop", "compress")


def _smooth_bg(rng: random.Random, hue_shift: int = 0) -> Image.Image:
    """垂直渐变背景：模拟影棚布光。"""
    top = rng.randint(120, 210)
    bottom = max(40, top - rng.randint(30, 80))
    if hue_shift:  # recolor：整体明度/色相扰动
        top = min(255, top + hue_shift)
        bottom = max(0, bottom + hue_shift)
    img = Image.new("L", (1, SIZE))
    for y in range(SIZE):
        img.putpixel((0, y), int(top + (bottom - top) * y / SIZE))
    return img.resize((SIZE, SIZE)).convert("RGB")


def render_listing_image(token: str, variant: str, brand_text: str | None = None) -> bytes:
    """渲染一张合成商品图，返回 JPEG 字节。同 token+variant 输出逐字节一致。"""
    rng = random.Random(token)
    img = _smooth_bg(rng, hue_shift=28 if variant == "recolor" else 0)
    draw = ImageDraw.Draw(img)
    # 2~3 个大块柔和主体（模拟商品主体+阴影），占画面 30%~60%
    for _ in range(rng.randint(2, 3)):
        cx, cy = rng.randint(60, SIZE - 60), rng.randint(60, SIZE - 60)
        r = rng.randint(35, 65)
        shade = rng.randint(30, 110)
        if rng.random() < 0.5:
            draw.ellipse([cx - r, cy - int(r * 0.9), cx + r, cy + int(r * 0.9)], fill=(shade, shade, shade))
        else:
            draw.rounded_rectangle([cx - r, cy - r, cx + r, cy + r], radius=r // 3,
                                   fill=(shade, shade, shade))
    img = img.filter(ImageFilter.GaussianBlur(2))  # 柔化边缘，贴近实拍
    if variant == "logo":
        draw = ImageDraw.Draw(img)
        draw.rectangle([SIZE - 86, SIZE - 58, SIZE - 12, SIZE - 12], fill=(245, 245, 245))
        draw.text((SIZE - 80, SIZE - 46), brand_text or "LOGO", fill=(20, 20, 20))
    if variant == "crop":
        img = img.crop((20, 20, SIZE - 20, SIZE - 20)).resize((SIZE, SIZE))
    quality = 30 if variant == "compress" else 88
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()
