# 浏览器采集模板自然语言生成 Agent 设计

## 1. 背景

当前浏览器采集任务已经完成模板化改造：普通用户新增任务时，从已发布的系统模板中选择模板，填写店铺和凭据等任务配置，由系统生成不可变 Playbook 快照并完成验证。

现有模板仍然通过人工分析和维护 Playbook JSON 产生，存在以下问题：

- 新平台和新业务对象的接入仍然要求开发人员理解页面与 Playbook schema；
- 浏览器页面发生变化后，需要人工定位失效步骤并修改 Playbook；
- 模板知识无法通过自然语言和真实浏览器操作持续积累；
- 当前 browser-agent 主要是确定性 Playbook 执行器，没有发挥本地 Agent 的观察、理解、学习和操作能力；
- 随着 browser-agent 向完整本地客户端演进，未来还需要覆盖桌面客户端、本地文件、企业内网系统等本地能力。

本设计新增管理员专用的浏览器模板制作能力：管理员用自然语言描述目标，运行在本地 browser-agent 中的 Claude Agent SDK + DeepSeek Agent 自主操作浏览器；管理员可以随时接管并演示；系统从成功轨迹生成 Playbook，完成重放和多账号抽样验证后发布为全局系统模板。

模板页面变化后，管理员可以基于失败证据重新生成新版本，并在发布后自动升级全部关联任务。

## 2. 产品目标

第一版必须实现：

- 平台管理员通过纯自然语言创建全局系统模板；
- Agent运行在本地 browser-agent 中，不使用 LangGraph 驱动；
- Agent 使用 Claude Agent SDK，通过中央模型代理调用 DeepSeek；
- Agent 可以读取完整 DOM、页面文本和截图；
- Agent 只能调用 browser-agent 已支持的浏览器动作原语，不能执行任意脚本；
- 管理员可以观察实时浏览器画面，并随时与 Agent 互相切换控制权；
- 管理员人工操作可以被记录并转换为候选 Playbook Step；
- 登录步骤保留并参数化，验证码和风险验证步骤排除并继续使用现有人工接管机制；
- Agent完成目标后，管理员确认采集样例和结果字段契约；
- 系统从成功主路径编译 Playbook 草稿，而不是复制全部探索轨迹；
- 草稿必须在制作账号重放成功，并在 2 至 3 个现有任务 Profile 上抽样验证成功；
- 验证成功后发布不可变系统模板版本；
- 页面变化时，系统聚合失败并提示管理员重新生成模板；
- 新版本发布后，全部旧版本任务从下一次调度开始自动升级；
- 管理员可以把全部任务一键回滚到旧版本；
- 日常 Playbook execution mode 不启动模型，不改变现有确定性采集路径。

## 3. 非目标

- 普通公司用户不能创建或发布全局模板；
- 第一版不建设租户贡献、平台审核队列或公司私有模板；
- 不允许 Agent 生成任意 JavaScript、Playwright、Shell 或 Python 步骤；
- 不允许把无法自动化的业务步骤永久设为每次人工操作；
- 不允许管理员直接编辑 Playbook JSON；
- 不允许普通重新生成改变既有结果字段的业务含义或破坏下游兼容性；
- 不自动触发模板重新生成，系统只检测、聚合和提醒；
- 新版本发布后不自动回滚，回滚必须由管理员确认；
- 不把 Claude Agent 放入 enterprise_ai_assistant；
- 不让 data-agent 参与 LLM 思考或使用 LangGraph 编排制作流程；
- 不在日常采集 Worker 中长期运行模型会话。

## 4. 已确认的产品决策

- 产品入口是独立的模板制作工作台，不放进 Enterprise AI 普通聊天窗口；
- 工作台采用“左侧自然语言对话、右侧实时浏览器、底部轨迹与结果”的布局；
- 模板描述完全通过自然语言输入，不提供平台、网址和业务对象的必填结构化表单；
- Agent 缺少信息时在对话中继续追问；
- 新账号密码通过安全凭据输入层提交，不作为对话内容发送给模型；
- 模板发布为全局系统模板；
- 只有平台管理员可以创建、重新生成、发布和回滚；
- 生成后先形成草稿，通过验证后才能发布；
- 管理员只能查看步骤视图和只读 JSON，修改必须通过自然语言让 Agent 完成；
- browser-agent 可以使用完整 DOM 和截图作为模型上下文；
- 首次生成和重新生成均支持专用测试账号或现有任务 Profile；
- 重新生成默认推荐使用真实失败任务 Profile；
- 管理员和 Agent 都可以主动发起控制权切换；
- 人工登录和业务操作可以进入候选轨迹；
- 验证码、滑块、短信码、扫码确认和风险验证操作不进入 Playbook；
- Agent 无法用现有动作原语表达目标时，必须报告能力缺口并阻塞发布；
- 新版本发布后自动升级全部关联任务；
- 升级后的异常由系统聚合，管理员手动执行全量回滚。

