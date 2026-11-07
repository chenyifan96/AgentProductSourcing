# Tasks：多平台选品侦察 Agent 任务清单

| 项 | 内容 |
|---|---|
| 上游工件 | spec.md（验收基准）+ 技术方案 v1.1（实现蓝图） |
| 测试用例 | **全部测试用例的权威定义见 [test-plan.md](test-plan.md)（用例 ID：`TC-<FR>-<序号>`）**；本文档任务中出现的测试名均为其引用 |
| 测试策略 | 三层：① 确定性核心=测试先行（TDD）② 统计性组件=评估驱动 ③ 集成/UI=写后冒烟 |
| 里程碑映射 | 对应技术方案第 11 章 M2–M6（M0/M1 已完成：spec+plan） |
| 状态图例 | ☐ 未开始 ｜ ◐ 进行中 ｜ ☑ 完成（DoD 达成） |

## 0. 全局工程约定

- **目录结构**（脚手架任务 T1 建立）：

```
AgentProductSourcing/
├── config/
│   ├── config.yaml        # spec 附录 A 全参数（唯一配置源）
│   └── brand_db.txt       # 品牌词库种子
├── src/
│   ├── models.py          # Product / MatchPair / Opportunity
│   ├── adapters/          # base.py（抽象）+ mock.py
│   ├── datagen/           # 模拟数据生成器
│   ├── matching/          # recall / embed / attrs / judge / funnel
│   ├── engines/           # profit / risk / scoring / strategy
│   ├── llm/               # provider（抽象）/ prompts / schemas
│   ├── agent/             # graph / nodes / state
│   ├── report/            # 报告生成
│   └── run.py             # CLI 入口
├── tests/
│   ├── unit/              # ① 层：TDD，与实现同 PR 提交
│   ├── eval/              # ② 层：标注集评测脚本
│   └── integration/       # ③ 层：端到端冒烟
├── data/                  # 生成的模拟数据集（gitignore）
├── dashboard.py           # Streamlit 入口
└── docs/                  # spec / plan / 本清单
```

- **三向追溯机制**：每个测试函数 docstring 首行标注 `FR-xx`；`pytest --collect-only -q` 即可导出「测试 ↔ FR」映射，配合本文档的「任务 ↔ FR」列实现 spec→task→test 全链追溯；
- **TDD 纪律**（仅 ① 层）：测试文件先于实现提交；测试从失败开始（红）→ 最小实现（绿）→ 重构；
- **DoD 通用判据**：本任务清单中的测试/评测项全绿 + 对应 FR 行为可演示 + 无未标记的 TODO。

## Phase M2：工程骨架与模拟数据（预估 4h）

### T1 ☑ 工程脚手架与配置加载
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| NFR-2 | — | ① TDD | 0.5h |

- [x] 目录结构、`pyproject.toml`、pytest 配置（三层 test path）
- [x] `config.yaml` 落地 spec 附录 A 全部默认参数
- [x] 配置加载器（缺省合并、类型校验）
- [x] 先行测试：`test_config_defaults`（附录 A 逐值断言）、`test_config_override`（外部覆盖生效）
  → 实际 11 个用例全绿（tests/unit/test_config.py，覆盖 TC-N2-01）

### T2 ☑ 统一数据模型与存储层
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-A1（模型部分） | T1 | ① TDD | 1h |

- [x] `Product / MatchPair / Opportunity` dataclass（字段对齐技术方案第 6 章表结构）
- [x] SQLite 建表与读写 DAO；向量/指纹字段冗余存储
- [x] 先行测试：字段完整性、JSON 字段序列化往返、`assumption` 标记位存在于成本项结构（为 T8 预留）
  → 12 用例全绿（tests/unit/test_models.py，覆盖 TC-A1-04/05）

### T3 ☑ 模拟数据生成器
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-E1, E2；FR-R4 数据来源；FR-A2 验证来源 | T2 | ① TDD（构成约束） | 2h |

- [x] 8 品类 × 3 平台 ≥400 商品；每品类 ≥3 同款族（标题改写/图片变体/平台价格带差异）
- [x] 每商品 7 期历史价格序列（低波动簇 CV<0.1 / 高波动簇 CV>0.4）
- [x] 风险注入：品牌变体词 ≥5、异常低价（z≤−2.5）≥5、劣质卖家 ≥5；每品类陷阱对 ≥2
- [x] ground truth 同步落库；`--seed` 确定性；`--fault-injection` 按比例丢弃平台商品
- [x] 先行测试：
  - `test_seed_determinism`：同 seed 两次生成完全一致（FR-E1）
  - `test_dataset_composition`：FR-E2 全部数量下限断言
  - `test_price_history_clusters`：两簇 CV 落在设定区间（支撑 FR-R4）
  - `test_fault_injection`：注入后缺口平台可识别（支撑 FR-A2）

