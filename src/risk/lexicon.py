"""品牌侵权词库（FR-R1）：知名商标种子 + 拼音/谐音/拆字变体映射。

技术方案 4.4.1：命中即 R_brand=1.0（品牌侵权后果是封店，权重最高）。
变体覆盖三类真实规避手法：拼音替换（耐ke）、谐音（奈克）、大小写混淆（NIKEe）。
词库以数据结构存在，支持热更新追加（生产环境可从外部文件/接口加载覆盖）。
图片 OCR 命中检测为预留位（需接入 OCR 管线后启用）。
"""

from __future__ import annotations

# canonical 品牌 → 变体列表（含正写；匹配统一小写、子串包含）
BRAND_LEXICON: dict[str, list[str]] = {
    # 运动服饰
    "耐克": ["耐克", "nike", "耐ke", "奈克", "nikee", "钩子鞋"],
    "阿迪达斯": ["阿迪达斯", "adidas", "adidaas", "阿迪", "三叶草"],
    "乔丹": ["乔丹", "jordan", "air jordan"],
    "新百伦": ["新百伦", "newbalance", "纽巴伦"],
    "斯凯奇": ["斯凯奇", "skechers"],
    "彪马": ["彪马", "puma"],
    "匡威": ["匡威", "converse"],
    "万斯": ["万斯", "vans", "范斯"],
    "李宁": ["李宁", "lining"],
    "安踏": ["安踏", "anta"],
    "北面": ["北面", "northface", "thenorthface"],
    "始祖鸟": ["始祖鸟", "arcteryx"],
    "加拿大鹅": ["加拿大鹅", "canadagoose", "大鹅"],
    "哥伦比亚": ["哥伦比亚", "columbia"],
    # 数码电子
    "苹果": ["苹果", "apple", "iphone", "airpods", "airpod"],
    "华为": ["华为", "huawei", "花为"],
    "荣耀": ["荣耀", "honor"],
    "小米": ["小米", "xiaomi", "红米", "redmi"],
    "三星": ["三星", "samsung"],
    "OPPO": ["oppo", "0pp0"],
    "vivo": ["vivo", "viv0"],
    "索尼": ["索尼", "sony"],
    "任天堂": ["任天堂", "nintendo", "switch"],
    "安克": ["安克", "anker", "安克尔"],
    "倍思": ["倍思", "baseus"],
    "罗马仕": ["罗马仕", "romoss"],
    "绿联": ["绿联", "ugreen"],
    "罗技": ["罗技", "logitech"],
    # 家电厨具
    "戴森": ["戴森", "dyson", "岱森"],
    "美的": ["美的", "midea"],
    "格力": ["格力", "gree"],
    "海尔": ["海尔", "haier"],
    "九阳": ["九阳", "joyoung"],
    "苏泊尔": ["苏泊尔", "supor"],
    "小熊电器": ["小熊电器", "bear电器"],
    "飞利浦": ["飞利浦", "philips"],
    # 家居日用
    "无印良品": ["无印良品", "muji", "无印"],
    "宜家": ["宜家", "ikea"],
    "膳魔师": ["膳魔师", "thermos", "膳莫师"],
    "象印": ["象印", "zojirushi"],
    "虎牌": ["虎牌", "tiger虎牌"],
    "特百惠": ["特百惠", "tupperware"],
    "乐扣乐扣": ["乐扣乐扣", "乐扣", "locklock"],
    "洁丽雅": ["洁丽雅"],
    "天堂": ["天堂", "天堂牌"],
    "OtterBox": ["otterbox", "奥特盒"],
    # 美妆奢品
    "雅诗兰黛": ["雅诗兰黛", "estee"],
    "兰蔻": ["兰蔻", "lancome", "兰冠"],
    "欧莱雅": ["欧莱雅", "loreal"],
    "香奈儿": ["香奈儿", "chanel"],
    "古驰": ["古驰", "gucci"],
    "路易威登": ["路易威登", "louisvuitton", "老花"],
    "劳力士": ["劳力士", "rolex"],
    # 玩具
    "乐高": ["乐高", "lego"],
}

# 小写词条 → canonical；按长度降序扫描，优先命中更具体的变体
ALL_TERMS: dict[str, str] = {
    term.lower(): canonical
    for canonical, variants in BRAND_LEXICON.items()
    for term in variants
}
_TERMS_BY_LENGTH: list[tuple[str, str]] = sorted(
    ALL_TERMS.items(), key=lambda kv: -len(kv[0])
)


def iter_brand_hits(text: str):
    """迭代文本中全部品牌词命中，逐个产出 (起始位置, 命中词, canonical)。"""
    if not text:
        return
    lowered = text.lower()
    for term, canonical in _TERMS_BY_LENGTH:
        start = 0
        while (i := lowered.find(term, start)) != -1:
            yield i, term, canonical
            start = i + 1


def find_brand_hit(text: str) -> tuple[str, str] | None:
    """在文本中查找品牌词命中，返回 (命中词, canonical 品牌)；未命中返回 None。"""
    for _, term, canonical in iter_brand_hits(text):
        return term, canonical
    return None