## 5. 总体架构

```text
finance-web
模板制作工作台
        │
        │ HTTP / WebSocket
        ▼
data-agent
中央鉴权、会话路由、帧与输入中转
        │
        │ 复用现有 browser-agent WebSocket
        ▼
browser-agent 本地客户端
├── BrowserTemplateAuthoringCoordinator
├── ClaudeAuthoringRuntime
├── BrowserObservationService
├── BrowserActionToolServer
├── HumanOperationRecorder
├── PlaybookCompiler
└── ChromeProfileManager
        │
        ├── 中央模型代理 ── DeepSeek Anthropic-compatible API
        │
        └── finance-mcp：会话、模板、验证、升级与回滚持久化
```

### 5.1 finance-web

负责：

- 自然语言对话；
- 浏览器实时画面；
- Agent 与管理员控制权显示和切换；
- 执行轨迹、采集结果、Playbook 和验证状态展示；
- 安全凭据输入；
- 发布、重新生成和回滚确认。

finance-web 不直接连接 Chrome，不执行浏览器动作，不保存 DeepSeek 密钥。

### 5.2 data-agent

负责：

- 平台管理员鉴权；
- 创建和恢复制作会话；
- 将制作会话绑定到一个在线 browser-agent；
- 中转工作台与 browser-agent 的对话、状态、浏览器帧和输入事件；
- 签发中央模型代理使用的短期、单用途令牌；
- 把需要持久化的会话状态提交给 finance-mcp；
- 维护 browser-agent 在线、断线和重连状态。

data-agent 不调用 LLM，不执行 LangGraph，不决定下一步浏览器动作。

### 5.3 browser-agent

browser-agent 是本地智能客户端，提供两种隔离模式。

#### Execution mode

- 获取已发布的 Playbook 快照；
- 使用现有 runner 确定性执行；
- 不加载 Claude Agent SDK；
- 不调用 DeepSeek；
- 保持现有调度、验证码接管和数据发布行为。

#### Authoring mode

- 启动 Claude Agent SDK + DeepSeek；
- 根据自然语言目标观察页面并自主探索；
- 调用 browser-agent 动作原语；
- 记录 Agent 和管理员操作轨迹；
- 识别采集结果；
- 从成功轨迹生成 Playbook 草稿；
- 执行本账号重放和多 Profile 抽样验证。

同一 browser-agent 可以支持两种模式，但一个 Chrome Profile 同一时间只能由一个 execution 或 authoring 会话占用。

### 5.4 finance-mcp

finance-mcp 是持久化真相和确定性事务边界，负责：

- 制作会话和事件摘要；
- 模板草稿、版本和结果契约；
- Playbook schema 校验；
- 模板健康状态；
- 发布不可变模板版本；
- 全量任务升级批次；
- 管理员回滚批次；
- 升级、回滚和验证审计。

### 5.5 中央模型代理

browser-agent 不保存公司级 DeepSeek 主密钥。

data-agent 为每个 authoring session 签发短期令牌，令牌绑定：

- `authoring_session_id`；
- `browser_agent_id`；
- 允许的模型；
- 最大 Token 和并发；
- 到期时间。

Claude Agent SDK 的 `ANTHROPIC_BASE_URL` 指向中央模型代理。代理验证短期令牌后转发到 DeepSeek Anthropic-compatible API，并记录用量、耗时和错误状态，不记录完整页面 Prompt。

## 6. 制作会话流程

### 6.1 自然语言澄清

管理员输入自然语言目标，例如：

> 登录拼多多商家后台，进入订单列表，按业务日期查询当天全部订单，采集订单明细。