> 完成：`tests/unit/test_datagen.py` 14 用例全绿（TC-E1-01/02、TC-E2-01~03、TC-R4-01、TC-A2-01、TC-E2-04 图片）。实测 seed=42 → 433 商品 / 62 同款族 / 标签 brand_risk×8、price_anomaly×6、trap×32、bad_seller×8；CLI `python -m src.datagen --images` 落库+433 张合成图。

### T4 ☑ 平台适配器（Mock 实现）
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-A1, A4 | T2, T3 | ① TDD | 0.5h |

- [x] `PlatformAdapter` 抽象（search/normalize）；`MockAdapter` 读 T3 数据集
- [x] 数据质量约定实现：业务字段缺失→null；价格缺失→剔除并写 `failed_items`
- [x] 先行测试：
  - `test_normalize_mapping`：平台原始字段→统一 schema 逐字段断言
  - `test_missing_field_null`：规格缺失→`specs=null`，不编造（FR-A4）
  - `test_price_missing_dropped`：价格缺失→进失败清单且不入商品池（FR-A4）
  - `test_platform_gap_continue`：单平台为空→其余平台继续（FR-A2）

> 完成：`tests/unit/test_adapters.py` 10 用例全绿（TC-A1-01/02/03、TC-A4-01/02/03 + 故障隔离）。
> MockAdapter 初始化时把统一 Product 反归一化回各平台原始报文（淘宝 `sku_props` 分号格式 / 拼多多 `goods_property` 逗号格式 / 闲鱼 `seller_info` 无电商指标），search/normalize 走与真实适配器相同的路径，字段映射被真实覆盖。`collect_all` 单平台抛错只记 `platform_errors` 不中断。

## Phase M3：核心管线（预估 10h）

### T5 ☑ 检索基建：pHash + 向量索引
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-A3 | T2, T3 | ① TDD + ② 召回率检查 | 1h |

- [x] pHash 计算与汉明距离；向量双索引（图/文）+ 增量 add
- [x] 先行测试：同图距离≈0、改图（T3 变体）距离≤10；文本向量近邻返回同款族优先
- [x] 评测项：改图变体的粗召回率 ≥ 0.9（用 ground truth 验证）

> 完成：`tests/unit/test_retrieval.py` 16 用例全绿（TC-A3-01/02/03；E 层下沉为确定性单测）。
> 实测：pHash 变体召回 40/40（色彩/压缩域，距离≤10）；图像向量全变体（含构图类角标/裁剪）top-1 召回 ≥0.9；文本（标题+规格）族召回 278/279=0.996。
> 实现决策（3 项偏离/修订，均有数据支撑）：
> 1. FAISS → 自研精确余弦索引：py3.14 无 faiss-cpu wheel，且数百商品规模暴力检索即最优；接口对齐 FAISS（add/search），扩容可平替。
> 2. 分层召回边界修订：64-bit pHash 只承诺色彩/压缩域扰动（构图类扰动实测与其区分度重叠），构图扰动由图像向量层兜底 → test-plan 拆出 TC-A3-02（pHash 层）/TC-A3-03（向量层）。
> 3. 文本嵌入 = 标题+规格值拼接（`product_text`）：纯标题时族内 SEO 轮换噪声 > 族间规格差异（实测召回仅 0.857），拼接后 0.996——与真实系统将结构化属性拼入嵌入文本的做法一致。
> 附带修订：T3 合成图改为照片式（渐变背景+大块柔化主体，贴近实拍检索难度）；品类规格选项池加宽（避免同品类 spec 组合碰撞）。

### T6 ☑ DeepSeek 客户端（真实调用）与属性抽取
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-W5；FR-M1（属性信号）；NFR-3/5/7 | T1, T2 | ① TDD（边界行为注入假响应）+ 真实 API 冒烟 | 1.5h |

- [x] **真实 DeepSeek 客户端**：OpenAI 兼容协议，base_url / 模型名 / api_key_env 均可配（config.yaml llm 段）；temperature=0；token/成本记录；密钥仅从环境变量 `DEEP_SEEK_API_KEY` 读取（支持 .env 文件，NFR-7）
- [x] JSON Schema 校验 + 失败重试 ≤2 + 保守降级（解析失败→null 字段，不抛出）
- [x] SpecExtractor prompt（技术方案 4.2.4）+ 解析层
- [x] 测试：
  - 边界行为（坏 JSON→重试→降级等）**注入假响应触发**——离线、确定、不依赖网络；真实客户端是默认实现，非两阶段
  - 真实 API 小样本冒烟：连通性 / deepseek-v4 模型名有效 / 温度 0 输出
  - `test_extract_no_guess`：模糊标题→null 字段而非猜测值
  - `test_cost_recorded`：每次调用 token/成本入日志（支撑 FR-W7）

