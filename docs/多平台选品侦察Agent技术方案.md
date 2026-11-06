  # 多平台选品侦察 Agent 技术方案

> 版本：v1.0 ｜ 日期：2026-11-05
> 场景：淘宝 / 拼多多 / 闲鱼跨平台选品侦察（低买高卖套利机会发现）

---

## 目录

1. [项目概述](#1-项目概述)
2. [需求分析](#2-需求分析)
3. [系统总体架构](#3-系统总体架构)
4. [核心模块详细设计](#4-核心模块详细设计)
5. [Agent 编排设计](#5-agent-编排设计)
6. [数据模型设计](#6-数据模型设计)
7. [技术选型与论证](#7-技术选型与论证)
8. [合规与安全设计](#8-合规与安全设计)
9. [Demo 实现方案](#9-demo-实现方案)
10. [工程化与演进路线](#10-工程化与演进路线)
11. [开发计划与里程碑](#11-开发计划与里程碑)
12. [风险与应对](#12-风险与应对)

---

## 1. 项目概述

### 1.1 业务背景

虚拟商品卖家希望在淘宝、拼多多、闲鱼三个平台间完成跨平台选品：在低价平台（通常是拼多多/闲鱼）采购，在高价平台（通常是淘宝）销售，赚取差价。人工选品面临三个痛点：

- **信息割裂**：同一商品在三平台的标题写法、图片风格、定价策略完全不同，人工比价效率极低；
- **计算复杂**：真实利润需要扣除运费、平台佣金、推广成本，毛利被显著压缩，肉眼比价会严重高估收益；
- **暗坑多**：品牌侵权导致封店、异常低价是假货信号、劣质供应商发货不稳定——任何一个坑都可能吞噬全部利润。

本项目构建一套**全自动 AI Agent 系统**，端到端完成「发现同款 → 算清利润 → 排查风险 → 推送可执行方案」的闭环。

### 1.2 设计目标

| 目标 | 衡量标准 |
|---|---|
| 匹配准 | 同款判定准确率 ≥ 90%（模拟标注集上），低置信度样本不硬判、送人工复核 |
| 算得清 | 利润明细可解释、可追溯，每一分钱成本有出处 |
| 风险全 | 品牌侵权 / 价格异常 / 供应商资质三类风险全覆盖，高风险一票否决 |
| 能执行 | 输出的机会附带「一件代发 or 囤货」的可执行操作清单，而非数据罗列 |
| 可演进 | 平台适配器化设计，未来接入真实数据源/新平台不改核心逻辑 |

### 1.3 核心设计决策（先给结论）

1. **架构形态**：确定性管线为主干 + LLM 节点做语义判断的 **LangGraph 状态机工作流**。不采用完全开放的 ReAct 自由循环——选品流程步骤固定、顺序明确，状态机可控性、可调试性远高于自由 Agent，且成本可预算。
2. **匹配策略**：**多信号漏斗**——传统信号（关键词/pHash）粗召回 → 向量信号（CLIP 图像 + 文本 Embedding）精排 → LLM 结构化属性对齐 + 终审裁决。单靠向量相似度无法区分「同款」与「高度相似的同类款」，属性硬约束是关键。
3. **利润与风险**：规则引擎（费率表/统计检测/品牌词库）负责可解释的确定性计算，LLM 只负责语义灰区判断（如「疑似仿品标题」）。**确定性优先，LLM 兜底**。
4. **Demo 数据**：以高仿真模拟数据集驱动完整管线（含刻意注入的同款对与风险样本），文档中给出真实数据源的接入设计。理由见 [第 9 章](#9-demo-实现方案)。

---

## 2. 需求分析

### 2.1 功能需求（对应题目四大工作流）

| # | 工作流 | 输入 | 输出 | 核心难点 |
|---|---|---|---|---|
| F1 | 跨平台同款匹配 | 三平台商品池（图/标题/规格） | 匹配对（含置信度与判定依据） | 同款 ≠ 相似：图文都可能「像而非同」 |
| F2 | 利润计算 | 匹配对 + 价格 | 毛利/毛利率 + 成本明细 | 佣金/推广/运费的平台差异与类目差异 |
| F3 | 风险评估 | 匹配对 + 卖家信息 | 风险等级 + 风险明细 | 侵权识别、假货价格信号、卖家资质 |
| F4 | 机会推送 | F2+F3 结果 | Top-N 机会 + 执行方案（代发/囤货） | 决策依据要可解释，方案要可落地 |

### 2.2 非功能需求

- **N1 合规**（题目硬性要求）：仅做公开信息采集与分析，严禁虚假交易；详见第 8 章。
- **N2 可解释**：每个机会的每项分数可下钻到原始证据（哪张图、哪个词、哪条价格记录）。
- **N3 可配置**：费率、权重、阈值全部配置化（YAML），不写死在代码里。
- **N4 成本可控**：LLM 调用分档——粗筛不用 LLM、终审用强模型、批量结构化抽取用便宜模型。
- **N5 容错降级**：单个商品/单次 LLM 调用失败不阻断整条管线。

### 2.3 系统边界（明确不做什么）

- 不做自动下单、自动上架、虚假流量等任何交易行为；
- 不做账号池、验证码绕过等对抗性采集；
- 不做支付、物流对接——推送方案到「可执行清单」为止。

---

## 3. 系统总体架构

### 3.1 架构总览

```
┌─────────────────────────────────────────────────────────────────┐
│  交互层                                                          │
│  CLI（批处理入口） │ Web Dashboard（结果展示/人工复核 HITL）        │
├─────────────────────────────────────────────────────────────────┤
│  Agent 编排层（LangGraph StateGraph）                             │
│                                                                 │
│   ┌──────┐   ┌──────┐   ┌──────┐   ┌──────┐   ┌──────┐   ┌──────┐ │
│   │plan  │→ │collect│→ │match │→ │profit│→ │risk  │→ │report│ │
│   └──────┘   └──────┘   └──┬───┘   └──────┘   └──────┘   └──────┘ │
│       ↑                   │置信度不足                              │
│       └──── 补充采集(re-collect, ≤2次) ←──┘                        │
│       （risk 高 → 剔除；0.7<c<0.9 → 人工复核队列）                    │
├─────────────────────────────────────────────────────────────────┤
│  工具层（Tools，由编排层按需调用）                                   │
│  ├─ 采集：PlatformAdapter×3（taobao/pdd/xianyu，模拟实现+真实接口位）│
│  ├─ 检索：ImageEmbedder(CLIP) │ TextEmbedder(BGE) │ pHashIndex     │
│  ├─ 抽取：SpecExtractor（LLM 结构化属性抽取）                       │
│  ├─ 计算：FeeCalculator（费率表）│ PriceStats（IQR/z-score）        │
│  ├─ 风险：BrandChecker（词库+OCR）│ SellerScorer（规则）             │
│  └─ 输出：ReportGenerator（MD/HTML）│ Notifier（Webhook，可选）      │
├─────────────────────────────────────────────────────────────────┤
│  数据层                                                          │
│  SQLite（商品/匹配对/机会） │ FAISS（图文向量） │ config.yaml         │
│  （品牌词库 brand_db.txt │ 平台费率表 fees.yaml）                    │
└─────────────────────────────────────────────────────────────────┘
```

### 3.2 端到端数据流

```
关键词/类目任务
   │
   ▼
[collect] 三平台采集 → 标准化 Product schema → 入库 + 向量化
   │
   ▼
[match]   跨平台两两比对：粗召回(pHash+关键词) → 精排(CLIP+文本向量)
          → 属性对齐(LLM抽取硬约束) → LLM终审 → MatchPair(置信度)
   │
   ▼
[profit]  对每个 MatchPair：目标售价 → 成本分解 → 毛利/毛利率
   │
   ▼
[risk]    品牌侵权(词库+OCR+LLM) ∪ 价格异常(统计) ∪ 卖家资质(规则)
          → 风险分 [0,1] + 等级（高 → 一票否决剔除）
   │
   ▼
[report]  综合评分排序 → Top-N 机会 → LLM 生成执行方案 → 报告+推送
```

### 3.3 分层职责与依赖原则

- **上层依赖下层，禁止跨层调用**：编排层只通过工具层访问数据层；
- **工具无状态**：所有中间状态收敛到 LangGraph 的共享 State（见 5.2），工具可独立单测；
- **平台差异隔离在 Adapter**：新增平台只需实现 `search() / parse() / normalize()` 三个方法。

---

## 4. 核心模块详细设计

### 4.1 数据采集与标准化层

**统一商品模型（Product Schema）**——三平台数据源无论真实或模拟，均归一到同一结构：

```json
{
  "product_id": "pdd_00123",
  "platform": "pdd",                          // taobao | pdd | xianyu
  "title": "【厂家直供】316不锈钢保温杯 500ml 大容量",
  "price": 19.9,
  "images": ["https://.../1.jpg"],
  "specs": { "brand": "无品牌", "material": "316不锈钢", "capacity": "500ml" },
  "seller": {
    "shop_name": "XX居家日用旗舰店",
    "shop_age_months": 36, "rating": 4.8,
    "sales_30d": 12000, "dispute_rate": 0.005
  },
  "category": "保温杯",
  "extra": { "free_shipping": true, "coupon": 3 },
  "source": "mock",                           // mock | api | crawl
  "crawl_time": "2026-11-05T12:00:00+08:00"
}
```

**平台适配器（Adapter 模式）**：

```python
class PlatformAdapter(ABC):
    @abstractmethod
    async def search(self, keyword: str, limit: int) -> list[RawItem]: ...
    @abstractmethod
    def normalize(self, raw: RawItem) -> Product: ...   # 平台字段 → 统一 schema
```

> **设计意图**：Demo 中 Adapter 的实现是 `MockAdapter`（读模拟数据集）；生产环境替换为 `OpenPlatformAdapter`（淘宝开放平台/多多进宝等官方 API）或第三方电商数据 API，**核心管线零改动**。这是「模拟数据为主」策略在架构上的支撑点。

### 4.2 跨平台同款匹配引擎（技术核心）

#### 4.2.1 问题定义

> 给定采购平台商品 `a` 与销售平台商品集合 `B`，找出 `B` 中与 `a` 为**同一款商品**的 `b`，并给出置信度。

难点：「同款」是**离散的强判定**（同一工厂同一 SKU），而向量相似度输出的是**连续的相似信号**——高相似可能是同款，也可能是同款不同容量、同款仿品、同类竞品。因此采用**漏斗式多信号融合**，逐层收紧。

#### 4.2.2 四级漏斗

```
候选池（跨平台全量，~10²-10³ 级）
   │ ① 粗召回（毫秒级，砍掉 90%+）
   │    类目相同 ∪ 关键词倒排命中 ∪ pHash 汉明距离 ≤ 10
   ▼
候选对集（~10¹ 级）
   │ ② 向量精排（CLIP + 文本 Embedding）
   │    sim_final = 0.4·sim_clip + 0.3·sim_bge + 0.3·sim_attr   （权重可配置）
   │    取 Top-K（K=5）且 sim_final ≥ 0.55
   ▼
精排候选对（每商品 ≤5 对）
   │ ③ 属性硬约束（LLM 结构化抽取，缓存结果）
   │    品牌/型号/容量/颜色/数量/材质 任一硬属性冲突 → 直接否决
   │    例：500ml vs 750ml ≠ 同款；白色 vs 黑色 → 降级为「同款多色」
   ▼
存活对
   │ ④ LLM 终审（强模型，带判定依据）
   │    Prompt 输入：双方结构化卡片（标题/属性/价格/主图 URL）
   │    输出 JSON：{ verdict: same|similar|different,
   │                 confidence: 0-1, reason: "..." }
   ▼
MatchPair（verdict=same 且 confidence 分档路由）
   ├── c ≥ 0.90 → 自动确认
   ├── 0.70 ≤ c < 0.90 → 人工复核队列（HITL）
   └── c < 0.70 → 丢弃
```

#### 4.2.3 各级信号的设计理由

| 信号 | 解决什么问题 | 局限（为什么不能单用） |
|---|---|---|
| pHash（粗召回） | 完全同图的盗图卖家秒级定位 | 商家会改图（加 logo/换背景），召回不全，只能当加速器 |
| CLIP 图像向量 | 改图后的同款仍可命中 | 同品类商品外观天然相似（保温杯长得都像），区分不开型号 |
| BGE 标题向量 | 标题换写法仍可命中（"316不锈钢保温杯"≈"真空焖茶杯"） | 电商标题堆砌关键词，语义向量噪声大 |
| **属性硬约束** | **区分「同款」与「相似」的关键**：容量/型号/数量是离散可判等的 | 依赖抽取质量，故配 LLM 抽取 + 置信度 |
| LLM 终审 | 综合多义性场景（同款多色、组合装、赠品差异） | 贵且慢 → 只对漏斗末端的少量对调用 |

#### 4.2.4 Prompt 设计（属性抽取 / 终审）

**SpecExtractor（便宜模型，批量）：**

```
你是电商商品信息结构化助手。从商品标题和规格描述中抽取以下字段，
无法确定时填 null，不要猜测：
brand(品牌), model(型号), capacity(容量), color(颜色),
material(材质), quantity(数量/规格), style(款式关键词)
仅输出 JSON。
标题：{title}
规格：{specs_raw}
```

**MatchJudge（强模型，漏斗末端）：**

```
你是电商同款判定专家。判断商品 A（采购候选）与商品 B（在售对标）
是否为同一款商品。

判定规则：
- 容量/型号/数量任一不同 → different
- 仅颜色不同 → same（记为同款多色）
- 品牌不同但外观与规格完全一致 → similar（疑似仿品/白牌，交风险模块）
- 图片相似但无法确认规格一致 → confidence ≤ 0.7

商品A：{structured_a}
商品B：{structured_b}
仅输出 JSON：{verdict, confidence, reason}
```

#### 4.2.5 质量评估

模拟数据集预置**标注答案**（生成时即知道哪些是同款），自动计算 Precision / Recall / F1，作为 Demo 的量化结果写入报告。这也是权重调参（grid search 0.2~0.6 步长）的依据。

### 4.3 利润计算引擎

#### 4.3.1 成本模型

**目标售价**（在高价平台的竞争力定价）：

```
sell_price = median(同款高价平台在售价) × competitiveness_factor
             competitiveness_factor 默认 0.95（略低于市场中位数抢占曝光）
```

**成本分解**（全部项可配置于 `fees.yaml`，逐项可追溯）：

```
cost = purchase_price                 # 采购价（低价平台到手价，扣店铺券）
     + shipping_in                    # 采购运费（默认 0，低价平台多包邮）
     + shipping_out(weight, province) # 发货运费（按重量×区域价目表）
     + packaging                     # 包装耗材（默认 1.0 元/单）
     + sell_price × commission_rate   # 平台佣金（按平台×类目费率表）
     + sell_price × payment_rate      # 支付手续费（默认 1%）
     + sell_price × ad_rate           # 预计推广费率（默认 5%，可按类目调整）

gross_profit   = sell_price − cost
margin         = gross_profit / sell_price
monthly_profit = gross_profit × est_monthly_sales
                 est_monthly_sales = 高价平台同款 30 天销量 × 0.3（新店份额假设）
```

#### 4.3.2 平台费率表（示例，生产环境需以官方最新费率为准）

```yaml
platform_fees:
  taobao:  { commission: 0.006~0.05(按类目), payment: 0.01, ad_default: 0.05 }
  pdd:     { commission: 0.006,          payment: 0.01, ad_default: 0.03 }
  xianyu:  { commission: 0.0,            payment: 0.0,  ad_default: 0.01 }  # 个人闲置流量小
```

#### 4.3.3 设计要点

- **保守定价假设**：折价系数、推广费率宁可高估成本、低估售价，过滤掉边际机会（宁可漏过、不可误推）；
- **敏感度分析**：对 margin ∈ [5%, 40%] 的临界机会，输出推广费率 ±2pp、售价 ±10% 下的利润区间，标注「利润脆弱度」；
- 所有中间量（如 median 的样本集）随结果落库，保证可审计。

### 4.4 风险评估引擎

三类风险独立打分（0=无风险，1=极高风险），**任何一类 ≥ 0.8 直接一票否决**，否则加权合成：

```
risk = 0.4·R_brand + 0.35·R_price + 0.25·R_seller
等级：risk < 0.3 低 │ 0.3~0.6 中 │ ≥ 0.6 高（高 → 剔除出推荐池）
```

#### 4.4.1 品牌侵权风险 R_brand（权重最高，因为后果是封店）

```
检查链（短路求值，命中即停）：
1. 标题/属性 命中品牌词库（知名商标 + 常见变体：拼音/谐音/拆字）
   → R_brand = 1.0，证据=命中词与位置
2. 图片 OCR 文字命中品牌词库 → R_brand = 1.0
3. LLM 灰区判断（仅对规则未命中的样本，抽检 20%）：
   "标题/图片是否暗示为某品牌正品或高仿？" → 是 → R_brand = 0.9
4. 未命中且无暗示 → R_brand = 0.0（白牌/无品牌）
```

词库设计：内置 100+ 知名商标种子（含变体映射，如 `耐克/nike/NIKEe/奈克`），支持热更新追加。

#### 4.4.2 价格异常风险 R_price（假货/骗局信号）

```
对每个同款组的价格分布 {p1..pn}：
- z = (purchase_price − mean) / std；z ≤ −2 或 价格低于 P5 分位
  → R_price = 0.9，标记「异常低价，疑似假货/骗局」
- 价格历史（多轮采集）变异系数 CV > 0.3 → R_price += 0.4「价格不稳」
- 明显高于分布（z ≥ 2）→ R_price = 0.3「采购价无优势」（不是坑，但没肉）
```

> 单点价格无法判断异常，**同款组的价格分布本身就是风险检测的上下文**——这是匹配引擎与风险引擎的数据耦合点，也是「先匹配后风控」这一流程顺序的原因。

#### 4.4.3 供应商资质风险 R_seller（规则打分，可解释）

```
R_seller = 1 − Σ wᵢ·norm(指标ᵢ)
指标与权重：经营年限(0.2) 店铺评分(0.2) 30天销量(0.2)
           纠纷率(0.25, 负向) 评价图占比(0.15)
示例阈值：经营 < 6 个月 → 该项 0 分；纠纷率 > 2% → R_seller 直接 ≥ 0.7
```

闲鱼特殊性：无店铺体系，卖家指标换成「芝麻信用/实名/卖出件数/动态频率」，Adapter 在 normalize 阶段映射到统一指标。

### 4.5 机会评分与推送

#### 4.5.1 综合评分

```
score = norm_margin × (1 − risk) × demand_factor × (1 − competition_penalty)

norm_margin          = clip(margin / 0.35, 0, 1)     # 毛利率 35% 封顶归一
demand_factor        = clip(log10(1+月销)/3, 0, 1)   # 需求对数归一
competition_penalty  = clip(同款在售卖家数/20, 0, 0.5) # 竞争越大分越低
```

每个因子独立落库 → Dashboard 可下钻「这个机会为什么 87 分」。

#### 4.5.2 方案生成（LLM，输入结构化证据而非原始数据）

决策树先定策略（可解释、稳定），LLM 只负责把策略**展开为操作清单**：

```
if 需求稳定(月销>300) and 价格波动低(CV<0.2) and R_seller<0.3:
    strategy = 囤货（首批 = 预估周销 × 2）
elif R_seller<0.5 and 供应商支持代发:
    strategy = 一件代发（零库存试销，验证需求后再转囤货）
else:
    strategy = 观察名单（暂不介入，加入价格监控）
```

LLM 输出方案卡片：

```markdown
### 机会 #12 ｜ 316 不锈钢保温杯 500ml
- 采购：拼多多 XX店 ¥19.9 ｜ 销售：淘宝 定价 ¥39.9（市场中位 ¥42）
- 毛利：¥13.2/单（33%）｜ 预估月利 ¥3,960（300 单）
- 风险：低（0.18）｜ 竞争：12 家在售
- 策略：**囤货**
- 执行清单：
  1. 首批采购 150 件（2 周销量 × 安全系数），预算 ¥2,985
  2. 淘宝上架定价 ¥39.9，标题突出「316 不锈钢/500ml/大容量」
  3. 监控点：采购链接价格 +10% 或缺货 → 触发告警
  4. 首周转化 < 1% → 下调至 ¥36.9 复测
```

---

## 5. Agent 编排设计

### 5.1 为什么选状态机工作流而不是自由 ReAct

| 维度 | LangGraph 状态机（本方案） | 自由 ReAct 循环 |
|---|---|---|
| 流程确定性 | 节点与边显式声明，路径可枚举 | LLM 自主决定，路径不可预测 |
| 调试审计 | 每节点进出状态落库，单步重放 | 需翻长轨迹日志 |
| 成本 | 节点级预算，LLM 调用点固定 | 循环次数不可控 |
| 适用性 | **流程固定、步骤间有数据依赖的管线** | 开放域探索任务 |

选品流程是典型的「固定工序 + 少量条件分支 + 受限重试」，状态机是正确抽象。**Agent 性体现在**：节点内部由 LLM 做语义决策（匹配终审/风险灰区判断/方案生成）、条件边由数据驱动分支、置信度不足时自主发起补充采集——是「受约束的自主」，而非「放飞的自助」。

### 5.2 Graph 定义

```python
class AgentState(TypedDict):
    task: Task                    # 关键词/类目/平台范围
    products: list[Product]       # 采集结果
    pairs: list[MatchPair]        # 匹配结果
    opportunities: list[Opportunity]
    retry_count: int              # 补充采集已重试次数
    review_queue: list[MatchPair] # HITL 人工复核队列
    logs: list[StepLog]           # 每步：节点名/耗时/输入输出摘要/LLM调用与token

graph = StateGraph(AgentState)
graph.add_node("plan",    plan_node)      # LLM：拆解任务→采集关键词组
graph.add_node("collect", collect_node)   # Adapter 并发采集+归一化
graph.add_node("match",   match_node)     # 4.2 四级漏斗
graph.add_node("profit",  profit_node)    # 4.3 成本模型
graph.add_node("risk",    risk_node)      # 4.4 三类风险
graph.add_node("report",  report_node)    # 评分+方案+落盘
graph.add_edge("plan", "collect")
graph.add_conditional_edges("match", route_after_match,
    {"ok": "profit",
     "need_more_data": "collect",   # 高价值候选但匹配置信度不足 → 换词补采
     "dead_end": "report"})         # retry_count ≥ 2 → 放弃并记录
graph.add_edge("profit", "risk")
graph.add_conditional_edges("risk", route_after_risk,
    {"has_candidates": "report", "all_filtered": "report"})  # 全被否决也要出报告说明原因
graph.add_edge("report", END)
```

### 5.3 反思与重试（Agent 的自纠错）

`need_more_data` 分支的触发条件与动作：

- **触发**：某采购候选的最佳匹配对 `0.5 ≤ sim_final < 0.7`（差一点够着）且该候选毛利率预估 > 25%（值得再花一次采集成本）；
- **动作**：`plan` 节点用 LLM 生成改写关键词（同义词/规格词补全，如「保温杯」→「316保温杯 500ml 车载」），定向补采后仅对新入库商品重跑匹配；
- **预算**：`retry_count ≤ 2`，防止采集成本失控；
- **止损**：`dead_end` 路径在报告中明确记录「哪些候选因匹配证据不足被放弃」——**Agent 知道自己不知道什么**，与「硬给一个低置信结果」相比，这是更重要的输出。

### 5.4 HITL 人工协同

- 匹配置信度 0.7~0.9 的对进入 `review_queue`，Dashboard 展示双方商品卡片与 Agent 判定依据，人工「确认/否决」；
- 人工标注回流：确认/否决结果写入标注集，用于权重调参与 Prompt 迭代的回归验证。

### 5.5 可观测性

- 每个节点的 `StepLog`：`{node, ts, dur_ms, in_summary, out_summary, llm_calls:[{model, tokens, cost}], error}`；
- Dashboard 有「运行轨迹」视图：把 LangGraph 的状态流转可视化为时间线——**演示时展示 Agent 的推理与决策过程是重要加分点**。

---

## 6. 数据模型设计

```sql
-- 商品表
CREATE TABLE product (
  product_id TEXT PRIMARY KEY,          -- {platform}_{native_id}
  platform   TEXT NOT NULL,
  title      TEXT NOT NULL,
  price      REAL NOT NULL,
  images     TEXT,                      -- JSON array
  specs      TEXT,                      -- JSON：LLM 抽取后的结构化属性
  seller     TEXT,                      -- JSON：店铺/卖家指标
  category   TEXT,
  source     TEXT,                      -- mock | api | crawl
  crawl_time TIMESTAMP,
  img_emb   BLOB, txt_emb BLOB, phash TEXT   -- 冗余存储向量便于重建索引
);

-- 匹配对表
CREATE TABLE match_pair (
  pair_id    TEXT PRIMARY KEY,
  src_id     TEXT NOT NULL,             -- 采购平台商品（低价侧）
  dst_id     TEXT NOT NULL,             -- 销售平台商品（高价侧）
  sim_img    REAL, sim_txt REAL, sim_attr REAL,
  sim_final  REAL,
  verdict    TEXT,                      -- same | similar | different
  confidence REAL, judge_reason TEXT,
  status     TEXT                       -- auto | review | rejected | confirmed
);

-- 机会表
CREATE TABLE opportunity (
  opp_id     TEXT PRIMARY KEY,
  pair_id    TEXT NOT NULL,
  sell_price REAL, cost_breakdown TEXT, -- JSON 明细
  gross_profit REAL, margin REAL, est_monthly_sales INTEGER,
  risk_score REAL, risk_detail TEXT,    -- JSON：三类分项+证据
  score      REAL, strategy TEXT, plan_md TEXT,
  created_at TIMESTAMP
);
```

向量检索：FAISS 双索引（CLIP 512 维 / BGE 1024 维），商品增量入库时同步 add；pHash 用汉明距离暴力扫（量小无需专门索引）。

---

## 7. 技术选型与论证

| 层 | 选型 | 备选 | 选择理由 |
|---|---|---|---|
| 编排 | LangGraph | 自研循环 / AutoGen / Dify | 显式状态机+条件边+持久化 checkpoint；轻量可嵌入，无平台绑定 |
| LLM（终审/方案） | DeepSeek-V3 / Qwen-Max，或 Claude | GPT-4o | 中文电商语料强、性价比高；LLM 客户端做 provider 抽象，可一键切换 |
| LLM（批量抽取） | DeepSeek-Chat / Qwen-Turbo | — | 高频低难度任务用便宜档，成本差 10×+ |
| 图像向量 | Chinese-CLIP（OFA-Sys） | CLIP-ViT / pHash only | 中文电商图文对齐训练，对中文商品图召回显著优于原版 CLIP |
| 文本向量 | BGE-m3 | text2vec / M3E | C-MTEB 综合领先，中英混合标题稳健 |
| 向量库 | FAISS | Milvus / Chroma | 万级规模本地内存索引足够，零运维 |
| 存储 | SQLite | PostgreSQL | Demo 单机零部署；schema 兼容 PG，演进无痛 |
| 服务/Demo UI | FastAPI + Streamlit | Gradio / Next.js | Streamlit 数据表+下钻最快；FastAPI 为生产化预留 |
| 部署 | Docker + docker-compose | 裸机 | 一键起全套（app+db 预置数据） |

**成本估算（单次全流程，千级商品池）**：Embedding 本地推理 0 元；LLM 调用 ≈ 属性抽取 1000 次× ¥0.001 + 终审 200 次× ¥0.01 + 方案生成 20 次× ¥0.02 ≈ **¥3.5/次运行**，可预算、可复算。

---

## 8. 合规与安全设计

> 对应题目要求「严禁任何违法、虚假交易，仅做信息采集和分析」——合规不是附注，是系统约束。

### 8.1 采集合规

- **仅公开信息**：只采集无需登录即可访问的公开商品页/搜索页数据；
- **限频与礼貌抓取**：QPS ≤ 1、随机退避、夜间低峰；遵守 robots.txt；
- **不做对抗**：不注册小号、不绕过验证码、不伪造 UA 指纹对抗风控；
- **数据最小化**：只采分析所需字段，不存储卖家/买家个人身份信息；
- **保留策略**：原始数据 30 天滚动清理，仅保留聚合分析结论。

### 8.2 交易红线

系统输出止步于「方案与清单」，**不做**：自动下单、代付、刷单、流量造假、虚假评价。Demo 中所有交易均为模拟推演，不产生真实订单。

### 8.3 知识产权

- 品牌侵权检测本身就是本系统的风控功能（4.4.1）——高风险商品不仅不推，还在报告中显式标记；
- 方案文档与 Demo 中的商品图片使用模拟数据（程序生成/AI 生成图或自有素材），避免盗用真实商家图片。

### 8.4 数据与模型安全

- API Key 全部走环境变量，不入库不入仓；
- LLM 输出一律 JSON Schema 校验 + 失败重试（最多 2 次），解析失败按 conservative 默认值处理（宁可漏过机会，不可误报）。

---

## 9. Demo 实现方案

### 9.1 范围界定

| 做 | 不做（说明设计即可） |
|---|---|
| 模拟数据驱动的端到端全管线 | 真实平台采集（Adapter 预留接口位）|
| LangGraph 编排 + Agent 推理日志可视化 | 定时任务/增量监控（演进 P2）|
| 匹配质量量化评估（标注集 P/R/F1） | 匹配反馈在线学习（演进 P3）|
| Streamlit Dashboard（机会卡片/下钻/复核队列） | 多用户/权限（演进 P3）|
| 敏感度分析与报告导出（MD/HTML） | 消息推送渠道实接（留 Webhook 位）|

### 9.2 为什么模拟数据为主（决策依据，非单纯图省事）

1. **48h 约束下的最优配置**：三平台反爬均为业内最强，真实采集的调试时间不可预算，会挤压文档与核心算法时间；
2. **管线验证的完备性**：真实数据「有什么算什么」，风险样本（侵权词/异常价/劣质卖家）密度极低且不可控；模拟数据集可以**刻意构造边界用例**（同款改图、同款不同容量、仿品标题、异常低价），对算法的考察反而更全面；
3. **可复现**：评委一键运行得到与文档一致的结果；
4. **架构无谎言**：Adapter 层隔离使「换真实数据源」是配置变更而非重构，文档第 10 章给出真实接入设计。

### 9.3 模拟数据集设计（关键：仿真度决定 Demo 说服力）

```
规模：3 平台 × 8 品类 × 30~50 SKU ≈ 400+ 商品
构造规则：
- 每品类预埋 3~6 组「同款族」：同一家工厂货在三平台的分销
  · 标题改写：同义替换+关键词堆砌顺序差异（模拟真实商家 SEO 行为）
  · 图片变体：基图做加 logo/换背景/裁剪/压缩（逼真考验 CLIP 而非 pHash）
  · 价格策略：拼多多最低（-15%~-30%）/ 闲鱼波动大 / 淘宝中位偏高
- 注入风险样本：
  · 品牌风险 5+：标题含品牌变体词（"平替耐ke"）、图 OCR 带标
  · 价格异常 5+：同款组内 1 个 z ≤ -2.5 的钓鱼价
  · 劣质卖家 5+：新店（<3 月）/ 低分 / 高纠纷率
- 标注答案随数据生成落库（ground truth），支持自动 P/R/F1 评估
- 每品类混入 2~3 个「高相似但非同款」陷阱对（不同容量/竞品款）
  ——专门考察漏斗的属性硬约束层
```

生成器输出与 `Product` schema 完全一致，并支持 `--seed` 固定随机性（结果可复现）。

### 9.4 演示场景（Demo 脚本）

1. `python -m src.run --keywords "保温杯,数据线,收纳盒"`：CLI 全流程，实时打印各节点日志与耗时；
2. `streamlit run src/dashboard.py`：
   - 总览页：机会数/平均毛利率/风险分布/评分分布；
   - 机会页：Top-N 卡片（4.5.2 格式），点开下钻成本明细与风险证据；
   - 匹配页：同款族可视化 + 评分四因子分解 + P/R/F1；
   - 轨迹页：LangGraph 状态流转时间线（Agent 每步在做什么、花了多少 token）；
   - 复核页：HITL 队列，人工确认/否决即时生效；
3. 敏感度演示：拖动「推广费率」滑杆，机会榜实时重排——展示利润模型的脆弱性意识。

---

## 10. 工程化与演进路线

### 10.1 工程质量基线

- 配置外置：`config/fees.yaml`（费率/权重/阈值/模型档位）；
- 测试：Adapter 归一化、利润计算、风险规则、匹配漏斗各级均有单测（pytest）；标注集上跑匹配回归；
- 日志：结构化 JSON 日志 + 节点耗时打点；
- Docker：`docker-compose up` 一键起 Dashboard + 预置数据。

### 10.2 演进路线

| 阶段 | 内容 | 关键点 |
|---|---|---|
| **P0（本 Demo，48h）** | 模拟数据端到端管线 + Dashboard | 验证架构与算法设计 |
| **P1 真实数据接入（+1~2 周）** | 接入第三方电商数据 API（如聚合数据类服务商）或官方开放平台（淘宝开放平台/多多进宝）；价格快照入库存历史 | Adapter 替换即可；增加字段映射测试集 |
| **P2 持续监控（+2~4 周）** | 定时增量采集、价格波动告警（CV 阈值）、机会生命周期管理（新出现/已消失/利润缩水）、飞书/邮件推送 | 引入 APScheduler + Webhook |
| **P3 闭环学习（+1~2 月）** | HITL 标注回流微调匹配权重；销量预估模型（替代 0.3 固定份额假设）；多账号工作台 | 标注数据积累是前提 |

### 10.3 真实数据接入设计（P1 预留位）

```python
class ThirdPartyApiAdapter(PlatformAdapter):
    """生产实现：封装第三方电商数据 API
    - 字段映射表：api_field → Product schema（配置化）
    - 限频遵循服务商 QPS 配额
    - 失败重试 + 熔断，采集失败的商品在报告中标记数据缺口
    """
```

---

## 11. 开发计划与里程碑（48h）

| 阶段 | 时间 | 任务 | 出口标准（Done 的定义）|
|---|---|---|---|
| M0 定纲 | H0–2 | 架构与数据流定稿、文档骨架、schema 定稿 | 本文档 v1 |
| M1 文档 | H2–8 | 方案文档完整初稿（含全部模块设计+图） | **保底交付物就绪** |
| M2 骨架 | H8–12 | 工程脚手架、Product schema、模拟数据生成器 | `--seed` 可复现出 400+ 商品 |
| M3 管线 | H12–22 | 匹配漏斗（pHash→向量→属性→终审）+ 利润 + 风险 + 评分，CLI 跑通 | 标注集 F1 ≥ 0.85，利润/风险单测通过 |
| M4 编排 | H22–28 | LangGraph 接入、重试分支、StepLog、LLM provider 抽象 | 条件边两路均被触发过且日志完整 |
| M5 界面 | H28–34 | Streamlit 五页（总览/机会/匹配/轨迹/复核） | 五页可下钻到证据 |
| M6 联调 | H34–42 | 端到端打磨、敏感度分析、报告导出、异常注入测试 | 一键运行无人工干预出报告 |
| M7 收尾 | H42–48 | 文档终稿（嵌入 Demo 实测数据与截图）、录演示 GIF、README | 提交包自检通过 |

时间盒纪律：任一阶段超时 >50%，砍范围不砍质量——优先级：文档 > 匹配质量 > Dashboard 美观 > 敏感度分析。

---

## 12. 风险与应对

| 风险 | 概率 | 影响 | 应对 |
|---|---|---|---|
| 匹配误判（相似当同款）导致利润虚高 | 中 | 高 | 属性硬约束 + 置信度分档 + HITL；报告中展示 F1 而非只报喜 |
| 模拟数据被质疑「不像真的」 | 中 | 中 | 9.3 的构造规则显式对齐真实商家行为（标题 SEO/图片处理/价格带）；文档明示这是架构验证 |
| LLM 输出不稳定（JSON 解析失败/幻觉） | 中 | 中 | Schema 校验+重试+conservative 默认；终审仅作裁决不作事实来源 |
| 利润模型参数（推广费率等）被挑战 | 高 | 中 | 全参数配置化+敏感度分析，明示「假设」而非伪装「事实」 |
| 48h 内 Demo 未达 M6 | 低 | 高 | M1 文档先行保底；M3 后每步都有可演示物 |
| 评委关注合规 | 中 | 高 | 第 8 章独立成章；Demo 明显位置标注「模拟数据/无真实交易」 |

---

## 附录 A：术语表

| 术语 | 含义 |
|---|---|
| 同款族 | 同一工厂货在不同平台/店铺的分销集合 |
| 一件代发 | 无库存模式：出单后供应商直接发货给买家 |
| HITL | Human-in-the-loop，人工介入复核 |
| CV | 变异系数，标准差/均值，衡量价格波动 |
| pHash | 感知哈希，图像内容指纹，汉明距离衡量图相似度 |

## 附录 B：默认参数汇总（config.yaml）

```yaml
match:
  weights: { img: 0.4, txt: 0.3, attr: 0.3 }
  recall:  { phash_hamming_max: 10, top_k: 5, sim_final_min: 0.55 }
  routing: { auto_confirm: 0.90, review_min: 0.70 }
profit:
  competitiveness_factor: 0.95
  packaging_cost: 1.0
  ad_rate_default: 0.05
  new_seller_share: 0.3
risk:
  weights: { brand: 0.40, price: 0.35, seller: 0.25 }
  veto_threshold: 0.8
  price: { z_low: -2.0, p5_floor: true, cv_unstable: 0.3 }
agent:
  max_recollect: 2
llm:
  judge_model: "deepseek-v3"      # 终审/方案
  extract_model: "deepseek-chat"  # 批量抽取
```
