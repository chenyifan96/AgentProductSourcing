"""统一数据模型（FR-A1）：三平台数据归一到 Product；MatchPair/Opportunity 为管线中间与输出实体。

字段对齐技术方案 4.1（Product Schema）与第 6 章（表结构）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

PLATFORMS = ("taobao", "pdd", "xianyu")


@dataclass
class Seller:
    """卖家/店铺指标（FR-R5 输入；闲鱼等价指标在 Adapter 归一化时映射到此结构）。"""

    shop_name: str = ""
    shop_age_months: int | None = None
    rating: float | None = None
    sales_30d: int | None = None
    dispute_rate: float | None = None
    review_img_ratio: float | None = None  # 评价图占比


@dataclass
class Product:
    """统一商品模型：三平台原始数据归一化后的唯一形态。"""

    product_id: str  # {platform}_{native_id}
    platform: str  # taobao | pdd | xianyu
    title: str
    price: float  # 价格缺失的商品在 Adapter 层已剔除（FR-A4）
    images: list[str] = field(default_factory=list)
    specs: dict | None = None  # 结构化属性（T6 LLM 抽取 / 生成器预填）
    seller: Seller | None = None
    category: str = ""
    extra: dict = field(default_factory=dict)  # free_shipping/coupon 等平台附加信息
    source: str = "mock"  # mock | api | crawl
    crawl_time: str = ""  # ISO 8601
    # —— 检索冗余字段（T5 填充，FR-A3）——
    phash: str | None = None
    img_emb: bytes | None = None  # 图像向量序列化
    txt_emb: bytes | None = None  # 标题向量序列化
    # —— 标注字段（模拟数据生成器写入，供 F1 / trap-FPR 评测，FR-M7/M8）——
    gt_group_id: str | None = None  # 同款族标注：同值即同款
    gt_tags: list[str] = field(default_factory=list)  # trap/brand_risk/price_anomaly/bad_seller


@dataclass
class MatchPair:
    """匹配对：采购侧(src) × 销售侧(dst) 的同款判定结果。"""

    pair_id: str
    src_id: str
    dst_id: str
    sim_img: float | None = None
    sim_txt: float | None = None
    sim_attr: float | None = None
    sim_final: float | None = None
    verdict: str | None = None  # same | similar | different
    confidence: float | None = None  # [0,1]
    judge_reason: str | None = None
    status: str = "pending"  # pending | auto | review | rejected | confirmed | dropped


@dataclass
class CostItem:
    """成本明细项（FR-P1）。assumption=True 表示该值来自配置默认假设而非显式提供（FR-P3）。"""

    key: str  # purchase_price/shipping_in/shipping_out/packaging/commission/payment/ad
    label: str
    amount: float
    assumption: bool = False


@dataclass
class Opportunity:
    """推送机会：一个匹配对的完整利润-风险-策略档案（FR-O2）。"""

    opp_id: str
    pair_id: str
    src_product_id: str
    dst_product_id: str
    sell_price: float
    cost_items: list[CostItem] = field(default_factory=list)
    gross_profit: float = 0.0
    margin: float = 0.0
    est_monthly_sales: int = 0
    est_monthly_profit: float = 0.0
    profit_detail: dict = field(default_factory=dict)  # FR-P2/P4/P5 审计明细：中位数样本/口径/敏感度
    risk_score: float = 0.0
    risk_detail: dict = field(default_factory=dict)  # {brand:{score,evidence}, price:{...}, seller:{...}, grade}
    score: float = 0.0  # 综合评分（FR-O1）
    score_factors: dict = field(default_factory=dict)  # norm_margin/demand/risk_free/competition 四因子落库
    strategy_detail: dict = field(default_factory=dict)  # T10 决策树输出：首批量/预算/六要素清单/不介入理由
    strategy: str = ""  # stockpile | dropship | watch
    plan_md: str | None = None  # 方案卡片（FR-O6）
    created_at: str = ""