> 完成：`tests/unit/test_llm.py` 20 离线边界用例 + `test_llm_smoke.py` 3 真实 API 用例全绿。
> 真实冒烟实测：flash 抽取「膳魔师 500ml 316不锈钢黑色保温杯」→ brand=膳魔师/capacity=500ml 正确；v4-pro JSON 终审连通；token/成本入账。
> 踩坑修复：DeepSeek `json_object` 模式要求 prompt 含 "json" 字样否则 400——客户端已加 `_ensure_json_hint` 自动兜底（含边界测试）。
> 成本记账：pricing 表进 config（v4-pro ¥4/16、flash ¥1/2 每百万 token，近似牌价）；`cost_total`/`over_budget`/`cost_log` 支撑 T12.5 预算核算与 FR-W7 汇报。SpecExtractor 同标题缓存去重计费。

### T7 ☑ 匹配漏斗（技术核心）
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-M1~M6, M8 | T5, T6 | ② 评估驱动 + ① 路由/属性层 TDD | 3h |

- [x] **评测脚本先行**：标注集上输出整体 P/R/F1 + trap-FPR（先建评测再实现）
- [x] 粗召回（类目∪关键词∪pHash）→ 向量精排（加权融合）→ 属性硬约束 → LLM 终审 → 置信度路由
- [x] 先行测试（确定性部分）：
  - `test_attr_conflict_veto`：容量 500 vs 750 → different，无视高相似分（FR-M2）
  - `test_color_only_same`：仅颜色不同 → same + 多色标记（FR-M3）
  - `test_routing_boundaries`：0.90→auto；0.89→review；0.70→review；0.69→drop（FR-M4/5/6）
- [x] 评测验收：F1 ≥ 0.85（FR-M7）；trap-FPR ≤ 0.20（FR-M8，报告单独披露）
- [ ] 权重调参记录：grid search 结果留档（技术方案 4.2.5）——顺延至 T11 报告期，当前默认权重已达标

> 完成：`tests/unit/test_matching.py` 17 用例（TC-M1/2/3/4/5/6）+ 全量真实评测。
> **E 层验收（seed=42 全量 430 商品，真实 DeepSeek 终审）**：
> - **F1 = 0.951**（P=0.997 / R=0.909）≥ 0.85 ✅ FR-M7
> - **trap-FPR = 0/16 = 0.00** ≤ 0.20 ✅ FR-M8（16 对陷阱全部被属性否决层拦截）
> - 漏斗形态：7329 候选对 → 7009 被属性硬否决（零 LLM 成本）→ 320 送 LLM → 310 auto + 10 review
> - 成本 ¥1.43 / 预算 ¥10（14%）；墙钟 238s；25 次 v4-pro 调用（16 对/批 × 4 线程并行）；0 降级
> 评测驱动出的三项关键修订（两轮冒烟 F1 0.56→0.81→0.96 的迭代依据）：
> 1. **标注可学习性（数据层根因）**：初版数据同款族内轮换品类同义词（焖茶杯vs保温杯）→ LLM 按常识判"不同产品"（FN 主因）；不同组撞完整规格组合 → 内容上与同款不可分（FP 主因）。修订：族内品名固定只轮换 SEO 前后缀；**硬属性组合组间独占分配**（颜色为唯一软属性，跨组可重复），40% 家族设多色族（FR-M3 真实触发）。
> 2. **类目召回**：向量 top-K 会被同品类高相似填充品挤占（召回缺失）→ 粗召回补「同品类跨平台并集」，靠否决层免费分离——同时验证了漏斗分层的成本意义（7009 对零成本拦截）。
> 3. **终审并行**：v4-pro 为推理模型（单调用 30-60s）→ 批 16 对 × 4 线程并行，全量 4 分钟内完成。
> 附带：`rules.SOFT_KEYS` 收敛为仅颜色（工艺/场景定义产品变体，属硬属性）；保温杯加 shape、收纳盒加容量 维度扩充组合空间。报告落盘 `data/match_report.json`，匹配对入 `data/dataset.db`。

### T8 ☑ 利润计算引擎
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-P1~P5 | T2, T4 | ① TDD | 1.5h |

