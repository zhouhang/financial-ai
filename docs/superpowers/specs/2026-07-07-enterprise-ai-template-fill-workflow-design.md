# Enterprise AI Template Fill Workflow Design

Date: 2026-07-07
Status: Approved for implementation planning

## Problem

Enterprise AI currently treats uploaded Excel template filling as a basic
placeholder replacement capability. That is not a good model for real customer
templates. Business templates often encode intent through sheet names, merged
headers, blank detail regions, formulas, summary cells, style anchors, and
free-form instructions. Requiring `{{placeholder}}` cells would force users to
modify the template for the system instead of letting the system understand the
template.

The target capability is a business-oriented file workflow:

1. A user uploads a template and asks Enterprise AI to fill it from connected
   company data, then downloads the generated workbook.
2. A user asks Enterprise AI for a table and downloads that table as Excel. This
   path already exists and should remain simple.
3. A user uploads multiple files, one of which is a template, and asks
   Enterprise AI to reorganize or calculate data from the other files into the
   template.

## Goals

- Preserve the uploaded workbook layout, formulas, styles, merged cells, and
  sheet structure whenever filling a user template.
- Separate template understanding from Excel writing. The AI proposes intent and
  mappings; a deterministic backend engine performs workbook mutations.
- Support confirmation for risky or ambiguous fills before generating a file.
- Keep the current table export path for plain AI-result-to-Excel exports.
- Allow confirmed template mappings to become reusable company-level template
  profiles.
- Keep all file reads and writes inside the existing Enterprise AI workspace
  policy: inputs are read-only, outputs are generated artifacts.

## Non-Goals

- Do not require users to add placeholders to business templates.
- Do not execute macros or trust workbook scripts.
- Do not attempt perfect visual reconstruction when the user only asked for a
  simple table export.
- Do not make a broad rewrite of Enterprise AI runtime, chat history, or general
  artifact registration.

## Recommended Architecture

The final architecture combines three capabilities with clear priority:

1. Template understanding and deterministic fill engine as the primary path.
2. Reusable template profiles as the repeat-use enhancement.
3. Agent-written scripts as a controlled fallback for one-off cases the
   deterministic engine cannot yet express.

The existing `fillXlsxTemplateBasic` behavior should be retained only as a
legacy/basic helper for explicit placeholder templates. It should no longer be
presented to the agent as the main way to fill user-uploaded templates.

## Components

### Template Classifier

Classifies uploaded files as `template`, `source`, or `unknown`.

Signals include:

- filename hints such as "模板";
- sparse sheets with blank writable regions;
- repeated style blocks without data;
- formulas and summary areas;
- multiple source-like data sheets versus a formatted output workbook.

The classifier should not rely on filename alone. Filename remains a useful
hint, not the final decision.

### Template Profiler

Builds a structured profile for each template workbook. The profile should be
small enough for the agent to reason over and rich enough for deterministic
filling.

Profile fields:

- sheets: name, dimensions, visibility;
- regions: likely title, filters, summary blocks, detail tables, notes;
- headers: one-row and multi-row header candidates;
- merged cells;
- formulas and formula-dependent cells;
- writable areas;
- style anchors for row insertion and copying;
- preview rows for user-facing and AI-facing understanding.

The profiler may use ExcelJS plus lightweight workbook XML inspection where
ExcelJS does not expose enough workbook structure.

### Fill Plan Generator

The agent creates a `FillPlan` from the user request, company data context,
uploaded source files, and template profiles.

The plan must be structured data, not prose. It should include:

- data sources: company database query results, uploaded source file rows, or AI
  reply table rows;
- target workbook and sheet;
- target mode: append detail rows, fill summary cells, update named field cells,
  or mixed;
- field mappings from template fields to data fields or computed expressions;
- row insertion policy and style-copy source;
- date range, shop scope, amount basis, and missing inputs;
- confidence and risk level;
- whether user confirmation is required.

### Confirmation Presenter

For medium-risk and high-risk plans, Enterprise AI should show a business-facing
confirmation before generating the file.

The confirmation should describe:

- which uploaded workbook will be filled;
- which data sources will be used;
- which sheet or section will receive data;
- key field mappings;
- time range, shop filter, and calculation basis;
- known missing fields or assumptions.