Agent 可以追问：

- 起始入口或特殊域名；
- 使用专用账号还是现有任务 Profile；
- 业务日期口径；
- 期望下载文件、页面表格还是接口数据；
- 期望字段和数据范围；
- 是否参考现有任务或旧模板。

页面不提供必填结构化业务表单。Agent 将对话内容提取为 `extracted_business_spec`，供管理员在发布前确认。

### 6.2 启动本地会话

data-agent：

1. 校验平台管理员权限；
2. 选择在线 browser-agent；
3. 锁定 Chrome Profile；
4. 创建 finance-mcp authoring session；
5. 签发短期模型令牌；
6. 发送 `authoring_start`；
7. 建立工作台浏览器帧和 Agent 事件流。

首次制作可以使用专用账号。重新生成默认推荐一个真实失败任务 Profile，管理员可以改用专用账号。

### 6.3 Agent 探索循环

```text
observe_page
→ Claude 理解页面
→ 调用一个 Browser Action
→ browser-agent 执行动作并记录轨迹
→ 返回结果、DOM、截图、URL 和页面变化
→ Claude 选择下一步
```

探索轨迹不是 Playbook。失败尝试、绕路和不确定动作仍会记录，但标记为 `discard` 或 `review`，不会直接进入正式模板。

### 6.4 人工接管

Agent 可以因验证码、登录异常或无法判断主动请求接管。管理员也可以随时点击“接管浏览器”。

切换规则：

- 同一时间只有一个控制方；
- 接管前等待当前动作安全完成或取消；
- Claude Agent Loop 暂停；
- 工作台启用鼠标和键盘输入；
- browser-agent 记录人工操作及前后页面状态；
- 管理员点击“交还 Agent”后停止人工输入；
- Agent 重新观察当前页面并分析人工轨迹。

登录和业务操作可以成为候选步骤。验证码、滑块、短信码、扫码确认和风险验证操作必须排除。

### 6.5 结果确认

Agent 认为目标完成后，先展示：

- 样例数据；
- 字段和推断类型；
- 数据量；
- 业务日期范围；
- 采集出口；
- 关键页面和完成证据。

管理员可以继续通过自然语言要求修正。只有管理员确认结果后，才进入 Playbook 编译。

### 6.6 编译与验证

```text
结果确认
→ 编译 Playbook 草稿
→ 制作账号全新上下文重放
→ 2 至 3 个现有任务 Profile 抽样验证
→ 管理员确认并发布
```

任一验证失败都会返回同一 authoring session，Agent 携带失败步骤和页面证据继续修正。

## 7. Agent 工具与权限

### 7.1 制作期工具

只在 authoring mode 中存在：

- `observe_page`
- `ask_admin`
- `request_human_takeover`
- `inspect_download`
- `preview_collection_result`
- `finish_exploration`
- `report_capability_gap`

这些工具不会进入 Playbook。

### 7.2 Browser Action 工具

动作原语与当前 `PlaybookStep.action` 对齐：

- `navigate`
- `login`
- `login_if_needed`
- `click`
- `click_if_present`
- `fill`
- `ensure_page_ready`
- `set_date`
- `set_range_calendar_day`
- `wait_for`
- `wait_ms`
- `extract_text`
- `extract_summary`
- `stop_if_summary_zero`
- `select_checkboxes`
- `download`
- `download_history_file`
- `download_qianniu_export_report`
- `download_bill_summary_detail_files`
- `parse_table`
- `paginate_capture_json`
- `assert`

每个动作作为独立 Claude Agent SDK 自定义工具暴露，输入 schema 由 Pydantic 模型产生并由 browser-agent 二次校验。

Agent不能使用：

- 任意 JavaScript；
- 任意 Playwright 代码；
- Shell/Bash；
- Python 执行；
- 坐标点击工具；
- 未在 runner 中实现的自定义动作。

若现有动作无法表达目标，Agent必须调用 `report_capability_gap`，会话进入 `blocked_capability`，不能发布模板。

## 8. 页面观察与浏览器主视图

### 8.1 给管理员的画面流

复用现有 handoff 帧传输能力：

```text
browser-agent 捕获 Chrome 窗口
→ JPEG/WebP 帧
→ data-agent 内存中转
→ finance-web BrowserViewport
```