- [x] 竞争力定价（中位数×系数，样本留存）；7 项成本分解；月利估算
- [x] 先行测试：
  - `test_profit_formula`：手工构造用例逐项断言（采购 19.9/售价 39.9/佣金 0.6%…→毛利精确值）
  - `test_assumption_flag`：佣金率缺省→该成本项 `assumption=true`；显式传入→false（FR-P3）
  - `test_median_sample_retained`：中位数样本集随结果落库（FR-P2）
  - `test_monthly_sales_est`：月销=30 天销量×0.3，口径字段存在（FR-P5）
  - `test_sensitivity_band`：毛利率 5%/40% 边界触发敏感度输出；带外不触发（FR-P4）

> 完成注记（2026-11-06）：`src/profit/engine.py` ProfitEngine——售价=median(销售平台同款在售价)×0.95（显式价优先，无样本回退销售侧现价，样本集入 `profit_detail.median_samples`）；7 项成本逐项 `CostItem`（amount 保留 4 位小数，与手工核算精确一致）；费率解析「显式参数 > platform_fees 平台表 > 全局默认」，落回默认即 `assumption=True`（FR-P3）；月销=30d×0.3 口径字段 `sales_basis`（销量缺失→0 并注明）；margin∈[5%,40%] 触发推广±2pp/售价±10% 四情景利润区间 + 脆弱度（任一情景≤0→脆弱，费率扰动下夹 0 不为负）。配套：Opportunity 增 `profit_detail` 字段（models/storage 同步，init_schema 含老库 ALTER 迁移）；config 增 platform_fees 费率表（淘宝佣金按类目 0.6%~5% 取保守上界 5%）与 shipping 默认。`build_opportunity()` 产出机会实体供 T11/T18 管线编排。测试 12 项全过（TC-P1-01~TC-P5-01 全覆盖），全套 115 绿。

### T9 ☑ 风险评估引擎
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-R1~R7 | T3（价格序列/词库样本）, T2 | ① TDD | 1.5h |

- [x] 品牌词库（100+ 种子+变体）命中检查（标题/属性；OCR 位预留）；价格统计检测；卖家资质规则；综合分与等级；veto 机制
- [x] 先行测试：
  - `test_brand_hit_veto`：标题含「平替耐ke」→ R_brand=1.0 → 一票否决（FR-R1/R2）
  - `test_veto_boundaries`：0.80→否决；0.79→不否决（FR-R2）
  - `test_white_label_clean`：无品牌白牌→R_brand=0 不误杀（FR-R6）
  - `test_price_anomaly`：z=−2.0→触发；−1.9→不触发；证据含分布数据（FR-R3）
  - `test_cv_unstable`：高波动簇 CV>0.4→叠加风险；低波动簇→不叠加（FR-R4，用 T3 序列）
  - `test_seller_score`：新店/高纠纷→高分；指标明细随结果输出（FR-R5）
  - `test_risk_grade_bands`：0.29/0.30/0.6/0.61 四档边界（FR-R7）

> 完成注记（2026-11-07）：`src/risk/lexicon.py` 品牌词库 48 品牌 / 120 词条（拼音/谐音/拆字变体，大小写不敏感，长度优先匹配；生成器 8 个品牌风险词全覆盖，OCR 位预留）；`src/risk/engine.py` RiskEngine——R_brand 标题+属性双侧词库命中 1.0（白牌 0 不误杀）；R_price z≤−2 或 低于组内 P5 → 0.9 疑似假货，z≥2 → 0.3 无优势，价格历史 CV>0.3 叠加 +0.4（证据含 mean/std/z/p5/CV 全量分布数据）；R_seller 五指标加权规则（年限/评分/销量/纠纷/评价图，0.2/0.2/0.2/0.25/0.15）可解释明细随结果输出，纠纷>2% 抬底 0.7，卖家缺失保守 0.5；veto_check 任一维 ≥0.8 一票否决（0.79 边界不否决）；composite 0.4/0.35/0.25 加权 + grade 三档（0.29/0.30/0.59/0.60 边界全测）。assess() 返回即 Opportunity.risk_detail 完整结构。
>
> 验证驱动的两处语义修正（全量数据实测后确定）：
> 1. **价格分布含采购价自身**：组分布若用「其他成员」，正常族拼多多侧（天然低 15~30%）z 冲到 −22 被全量误判假货；含自身后合法跨平台价差稀释进标准差（实测正常族 z ≥ −1.56），0.3 倍钓鱼价仍触发（实测 z ≈ −2.8）。注意单离群点 |z| 上限 = √(n−1)，z 触发需组规模 n ≥ 5。
> 2. **型号兼容豁免**：品牌词出现在型号/适配值内部（iPhone13 手机壳、华为Mate60 壳）属兼容性描述而非侵权主张（OtterBox同款壳才是主张），标题命中点被适配型号串覆盖即豁免、型号类 spec 字段跳过——修正前手机壳品类被整类误杀（32 例），修正后无标签商品误杀 0/273，埋雷拦截 品牌词 8/8、钓鱼价 6/6、劣质卖家（组内可评估部分）2/2。
>
> 测试 23 项全过（TC-R1~R7 全覆盖 + 型号豁免 2 例），全套 138 绿。