It must not mention internal table names, scripts, command lines, or tool
implementation details.

Low-risk plans can execute directly. Examples include a template profile that
has a previously confirmed mapping and an unambiguous date/shop scope.

### Deterministic Fill Engine

Executes an approved `FillPlan` against the workbook.

Required behavior:

- never mutate the uploaded `inputs/` file;
- write only to `outputs/`;
- preserve workbook sheets, styles, formulas, dimensions, and merged cells as
  far as ExcelJS supports;
- insert rows in detail regions and copy style from the row template or nearest
  style anchor;
- fill summary cells or named fields by coordinate;
- add an audit or summary sheet with data source summary, date range, shop
  scope, missing inputs, and generation time;
- register the generated workbook as a downloadable artifact.

The engine should fail with a user-safe, business-facing error when a plan
references a non-existent sheet, unsafe path, impossible merge interaction, or
unsupported workbook feature.

### Template Profile Repository

Stores reusable template profiles and confirmed mappings per company.

Suggested identity:

- company id;
- workbook structural fingerprint;
- optional user-provided template name;
- profile version.

The first confirmed use can save a reusable mapping. Later uploads with the same
or similar structural fingerprint can reuse the mapping and only ask for missing
runtime variables such as period or shop.

### Existing Table Export

The current "AI table to Excel" path should stay simple:

- rows in the assistant result or internal query output go to `exportRowsToXlsx`;
- no template profile or confirmation is needed unless the user explicitly asks
  to place the table into a template.

This path remains part of the same artifact registration and download system.

## Data Flow

### Scenario 1: Upload Template, Fill From Company Data

1. User uploads workbook and asks to fill it.
2. Attachment service stores the file under `inputs/`.
3. Template classifier marks it as a template.
4. Template profiler writes the profile into the file manifest or a companion
   profile file.
5. Agent queries connected company data.
6. Agent emits a `FillPlan`.
7. System decides whether confirmation is required.
8. User confirms when needed.
9. Fill engine writes the generated workbook under `outputs/`.
10. Artifact service registers the output and returns a download link.

### Scenario 2: AI Reply Table Export

1. Agent produces structured rows.
2. Existing export helper writes `.xlsx`.
3. Artifact service registers the output.
4. Final answer links the file and summarizes the table.

### Scenario 3: Multiple Uploads With One Template

1. User uploads several files.
2. Classifier separates template candidates from source data candidates.
3. Profiler builds template profile.
4. Source file inspector extracts sheet headers, preview rows, and sample rows.
5. Agent transforms source rows according to the user request.
6. Agent emits a `FillPlan` mapping transformed rows to the template.
7. Confirmation and fill execution proceed like Scenario 1.

## Risk Model

Low risk:

- one template, one clear detail table, obvious headers;
- confirmed reusable mapping exists;
- user request names a clear shop and time range;
- source rows already contain matching fields.

Medium risk:

- multiple possible target regions;
- multi-row headers;
- derived metrics or renamed fields;
- missing but inferable date/shop scope.

High risk:

- multiple templates;
- conflicting source files;
- ambiguous amount basis;
- formulas that may be invalidated by row insertion;
- missing required source dimensions.

Medium and high risk plans require confirmation before file generation.

## Error Handling

- Invalid or corrupt workbook: reject upload with a clear message.
- Workbook metadata issues such as optional comments parts: tolerate when the
  workbook content can still be loaded safely.
- No template detected among multiple files: ask the user which file is the
  template.
- Multiple template candidates: ask the user to choose one.
- Low-confidence field mapping: show a confirmation plan instead of generating
  a file silently.
- Fill engine unsupported feature: explain the unsupported workbook structure
  and suggest exporting a flat workbook as fallback.
- Generated artifact registration failure: keep the output file in `outputs/`
  and return a retryable error.

## Testing Strategy

Unit tests:

- classify template versus source workbook;
- profile single-row headers, multi-row headers, merged cells, formulas, and
  blank detail regions;
- validate `FillPlan` schema and path policy;
- execute row insertion while copying style and preserving formulas;
- reject unsafe paths and invalid sheet references.