空闲时使用较低帧率，Agent 或管理员交互时提高帧率。

模板制作需要新增独立的 `browser_authoring_session` 生命周期，不直接把长期制作会话伪装成验证码 handoff session，但可以复用帧协议、输入归一化和 BrowserViewport 组件。

### 8.2 给 Claude 的观察流

Claude 不从低帧率工作台视频中识别页面，而是调用 `observe_page` 获取：

- 当前 URL 和标题；
- 完整 DOM 或结构化 DOM；
- 可交互元素；
- accessible role 和 name；
- 页面文本；
- 页面截图；
- 最近下载和网络捕获摘要；
- 页面状态指纹。

完整 DOM 和截图可以发送给 DeepSeek。工作台必须提示管理员该行为。

### 8.3 敏感信息规则

- 用户名和密码不进入自然语言对话；
- Cookie、令牌和验证码不进入模型上下文；
- 密码输入轨迹只记录 `credentials.password` 引用；
- Playbook 不保存真实凭据；
- 普通中央日志不保存完整 DOM 和截图；
- 本地 authoring session 临时目录随会话到期清理；
- 工具输入输出日志必须执行凭据和令牌脱敏。

## 9. 轨迹记录与人工操作学习

每个 Agent、人工或系统事件形成 Authoring Trace Event：

```json
{
  "actor": "agent | human | system",
  "action": "click",
  "input": {},
  "before_url": "",
  "after_url": "",
  "before_state_ref": "",
  "after_state_ref": "",
  "outcome": "success | failed | uncertain",
  "candidate_status": "keep | discard | review"
}
```

完整 DOM 和截图保存在 browser-agent 本地临时目录。中央事件只保存摘要、哈希和必要的失败证据引用。

### 9.1 人工点击

管理员点击远程画面时，browser-agent 除了记录归一化坐标，还必须在页面上下文中使用 `document.elementFromPoint()` 定位真实元素，并捕获：

- DOM 元素；
- role 和 accessible name；
- 文本和 label；
- 稳定属性；
- 候选选择器；
- 操作前后页面状态。

### 9.2 人工输入

- 用户名输入记录为 `credentials.username`；
- 密码输入记录为 `credentials.password`；
- 验证码内容不记录；
- 普通业务输入可以记录实际值，再由编译器判断是否参数化；
- 密码按键内容不能出现在 Trace Event、日志或模型上下文。

## 10. 选择器策略

候选选择器按以下优先级排序：

1. 稳定 `data-*` 属性；
2. 唯一 `id` 或 `name`；
3. role + accessible name；
4. label 关联；
5. 稳定属性组合；
6. 精确文本；
7. 结构化 CSS 路径。

以下选择器默认不能进入正式模板：

- 坐标；
- 随机生成 class；
- 会话生成 ID；
- 长 `nth-child` 链；
- 仅在当前账号出现的一次性文本；
- 无法在重放页面唯一命中的选择器。

找不到稳定选择器时进入人工复核；仍无法表达则报告能力缺口。

## 11. Playbook 编译

PlaybookCompiler 是确定性组件，不由 Claude 直接提交最终 JSON。

输入：

- 已确认业务目标；
- 完整候选轨迹；
- 结果契约；
- Claude 推荐主路径和参数化建议；
- 当前 Playbook schema。

处理：

- 从成功结果向前选择可重放主路径；
- 删除失败尝试、绕路和重复观察；
- 排除验证码和风险验证动作；
- 保留登录和必要等待；
- 将人工操作转换为 Browser Action；
- 将真实日期替换成 `params.biz_date`；
- 将账号密码替换成 credential 引用；
- 将店铺和任务实例信息替换成 runtime params；
- 固化结果字段映射和数据出口；
- 生成稳定步骤 ID；
- 校验动作是否由当前 runner 支持；
- 调用 `PlaybookBody.model_validate()`。

输出为草稿 Playbook。管理员可以查看步骤视图和只读 JSON，但不能直接编辑。

## 12. 模板版本与结果契约

`template_key` 是稳定业务能力，例如 `pdd.order`。

每次生成或重新生成创建不可变版本：

```text
pdd.order@1
pdd.order@2
pdd.order@3
```

版本保存：