### T10 ☑ 机会评分与策略生成
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-O1~O6 | T8, T9 | ① TDD（决策树）| 1h |

- [x] 四因子评分（因子独立落库）；囤货/代发/观察决策树；执行清单要素模板
- [x] 先行测试：
  - `test_strategy_stockpile`：月销 300/CV 0.2/R_seller 0.3 三条件全满足→囤货+首批量=周销×2（FR-O3）
  - `test_strategy_dropship`：不满足囤货但 R_seller<0.5→代发+转囤货触发条件（FR-O4）
  - `test_strategy_watch`：R_seller≥0.5→观察+不介入理由（FR-O5）
  - `test_score_factor_persisted`：四因子独立可取回（FR-O1，NFR-1）
  - `test_plan_checklist_elements`：清单六要素齐全（FR-O6）

> 完成注记（2026-11-07）：`src/scoring/engine.py` OpportunityScorer——score = norm_margin(毛利率/0.35 封顶) × risk_free(1−风险) × demand(log10(1+月销)/3) × (1−competition_penalty(在售卖家/20 夹 0.5))，四因子+竞争数独立落库 score_factors（NFR-1 下钻）；rank 降序 Top-N。决策树阈值按测试计划 TC-O3-01/02 校准为含边界（月销 ≥300/CV ≤0.2/R_seller ≤0.3 → 囤货，首批=周销×2、预算=首批×采购价；代发线严格 <0.5，TC-O5-01 0.5 即观察），三策略均产出六要素执行清单（采购入口/上架定价/首批量/首批预算/监控点/复测条件），观察名单带不介入理由，风险档案不完整保守入观察。配置新增 scoring 段；Opportunity 增 strategy_detail 字段（models/storage 同步迁移）。方案卡片 LLM 展开留待报告任务，本任务为结构化数据底座。全链路真实数据验证：310 同款对 → 否决后 248 机会 → 评分/策略/清单正常产出。测试 11 项全过（TC-O1-01/02/03、O3-01/02、O4-01、O5-01、O6-01 全覆盖），全套 149 绿。

### T11 ☑ 匹配质量评测报告
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-M7, M8 | T7 | ② EVAL | 0.5h |

- [x] 评测输出：整体 P/R/F1 + trap-FPR + 分信号消融（可选）→ 写入结果库供 Dashboard 匹配页消费
- [x] 验收：T7 的 F1/trap-FPR 目标在完整数据集上复算通过

> 完成注记（2026-11-07）：evaluate.py 增 `meets_targets`（F1 ≥ quality.f1_target 且 trap-FPR ≤ 新增配置 quality.trap_fpr_max=0.20）与 `signal_ablation`（与漏斗第 1 层完全同口径的 text/image/phash/category/union 五路独立召回率，供匹配页质量归因）；`grid.py` 融合权重 grid search（T7 顺延项）：0.2~0.6 步长 0.1、和=1 共 15 组合，离线复算属性否决+融合门槛（不含 LLM 层，报告注明口径）；Storage 增 eval_run 表（insert/get_latest，Dashboard 匹配页数据源）；`__main__` 增 `--eval-only`（从结果库零成本复算验收）与 `--grid`，全跑路径改快照语义（reset_products + clear_pairs）。
>
> **踩坑与修复**：验收复算首跑 F1=0.085（存档 0.951）——product 表残留早期 smoke 运行的 7 个孤儿商品（upsert 不删旧行），孤儿 gt_group 污染 GT 集合。修复：快照语义 reset（新回归测试锁定）+ seed 42 确定性重建 product 表（pairs 为已付费判定结果，保留未动）。
>
> 验收结果（完整数据集复算）：F1=0.951 / P=0.997 / R=0.909 / trap-FPR=0/16，达标 True（阈值 0.85 / 0.20）；消融：text 1.0、category 1.0、union 1.0（全量跑数据集无图片 → image/phash 0，如实披露）；grid：15 组合最优 F1=0.9011，当前权重 0.4/0.3/0.3 并列最优——融合层对权重不敏感（否决层+文本召回承担主要分离），稳健性佐证，留档报告。测试新增 8 项，全套 157 绿。

