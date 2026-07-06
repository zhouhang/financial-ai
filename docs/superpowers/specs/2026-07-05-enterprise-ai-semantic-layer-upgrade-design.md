# 企业 AI 语义层升级：完整性契约 + 指标口径化 设计

日期：2026-07-05
状态：已与产品负责人逐节确认

## 背景与问题实证

2026-07-05 生产实测「昨天哪个店铺收入最高，成本多少」暴露两类数据不准，均已用数据库真值复算证实：

1. **漏（枚举不完整）**：07-04 有订单数据的数据集共 20 个，AI 两轮回答只覆盖 18 个，漏掉博宽游戏拼多多（¥63,362.70，应排第 3）、博宽数卡充值拼多多（¥27,607.41），且把它们错报为「昨日无记录」；总收入少算 ¥90,970（4.7%）。另有抖音 2 店采集止于 07-03，回答未提示。根因：context pack 渲染硬编码 `DEFAULT_MAX_DATASETS = 20`（按 datasetScore 取前 20），无「共 N 个」声明，模型把摘要当全集。
2. **错（口径缺失）**：中台交易明细 `ods_yxst_trd_order_di_o` 每笔订单有供货行（中台→店铺）与进货行（上游→中台）两类行。店铺真实 COGS = 供货行 `tax_sale_amount`（供货价）；而语义标注为 `tax_cost_amount -> meaning=cost; 已确认`（无行方向限定），pack「查询建议」还写着「统计成本优先使用成本字段」，模型照做后报成本 ¥49,521（成本率 3.3%），真值 ≈¥1,468,093（97.8%），错 30 倍。现有语义结构 `{display_name, semantic_type, business_role, meanings}` 是**标签级**，不含聚合公式/行过滤/归属日期，且存在错标（`order_type -> meaning=cost`、浏览器数据集 role 置信度全 0）。

现有 trust gate 仅有 revenue/refund 两类 anchor，成本、枚举、新鲜度不在校验范围，错误答案仅被附加「单一数据源」说明后放行。

## 目标与非目标

**目标**
- 枚举类问题不漏：参与集合由确定性 SQL 保证，不依赖模型自觉。
- 金额类问题口径不错：取数公式来自人工审核的配置，无配置则显式降级，禁止按字段名猜。
- 新鲜度缺口自动显现（作为枚举事实清单的副产品）。
- 首答耗时不高于现状（预期下降：减少模型试错查询轮次）。
- 机制全部通用：客户差异只体现在配置数据，零客户特定代码（与对账 rollup「代码只认 canonical、领域知识进配置」同一原则）。

**非目标**
- 指标口径的录入/审核 UI（本期由脚本灌入福游配置并标 `manual_confirmed`，UI 后续迭代）。
- 独立的 freshness anchor、供货/进货双边交叉核对（后续项）。
- 语义层覆盖非金额类问题（文本/明细查询行为不变）。

## 架构总览

```
发布/审核 (finance-mcp)                企业AI运行时 (enterprise_ai_assistant)
┌──────────────────────┐             ┌────────────────────────────────────┐
│ semantic_profile      │             │ ① 答前: scopeExtractor 识别类型+时间窗 │
│  + metrics 绑定 ──────┼──→ pack ───→│    → 预枚举SQL → 事实清单注入          │
│  (canonical 指标词表)  │             │ ② 答题: metric 绑定直出聚合 SQL        │
└──────────────────────┘             │ ③ 答后: 枚举 anchor + 指标 anchor      │
                                     └────────────────────────────────────┘
```

## Canonical 指标词表（引擎常量）

`revenue / cogs / refund / fee / settlement_amount / order_count`。引擎、trust gate、pack 渲染只与词表交互；词表扩展是代码变更（有意为之，保证跨客户语义一致）。

词表实现为**单一注册表** `src/answerTrust/metricRegistry.ts`（唯一事实来源），每个条目形如 `{ metricCode, label, kind }`，`kind: 'base' | 'derived'`（本期只实现 base，derived 留接缝不实现）。指标 anchor 为**通用实现**：按 binding 的 `{field, agg, rowFilter, dateField}` 自动生成校验 SQL，不为任何具体指标写专属分支。

### 新增口径的三个层级（扩展性契约）

- **Tier A — 已有指标绑定到新数据集/新客户（零代码）**：发布审核时填一条 binding，落 `meta.semantic_profile.metrics`。最常见路径，永久零代码。
- **Tier B — 新增一个基础 canonical 指标（一处代码 + 配置）**：`metricRegistry.ts` 增加一行 `{ metricCode: 'ad_spend', kind: 'base' }`，再填 binding。因指标 anchor / 取数 / pack 渲染均通用，无需新增 anchor 或 SQL 代码。
- **Tier C — 组合指标（如毛利=收入−成本、净利润；后续项，不在本期）**：需 formula-over-metrics 层。本期仅在注册表保留 `kind: 'derived'` 接缝，不实现；毛利类问题当前由引擎分别取 revenue 与 cogs 后组合。

## 数据集指标绑定（配置数据）

存于现有 `data_source_datasets.meta.semantic_profile`（jsonb）新增 `metrics` 数组——**无需数据库迁移**；写入复用现有 `_persist_dataset_semantic_profile` / `data_source_update_dataset_semantic_profile` 工具，走现有发布/人工审核流程落库：