- 原始自然语言目标；
- 提取后的业务规格；
- authoring session；
- 父版本；
- Playbook；
- 结果字段契约；
- credential schema；
- 推荐采集策略；
- 制作账号验证摘要；
- 多账号抽样验证摘要；
- 发布、升级和回滚记录。

### 12.1 结果契约兼容性

普通重新生成必须保持已有结果契约兼容：

- 不能无故删除原字段；
- 不能静默改变字段含义；
- 新页面字段优先映射到旧字段；
- 可以增加可选字段；
- 主键、业务日期和核心金额字段必须保持一致。

如果平台数据本身发生重大变化，无法保持兼容，必须创建新的模板能力或进入单独的数据迁移流程，不能作为普通新版本全量升级。

## 13. 模板健康与重新生成

模板版本状态：

```text
draft → validating → published → deprecated
```

模板健康状态：

```text
healthy → suspected_invalid → confirmed_invalid
```

系统按以下维度聚合失败：

- `template_key`；
- `template_version`；
- `failed_step_id`；
- `failure_reason`；
- 页面状态指纹变化；
- 时间窗口；
- 不同任务数量。

第一版默认规则：24 小时内至少 3 个不同任务在相同步骤出现 `PAGE_CHANGED` 或选择器失效，模板进入 `suspected_invalid` 并通知平台管理员。

`DATA_MISMATCH` 单独聚合，必须区分真实空数据与页面结构变化。

管理员点击“重新生成模板”后，Agent获得：

- 原始自然语言目标；
- 当前发布版本；
- 失效步骤及其依赖；
- 最近失败 DOM、截图和页面指纹；
- 原结果字段契约；
- credential schema 和推荐策略；
- 选定的失败任务 Profile 或专用测试账号。

Agent优先修复失效步骤；页面整体重构时可以重新探索完整流程。

## 14. 发布、全量升级与手动回滚

### 14.1 发布条件

只有同时满足以下条件才能发布：

- 管理员确认采集结果；
- Playbook schema 校验通过；
- 结果契约兼容；
- 制作账号全新上下文重放成功；
- 2 至 3 个不同任务 Profile 抽样验证成功；
- 不存在未解决能力缺口；
- 平台管理员确认发布。

### 14.2 全量自动升级

发布 V2 时：

1. 将 V2 标记为当前发布版本；
2. 创建升级批次；
3. 查找所有绑定相同 `template_key` 的任务；
4. 更新任务 `template_version`、Playbook 快照和兼容结果契约；
5. 保留凭据、店铺名称、采集策略、协助人和调度配置；
6. 已运行 Job 继续使用启动时的旧快照；
7. 下一次调度使用 V2；
8. 记录每个任务升级前后的版本和快照。

### 14.3 管理员手动回滚

模板详情展示新版本发布后的任务数、成功率、失败步骤和与旧版本的对比。

管理员点击“回滚到 V1”后：

- 创建回滚批次；
- 全部任务从下一次调度切回 V1；
- V2 保留并标记为已回滚；
- 失败证据继续保留；
- 管理员可以基于 V2 或 V1 继续生成 V3。

系统不自动回滚。

## 15. 工作台设计

### 15.1 页面结构

```text
顶部：模板、版本、制作状态、browser-agent、暂停/接管/退出
左侧：纯自然语言对话
右侧：实时浏览器主视图
底部：执行轨迹 / 采集结果 / Playbook / 验证
```

底部区域默认收起，只显示当前步骤；进入结果确认、Playbook 查看或验证阶段时展开。

### 15.2 控制权显示

工作台必须明确展示：

- Agent 控制中；
- 管理员控制中；
- Agent 已暂停；
- 等待验证码；
- 等待 browser-agent；
- 正在恢复 Agent。

同一时刻不能同时接受 Agent 和管理员输入。

### 15.3 Playbook 展示

- 业务步骤视图；
- 原始 JSON 只读视图；
- 新旧版本差异视图；
- 选择器和参数来源；
- 每一步的生成来源：Agent、人工演示或旧版本继承；
- 对应验证证据。

管理员通过自然语言要求修改，不能直接编辑 JSON。

## 16. 会话状态

```text
clarifying
connecting_agent
exploring
waiting_human
human_controlling
reviewing_result
compiling
replaying
sampling
ready_to_publish
published
blocked_capability
waiting_agent
failed
cancelled
```