## Phase M4：Agent 编排与报告（预估 6h）

### T12 ☑ LangGraph 编排主干（2026-11-07）
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-W1, W4, W7；FR-O7 | T4~T11 | ③ 集成测试 | 2h |

- [x] 六节点 StateGraph + AgentState；StepLog（节点/耗时/IO 摘要/LLM 明细/成本汇总）；failed_items 汇总输出
- [x] `all_filtered` 边：全否决→仍出报告+否决原因清单（FR-O7）
- [x] 集成测试：
  - `test_happy_path`：正常任务六节点依序执行，日志完整（FR-W1/W4）
  - `test_all_filtered_report`：构造全高风险数据→报告含否决清单非空结果（FR-O7）
  - `test_cost_summary`：运行结束成本汇总存在（FR-W7）
  - `test_failed_items_reported`：注入失败样本→清单输出（NFR-4）

> 完成备注：`state.py`（Task/StepLog/AgentState）、`nodes.py`（make_nodes 闭包工厂 +
> `_logged` 装饰器：计时/IO 摘要/本窗口 LLM 调用增量/异常记录后上抛）、`graph.py`
> （build_graph 显式边装配 + run_pipeline 依赖注入入口）、`__main__.py` CLI
> （`python -m src.agent --keywords ... --seed 42`，报告落 data/agent_report.json）。
> 同款簇用「确认对连通分量」内容化计算（不碰 gt 标注——gt 仅供离线评测）。
> 两个踩坑：① models.py status 注释枚举与实际不符，实际路由值为
> auto_confirmed/review_queue（与 rules.route 一致）；② match 的 dropped 需区分
> 「sim_final 低于阈值」（漏斗正常筛选）与「预算耗尽/终审降级」（NFR-4 失败样本），
> 以 judge_reason 前缀区分。all_filtered 测试用 veto_threshold=0.0001 确定性构造
> （任一维 >0 即否决）。开发机全局 LANGSMITH_TRACING 导致图运行往外网上传失败
> 噪音，且运行数据外发违反合规红线 → agent 包内显式关闭。
> pyproject 增 langgraph>=0.2（实测装 1.2.20，py3.14 可用）。161 passed。

### T13 ☑ 自纠错：补充采集分支（2026-11-07）
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-W2, W3 | T12, T6 | ① TDD（触发条件）+ ③ 集成 | 1.5h |

- [x] 触发判定（毛利>25% ∧ sim∈[0.5,0.7) ∧ 预算<2）；LLM 关键词改写；定向补采重匹配；dead_end 放弃清单
- [x] 先行测试：触发四条件边界组合（0.5/0.7、25%、预算 2 次耗尽）（FR-W2）
- [x] 集成测试：`test_dead_end_recorded` 预算耗尽→放弃清单入报告（FR-W3）

> 完成备注：新增 `src/agent/recollect.py`（find_triggers 真值表 / route_after_match
> 三分支路由 / rewrite_keywords LLM 改写+降级兜底），match 节点算触发、collect 节点
> 重入改写补采（补采轮放开 limit 用全量池、旧池只增不减、failed_items 跨轮累积）、
> report 节点容缺（dead_end 短路无 opportunities/vetoed 也能出报告）+ abandoned_list。
> 语义决策：FR-W3「放弃该候选」按候选粒度——预算耗尽但其余候选已确认 → ok 继续
> （弃案进清单）；全程零确认对才走 dead_end 短路直报。测试构造：真值表 12 用例
> （边界 0.5 含/0.7 不含/毛利 25% 严格不触发）；集成用「全带宽+置信分档抬到 0.999」
> 确定性构造循环与 dead_end；T12 存量用例的触发带钉死到 [0.99999,1.0] 保直线主干。
> 自然数据实测（真 API，data/agent_demo_t13.json）：默认带下 seed42/limit20 自然触发
> 2 轮补采，3 候选进弃案清单（sim 0.63~0.67 ∧ 毛利 26%~52%），其余 22 机会照常；
> 成本 ¥0.33/8 次调用（改写走低档 flash 仅 ¥0.001，分档生效）；冒烟复跑终审一致率
> 121/121=100%。172 passed（离线）+ 冒烟 5 passed。

### T14 ☑ 报告生成器（2026-11-07）
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-E6, E7；FR-A2（缺口呈现） | T12 | ③ 集成 + INSP | 1.5h |

- [x] MD/HTML 导出；首行「⚠️ 模拟数据 · 无真实交易」（FR-E7）
- [x] 报告章节：Top-N 机会（方案卡片）/ 被否决清单及原因 / 证据不足放弃清单 / 数据缺口 / 失败清单 / 运行摘要（含成本）
- [x] 验收：FR-A2 故障注入场景下报告呈现平台缺口