```yaml
metrics:
  - metric_code: cogs              # 必须 ∈ canonical 词表
    field: tax_sale_amount
    agg: SUM                       # SUM | COUNT | COUNT_DISTINCT
    row_filter: "order_type = '供货'"  # 受限 DSL：col = '值' / col IN (...) / AND 组合
    date_field: biz_date
    status: manual_confirmed       # 沿用现有 semantic source 枚举
```

**硬校验**（发布时执行，校验失败拒绝落库）：
1. `metric_code` 在词表内；
2. `field`、`row_filter`、`date_field` 引用的列存在于 schema_summary；
3. `row_filter` 仅允许等值 / IN / AND（静态解析，网关可验证，杜绝注入）。

**语义契约**：数据集对某指标无绑定 = 「无可信口径」，由机制输出（pack 明示、trust gate 降级声明），不是模型判断。

**福游种子脚本**（一次性，标 `manual_confirmed`）：
- 中台交易明细：`cogs = SUM(tax_sale_amount) WHERE order_type='供货'`；
- 20 个订单数据集：`revenue`（淘宝=买家实付金额 / 拼多多=用户实付金额(元) / 京东=实付金额）+ `order_count`；
- 账单数据集：`fee` / `settlement_amount`；
- 顺带修正已知错标（`order_type meaning=cost` 等）。

新客户接入 = 在自己的数据集上填绑定，零代码。

## Pack 渲染改动（companyDataContextRenderer）

1. 每个数据集条目新增「可信口径」段：有绑定列公式；对 cogs 无绑定的数据集明示「无可信成本口径」。
2. 清单头部声明：「共 N 个已发布数据集，此处仅展示高频 20 个；穷举/排名类问题必须先用 SQL 枚举」。
3. 「查询建议」区替换为 metric-first 指引（引用绑定公式，删除「优先使用成本字段」类泛泛话术）。

## 运行时：答前事实预注入（新模块 context/factsPreamble.ts）

1. 触发：`scopeExtractor` 识别出「排名/穷举/金额聚合」类型且能抽出时间窗；识别不出则不注入（行为同现状）。
2. 执行：一条确定性 SQL 对 `browser_collection_records` + `dataset_collection_records` 按 dataset 聚合：`count、SUM(revenue 绑定字段，如已配置)、max(biz_date)`，限定问题时间窗。
3. 注入：渲染为事实清单——「2026-07-04 有数据的数据集共 20 个：…；另有 3 个数据集数据止于 07-03」。完整性与新鲜度一次给足。
4. 降级：枚举 SQL 超时（复用现有 anchor 超时预算）→ 跳过注入，不阻塞答题。

## Trust gate 扩展（answerTrust）

- **枚举 anchor（Phase 1）**：答案中的集合（店铺/数据集数量与成员）vs 预枚举结果。不一致 → 携带差异说明重答**一次**；重答仍不一致 → 放行 + 答案顶部醒目差异警告（防死循环）。前置注入已使触发成为小概率，平均延迟不变。
- **指标 anchor（Phase 2）**：问题命中 canonical 指标且相关数据集有绑定 → 按绑定公式确定性重算并比对（容差沿用现有 revenue anchor）；无绑定 → answerPolicy 注入「无可信口径」降级声明。
- 现有 revenueAnchors / refundAnchors 迁移为绑定驱动，消除硬编码字段推断。

## 错误处理

| 场景 | 行为 |
|---|---|
| 预枚举 SQL 超时/失败 | 跳过注入，走现状行为；trust gate 仍跑枚举 anchor（用兜底重查）|
| row_filter 解析失败 | 该 metric 视为无绑定（降级声明），发布时即拦截，运行时兜底 |
| 重答后枚举仍不一致 | 放行 + 醒目差异警告，不再循环 |
| 指标 anchor 重算超时 | 沿用现有 anchor 超时语义（unavailable，附单源说明）|

## 测试与验收

**单元**：row_filter DSL 解析与拒绝用例；绑定硬校验；pack 渲染（口径段/完整性声明）；预枚举 SQL 生成；anchorPlanner 对两类新 anchor 的规划。

**集成（回归钉死本次故障）**：本地库构造多数据集场景——① 20 个数据集只注入/回答 18 个 → 枚举 anchor 必须拦截；② 供货/进货双行结构 → cogs 必须按绑定公式取供货行 tax_sale_amount。

**E2E 验收**（生产原题重问「昨天哪个店铺收入最高，成本多少」，以数据库真值判定）：
1. 店铺枚举 20/20 不漏；
2. 总收入与真值一致（07-04 为 ¥1,943,441.11 口径）；
3. 博宽服务专营店成本 ≈¥1,468,093（成本率 97.8%），而非 ¥49,521；
4. 回答明示抖音数据止于 07-03；
5. 首答耗时不高于现状。

## 阶段划分（一个 plan，两个独立可发布阶段）

- **Phase 1 完整性（根治「漏」）**：factsPreamble 预注入 + 枚举 anchor + pack 完整性声明。不依赖新数据模型，先发布。
- **Phase 2 口径（根治「错」）**：semantic_profile.metrics 结构与绑定硬校验（jsonb 内扩展，无数据库迁移）+ 福游种子脚本 + 指标 anchor + pack 口径渲染 + 现有 anchor 迁移。

## 对新客户接入的影响

部署零改动（多租户、单 RO 角色、行级隔离不变）。接入 checklist 新增一项：在发布数据集时完成 canonical 指标绑定（无 UI 前由脚本/后台协助），未绑定指标自动呈现为「无可信口径」，不产生错误答案。