刷新页面或重新登录后，finance-web 从 finance-mcp 恢复持久状态，再连接原 browser-agent。Claude Agent SDK 使用 provider session id 恢复模型上下文。

“退出”只离开页面，不终止制作会话。“取消制作”才终止 Agent、释放 Profile 并废弃草稿。

## 17. 数据模型

### 17.1 browser_template_authoring_sessions

建议字段：

- `id`
- `mode`: `create | regenerate`
- `template_key`
- `base_template_version`
- `status`
- `natural_language_goal`
- `extracted_business_spec`
- `browser_agent_id`
- `browser_profile_reference`
- `provider_session_id`
- `control_actor`
- `result_contract`
- `draft_playbook`
- `current_error`
- `created_by`
- `created_at`
- `updated_at`
- `expires_at`

不保存用户名、密码、Cookie 和验证码。

### 17.2 browser_template_authoring_events

保存：

- 对话摘要；
- 工具调用摘要；
- 人工接管事件；
- 候选步骤；
- 状态变化；
- 错误证据引用；
- Agent 与 browser-agent 心跳。

### 17.3 browser_template_health

保存：

- 模板和版本；
- 观察窗口；
- 任务数、成功数和失败数；
- 聚合失败步骤；
- 页面变化指纹；
- 健康状态；
- 最近告警时间。

### 17.4 browser_template_upgrade_batches

保存：

- 批次类型：`upgrade | rollback`；
- 模板 key；
- 源版本和目标版本；
- 状态；
- 任务总数、成功数和失败数；
- 发起管理员；
- 创建和完成时间。

批次子项保存每个任务升级前后的版本、快照摘要和结果。

### 17.5 现有表扩展

`browser_collection_system_templates` 增加：

- `parent_version`
- `authoring_session_id`
- `result_contract`
- `generation_summary`

`browser_collection_task_configs` 继续保存任务绑定版本和不可变快照。

## 18. API 与消息协议

### 18.1 finance-web 到 data-agent

```text
POST /browser-template-authoring/sessions
GET  /browser-template-authoring/sessions/{id}
POST /browser-template-authoring/sessions/{id}/messages
POST /browser-template-authoring/sessions/{id}/pause
POST /browser-template-authoring/sessions/{id}/takeover
POST /browser-template-authoring/sessions/{id}/return-control
POST /browser-template-authoring/sessions/{id}/confirm-result
POST /browser-template-authoring/sessions/{id}/start-replay
POST /browser-template-authoring/sessions/{id}/start-sampling
POST /browser-template-authoring/sessions/{id}/publish
POST /browser-template-authoring/sessions/{id}/cancel
POST /browser-template-authoring/templates/{template_key}/rollback
WS   /browser-template-authoring/sessions/{id}/stream
```

### 18.2 data-agent 到 browser-agent

```text
authoring_start
authoring_user_message
authoring_pause
authoring_takeover_start
authoring_takeover_end
authoring_replay
authoring_sample_verify
authoring_cancel
```

browser-agent 返回：

```text
authoring_status
assistant_delta
browser_frame
tool_started
tool_completed
trace_event
result_candidate
draft_ready
capability_gap
authoring_error
```

### 18.3 finance-mcp 工具边界

新增确定性工具：

- 创建、查询和更新制作会话；
- 追加事件摘要；
- 保存结果契约和 Playbook 草稿；
- 校验草稿；
- 保存重放和抽样验证结果；
- 发布模板版本；
- 创建和执行升级批次；
- 创建和执行回滚批次；
- 查询模板健康状态；
- 聚合模板失败。

## 19. 错误处理

### 19.1 browser-agent 离线

会话进入 `waiting_agent`，保留制作状态。原 Agent 重新上线后继续；超过有效期允许管理员重新绑定另一台 Agent。Profile 无法迁移时必须重新登录。

### 19.2 DeepSeek 或模型代理不可用

停止 Agent 自动操作，保留浏览器和轨迹。管理员可以接管观察，但不能发布。模型恢复后从当前页面继续。

### 19.3 Agent 重复操作或偏离目标

设置最大轮次、连续失败次数和重复页面指纹阈值。达到阈值时暂停并请求管理员。模型声称完成不能作为成功证据，必须存在真实采集结果。