> 完成备注：新增 `src/agent/report.py`（render_markdown / render_html）。
> 七章节：运行摘要（含成本/补采轮次/达标判定）/ Top 机会卡片（策略中文徽章
> 🟢囤货🟡代发🔵观察 + 评分因子）/ 否决清单 / 证据不足放弃清单 / 数据缺口 /
> 失败清单 / 运行轨迹。FR-A2 缺口呈现：failed_items 里 item 以 `platform:`
> 开头的进「数据缺口」章节，其余（match 终审降级等）留「失败清单」，不混淆。
> FR-E7 合规横幅：MD 首行 + HTML 顶部黄底 banner 双呈现（红线项）。
> TC-E6-01 内容一致：HTML 复用 Markdown 正文转义包裹（`html.escape` + `<pre>`），
> 保证双格式数值/清单一致且防注入。空清单出 `_无_`/`_无机会…_` 占位不留白
> （适配 dead_end 与 all_filtered 场景）。CLI `--out` 拓展为三导出（.md/.html/.json）。
> 11 单测（横幅/双导出/缺口/清单/摘要/策略徽章）+ 全量 183 passed。
> 演示产物：data/agent_demo.{md,html}（基于 T13 真跑报告渲染）。

### T12.5 ☑ LLM 批量冒烟与成本核算（2026-11-07）
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| NFR-3, NFR-5, NFR-7 | T6 | ③ 冒烟 | 1h |

- [x] 真实 API（T6 已接入）跑 20 商品小数据集：输出质量抽查 + 成本核算 ≤ 预算（NFR-3）
- [x] 温度 0 复跑一致性抽查（NFR-5）

> 完成备注：`tests/integration/test_smoke_pipeline.py`（llm marker，module 级 fixture
> 两遍完整流水线只付一次 API 成本）+ CLI 人工跑两遍留档（data/smoke_run{1,2}.json，
> smoke.db）。实测：单次 ¥0.127（2 次调用，全部终审高档模型，分档正确），预算 ¥10
> 的 1.3%；20 商品 → 121 对 → 22 机会，F1 0.979 / 0.957 两次均达标；
> 温度 0 逐对一致率 120/121 = 99.2%（唯一翻转 pdd_0001::taobao_0001 为置信边界对），
> 结论级完全可复现（Top-20 机会集合两次一致）→ 按 NFR-5 预设口径记录：
> 「温度 0 允许边界抖动，结论分布可复现」，翻转对随 pairs 落库供审计。
> NFR-7 验证：密钥串不出现在报告/成本日志 JSON（专门用例）。
> 基建调整：pyproject addopts 改 `-m 'not llm'`——默认离线 158 通过（12s，零 API
> 成本），真实冒烟显式 `pytest -m llm`（8 个用例，含 T6 的 3 个）。

## Phase M5：Dashboard（预估 6h）

### T15 ☑ Streamlit 五页主体（2026-11-07）
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-E4, E7；NFR-1 | T11, T12, T14 | ③ 写后验收（DEMO） | 3h |

- [x] 全局横幅（FR-E7）；总览页（机会数/毛利率分布/风险分布/评分分布）
- [x] 机会页：Top-N 卡片，下钻成本明细（假设值打标）与风险证据（NFR-1，FR-O2）
- [x] 匹配页：F1 + trap-FPR + 评分四因子分解；轨迹页：节点时间线+token/成本；复核页见 T16
- [x] 验收：五页数据均从结果库直读，无演示硬编码

> 完成备注：**双界面架构**（spec v1.1 修订，应用户要求产品/质量分离）——
> `app.py` 产品界面（8501：总览/机会榜/复核队列）+ `quality_app.py` 质量界面
> （8502：匹配质量/运行轨迹）+ `common.py` 公共件；`python -m src.dashboard [quality]`
> 双入口。五视图不变，TC-E4-01 同步改双界面口径。
> 数据层 `data.py` 纯函数不依赖 streamlit（8 个离线单测：直方分桶/排序下钻字段/
> 最新评测/轨迹报告 mtime 取新），页面经 streamlit AppTest 无头逐视图验证。
> 两个实测踩坑：① `@st.cache_resource` 缓存 sqlite 连接 → Streamlit 每次交互换
> 线程执行脚本 → ProgrammingError（AppTest 单线程测不出来，真浏览器才暴露），
> 改为每次重跑新开连接；② 卡片最初只显示 pair_id 内部编号，补 product_titles
> 查商品标题。演示数据：120 商品真 API 跑入主库（73 机会/3 品类/F1 0.984/
> ¥0.83/46 调用），agent_report.{md,html,json} 三导出供轨迹页与 T14 报告。