Integration tests:

- upload template and generate profile;
- fill a template from mocked company data;
- fill a template from uploaded source rows;
- require confirmation for ambiguous mappings;
- reuse a saved template profile for a second run;
- preserve existing table export behavior.

Manual verification:

- upload a blank business template and ask to fill a shop period;
- upload source data plus a template and ask to reorganize into the template;
- download generated workbook and inspect layout, formulas, summary sheet, and
  row data.

## Rollout Plan

1. Add profile data structures and tests.
2. Add template profiler for common workbook structures.
3. Add `FillPlan` schema and validator.
4. Add deterministic fill engine for detail table insertion and summary cell
   filling.
5. Replace agent instructions so template fill uses profile and fill plan rather
   than placeholder replacement.
6. Add confirmation events and frontend display for fill plans.
7. Add template profile persistence and reuse.
8. Keep legacy placeholder helper available but no longer advertise it as the
   primary template fill mechanism.

## Acceptance Criteria

- A normal uploaded blank template can be filled without adding placeholders.
- The generated workbook preserves layout and is downloaded as an artifact.
- Multiple-upload workflows can identify one template and one or more source
  files, then fill the template after confirmation when needed.
- Ambiguous mappings do not silently generate incorrect files.
- The existing AI table export to Excel continues to work unchanged.
- The final answer remains business-facing and does not expose internal tools,
  command names, or database table names.

---

## 增补需求（2026-07-08，产品负责人拍板）：多 sheet 工作底稿必须复刻人工流程完整填充

### 背景（本地实测 chat-caa977 / run 0df147af）

用户上传的「店铺经营账单_空白模板.xlsx」实为财务真实工作底稿：21 个 sheet，含
11月/12月店铺订单（5k-10k 行）、支付宝/微信账单明细（数千行）、成本表、以及「汇总」页。
财务人工月度流程 = 把当月订单/支付宝/微信明细贴进对应明细 sheet → 汇总页出一行。
当前实现只在「汇总」append 了 1 行（且 requires_confirmation=false 直接执行），
未复刻"贴明细"环节。

**产品决策**：传多 sheet 底稿的预期就是完整交付——明细 sheet 也要按人工流程灌当月数据，
财务 AI 才有最大价值。"只填汇总+口径说明"不作为默认行为。

### 需求

1. **明细 sheet 同步填充**：识别底稿中按月命名的明细 sheet 模式（如「12月店铺订单」「11月支付宝账单」），
   为目标账期新建同构 sheet（如「6月店铺订单」），表头/列格式克隆自最近一期同类 sheet，
   灌入当月明细数据。历史 sheet 一律不动。
2. **汇总-明细勾稽自检**：填充完成后引擎做确定性校验——汇总行的收入/费用等
   必须与明细 sheet 聚合一致，不一致时在「AI填充说明」中明示差异与原因（对账基因）。
3. **多 sheet 填充必须走确认交互**：此类计划 risk_level ≥ medium、requires_confirmation=true，
   确认卡片按 sheet 列出计划（每 sheet 预计写入行数、数据来源、口径）。
   单 sheet 歧义（底稿含明细 sheet 但用户未明说）也应提示"是否同步填充明细"。

### 技术要点

- **fill plan 不宜内嵌大行集**：明细动辄数千行，plan JSON 内嵌会撑爆确认展示与存储。
  建议 append_rows 增加 `rows_file` 选项（引用 results/ 下的 JSON/CSV 结果文件），
  引擎执行时流式读取；确认卡片只展示行数与样例。
- **新建 sheet 操作**：引擎需新增 `clone_sheet` 操作（源 sheet 名 + 新 sheet 名 + 是否清空数据区），
  克隆列宽/表头样式/冻结窗格，数据区清空后由 append_rows 灌入。
- **性能**：底稿含百万行历史 sheet（支付宝-交易付款 1,048,572 行=Excel 上限），
  ExcelJS 全量载入内存需实测；必要时用 streaming writer 或仅重写目标 sheet。
- **数据口径**：明细数据从采集库按数据集口径导出（语义模板的可信口径适用），
  与汇总行同源，勾稽自检天然成立。