### 19.4 能力缺口

保存目标动作、页面证据、现有动作无法表达的原因和建议新增 action。扩充 runner 后可以恢复原会话。

### 19.5 验证码和风控

使用现有人工接管机制。验证码轨迹不进入 Playbook，完成后重新观察页面。

### 19.6 结果错误

管理员通过自然语言描述问题，会话回到 `exploring`。旧草稿保留为迭代证据，但不能发布。

### 19.7 重放或抽样失败

展示失败 Profile、步骤、页面差异和截图，返回同一会话继续修正。不能发布部分成功模板。

### 19.8 升级部分失败

升级批次记录失败子项并允许幂等重试。发布版本不回滚，管理员根据运行结果决定继续修复或全量回滚。

## 20. 测试方案

### 20.1 单元测试

- Browser Action 工具 schema；
- Agent 工具权限白名单；
- 人工轨迹到动作原语转换；
- 验证码排除；
- 登录凭据参数化；
- 选择器稳定性排序；
- 成功主路径选择；
- Playbook 编译和 Pydantic 校验；
- 结果契约兼容性；
- 会话状态机；
- 短期模型令牌；
- 密钥、密码和 Cookie 脱敏；
- 升级和回滚幂等性。

### 20.2 browser-agent 集成测试

使用本地测试网页覆盖：

- 用户名密码登录；
- 菜单跳转；
- 日期组件；
- 弹窗；
- 表格分页；
- 文件下载；
- 接口捕获；
- 人工接管和交还；
- 人工登录轨迹学习；
- 验证码排除；
- 页面改版后重新生成。

CI 使用 Fake Claude Runtime 输出固定工具调用，不真实消耗 DeepSeek。

### 20.3 端到端测试

```text
自然语言描述
→ browser-agent 探索
→ 人工接管登录
→ 结果确认
→ 编译 V1
→ 本账号重放
→ 多 Profile 抽样验证
→ 发布
→ 新建采集任务选择模板
→ execution mode 确定性执行成功
```

页面变化回归：

```text
模拟页面改版
→ 多任务出现 PAGE_CHANGED
→ 模板进入 suspected_invalid
→ 管理员重新生成 V2
→ 抽样验证
→ 发布并全量升级
→ 管理员回滚 V1
```

### 20.4 现有回归

当前十类系统模板和已有 Playbook runner 测试必须继续通过。execution mode 不得因引入 Claude Agent SDK 而加载模型依赖、改变调度行为或增加模型调用。

## 21. 实施分期建议

### Phase 1：本地 authoring runtime 与单页探索

- Claude Agent SDK Python 接入 DeepSeek 中央代理；
- `observe_page` 和基础动作原语；
- browser-agent authoring session；
- 工作台实时画面、对话和状态；
- Agent 完成一个受控测试网页任务。

### Phase 2：人工接管学习与 Playbook 编译

- 双向控制权切换；
- 人工操作轨迹；
- 登录参数化和验证码排除；
- 稳定选择器；
- 成功主路径编译；
- 只读 Playbook 视图。

### Phase 3：真实模板生成与验证

- 采集结果确认；
- 本账号重放；
- 2 至 3 个 Profile 抽样验证；
- 发布全局系统模板；
- 新增任务模板列表接入。

### Phase 4：健康检测、重新生成、升级与回滚

- 失败聚合和 `suspected_invalid`；
- 基于旧 Playbook 和失败证据重新生成；
- 全量任务自动升级；
- 管理员全量回滚；
- 版本运行效果对比。

## 22. 成功标准

- 平台管理员不编写或编辑 JSON，即可通过自然语言和浏览器交互生成一个新模板；
- 生成模板通过本账号重放和 2 至 3 个 Profile 抽样验证；
- 普通用户可以在新增浏览器采集任务中选择新模板并成功创建任务；
- 新任务使用 execution mode 确定性执行，不调用模型；
- 人工登录能够生成参数化登录步骤，验证码不会进入 Playbook；
- 页面变化后，系统能够聚合失败并提示重新生成；
- 新版本发布后全部旧任务自动升级；
- 管理员可以审计并全量回滚；
- 现有系统模板和 Playbook 任务行为无回归；
- browser-agent 本地不保存 DeepSeek 主密钥，日志不泄露凭据和 Cookie。