### T16 ☑ HITL 复核回路（2026-11-07）
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-W6, M5 | T15 | ③ 集成 | 1.5h |

- [x] 复核队列展示（双方商品卡片+判定依据）；确认/否决即时写回，机会榜联动刷新
- [x] 标注结果留存至标注集（供回归评估）
- [x] 集成：`test_review_roundtrip` 否决后对应机会消失、确认后入池

> 完成备注：Storage 增 `review_annotation` 表 + `apply_review(pair_id, confirm)`
> 单事务（① match_pair 状态 → confirmed/rejected ② 标注落表（verdict=human
> same/different + 时间戳）③ 否决删 opportunity 实现榜单联动）；仅 review_queue
> 状态可裁决（已终态对抛 ValueError 防越权改写），未知 pair_id 抛 KeyError。
> 复核页重做成双商品卡片（🛒买/💰卖 + 平台价格 + Agent 把握% + 判定依据），
> 「✅是同款 / ❌不是」按钮即时写回并 st.rerun。产品语言、无工程词（沿用 T15
> 界面原则）。测试：7 个存储单测 + 2 个集成（storage 回路 + AppTest 无头点按钮
> 直通数据库验证 UI→DB 全链路）。踩坑：AppTest 相对路径按调用文件目录解析，
> 需绝对路径。全量 201 passed。

### T17 ☐ 敏感度交互
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-E5 | T15, T8 | ③ 验收 | 1h |

- [ ] 推广费率/售价滑杆→实时重算重排机会榜（调用 T8 引擎，非预计算假数据）
- [ ] 验收：滑杆变化后榜单顺序与毛利数字随公式联动

### T17.5 ☐ 端到端验收与打磨
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-E3 | 全部 | ③ 集成 | 0.5h |

- [ ] `python -m src.run --keywords ... --seed 42` 一键出报告，无人工干预

## Phase M6：联调、性能与收尾（预估 8h）

### T18 ☐ 端到端联调与性能验收
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| FR-E3；NFR-4, NFR-6 | 全部 | ③ 集成 | 4h |

- [ ] 千级商品池端到端实测 ≤10min，StepLog 定位耗时热点（NFR-6）
- [ ] 异常注入（LLM 坏输出/商品字段损坏）+ 故障注入（平台缺口）全链路回归（NFR-4）
- [ ] bug 修复与体验打磨；运行摘要含 LLM 成本与失败统计

### T19 ☐ 交付收尾
| 覆盖 FR | 依赖 | 测试策略 | 预估 |
|---|---|---|---|
| C3 | T18 | INSP | 4h |

- [ ] README（一键运行说明）；技术方案终稿嵌入 Demo 实测数据/截图（F1、成本、耗时）
- [ ] 演示 GIF 录制（CLI 全流程 + Dashboard 五页 + 敏感度交互 + HITL）
- [ ] 提交包自检：合规标注齐全（FR-E7）、无密钥入库（NFR-7）、seed 可复现（FR-E1）

## 任务依赖图

```
T1 → T2 → T3 ─┬→ T4 ─┐
              ├→ T5 ─┼→ T7 → T11 ─┐
              └→ T6 ─┘            │
T8 ──┐                            ├→ T12 → T13 → T14
T9 ──┼→ T10 ──────────────────────┘        │
                                           ├→ T15 → T16 → T17 → T17.5 → T18 → T19
T12.5（可与 T12/T13 并行）─────────────────┘
```

## 追溯总览

| Phase | 任务 | 覆盖 FR | 未覆盖项说明 |
|---|---|---|---|
| M2 | T1–T4 | A1–A4, E1, E2, NFR-2 | — |
| M3 | T5–T11 | A3, M1–M8, P1–P5, R1–R7, O1–O6, W5 | — |
| M4 | T12–T14, T12.5 | W1–W4, W7, O7, E6, E7, NFR-3/5/7 | — |
| M5 | T15–T17.5 | E3, E4, E5, W6, NFR-1 | — |
| M6 | T18–T19 | E3, NFR-4/6, C3 | — |

**spec 59 条需求全部落到任务；无孤儿任务（每个任务都有 FR 锚点）。**

## 时间盒纪律（继承技术方案第 11 章）

任一 Phase 超时 >50% → 砍范围不砍质量，优先级：**文档 > 匹配质量(F1) > 一键运行 > Dashboard 完整度 > 敏感度交互 > HITL**。最先可砍：T17（敏感度交互，FR-E5 是 Could 级）、T17.5 并入 T18。
