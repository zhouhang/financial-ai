# 浏览器模板自动生成与重放验证交互设计

## 背景

浏览器模板制作 Agent 已能根据自然语言完成页面操作、下载文件并生成 Playbook，但当前完成阶段仍暴露了开发者实现细节：

- 用户必须查看并确认结果契约和 Playbook JSON。
- Playbook JSON 包含大量 `null` 字段，难以阅读且没有业务价值。
- “本账号重放”只传入 `biz_date`，登录态失效时缺少 `login_username` 和 `login_password`，产生 `login action missing resolved username or password`。
- 抽样验证要求用户填写 Browser Profile，但普通用户不知道 Profile 的含义，也不应管理本地浏览器内部标识。
- 发布服务默认要求多个抽样 Profile 通过，与当前面向普通用户的制作流程冲突。

## 目标

将模板制作完成后的流程改成面向业务用户的自动化体验：

1. Agent 完成目标操作后，系统自动确认结果并生成 Playbook。
2. 系统自动使用刚才制作模板的账号和浏览器环境进行一次完整重放。
3. 用户不再查看或确认结果契约、Playbook JSON、Profile 或内部步骤 ID。
4. 自动重放通过后，由用户点击“发布模板”完成发布。
5. 登录态失效时，自动重放仍能使用本次制作会话中的登录参数完成登录。
6. Playbook 持久化内容不包含无意义的 `null` 字段，也不包含真实账号密码。

## 非目标

- 本阶段不建设跨客户、跨机器的自动抽样账号池。
- 本阶段不把验证通过后的模板自动发布。
- 本阶段不向普通用户开放 Playbook 编辑器。
- 本阶段不持久化、记录或返回用户在制作过程中输入的明文密码。

## 用户流程

### 1. Agent 制作

用户通过自然语言描述任务，Agent 在浏览器中完成操作。用户仍可多轮纠正、暂停、继续或人工接管。

### 2. 自动生成

Agent 提交有效结果后，前端不再显示“确认采集结果”弹窗。系统自动调用结果确认与编译接口，并进入“正在生成模板”状态。

### 3. 自动重放

Playbook 编译成功后，系统自动启动一次本账号重放。界面显示“正在验证模板”，不显示 Profile、Playbook 或内部执行参数。

重放使用本次制作会话绑定的 Browser Profile。若 Profile 中的登录态仍有效，`login_if_needed` 直接跳过登录；若登录态失效，则使用 Browser Agent 内存中临时保存的本次登录参数。

### 4. 验证结果

验证成功时，界面只展示：

- 模板名称。
- Agent 完成的业务动作摘要。
- “验证通过”状态。
- “发布模板”按钮。

验证失败时，界面展示经过整理的业务错误和“继续修复”按钮。用户返回对话后可让 Agent 修复，不展示 Browser Profile、原始步骤 ID或完整异常堆栈。

### 5. 发布

用户点击“发布模板”后发布模板。发布门槛只要求本次会话存在一次成功的本账号重放，不再要求用户提供抽样 Profile。

## 前端设计

`BrowserTemplateAuthoringWorkspace` 将完成阶段改为显式状态机：

- `generating`：自动确认结果并编译 Playbook。
- `validating`：自动启动本账号重放并等待验证结果。
- `validation_failed`：显示业务错误和继续修复入口。
- `ready_to_publish`：显示摘要和发布按钮。
- `publishing` / `published`：显示发布进度和结果。

前端使用会话 ID和结果候选版本建立幂等保护，确保 WebSocket 重连、组件重新渲染或重复事件不会重复编译和重放。

删除以下用户界面：

- 结果契约 JSON 确认弹窗。
- Playbook 草稿 JSON 弹窗。
- “本账号重放”按钮。
- “抽样任务 Profile”输入框。
- “抽样验证”按钮。

## Browser Agent 设计

### 临时登录参数

`BrowserActionToolServer` 在识别到登录用户名和密码输入时，除生成脱敏 trace 外，将原始值通过仅进程内回调交给当前 `_AuthoringState`：

- 只保存于 Browser Agent 当前会话内存。
- 不写入 trace、事件、日志、数据库或 Playbook。
- 不发送给前端或 Data Agent。
- 会话取消、关闭或重放结束后立即清除。

### 重放参数

`_validate` 构造 Playwright 任务参数时加入内存中的：

- `login_username`
- `login_password`
- `biz_date`

重放仍使用当前会话的 `profile_reference`，因此优先复用已登录 Profile，临时凭据只作为登录态失效时的回退。

若 Playbook 需要登录、Profile 未登录且会话中没有临时凭据，返回明确错误：“本次登录信息已失效，请返回制作流程重新登录”，不再暴露底层 `missing resolved username or password`。

## Playbook 序列化

Playbook 编译和保存时使用 Pydantic `model_dump(mode="json", exclude_none=True)`。这只移除未设置字段，不改变已有动作和执行语义。

必须继续保证：

- 登录步骤只保存 `params.login_username` 和 `params.login_password` 引用。
- Playbook、结果契约、事件和日志中不存在真实凭据。
- API 返回的 Playbook 草稿同样不包含无意义的 `null`。

## 验证与发布策略

发布服务的必要门槛调整为：

- 至少一次 `replay` 验证成功。

用户侧不再要求 `sample` 验证。后端可以保留抽样验证能力供未来内部自动账号池使用，但它不再是默认发布门槛，也不在普通用户界面中出现。

默认 `BROWSER_TEMPLATE_REQUIRED_SAMPLE_COUNT` 从 `2` 调整为 `0`；显式配置为正数时仍可用于内部环境的额外发布策略。

## API 与状态同步

沿用现有接口：

- `POST /sessions/{id}/confirm-result`
- `POST /sessions/{id}/start-replay`
- `GET /sessions/{id}/validations`
- `POST /sessions/{id}/publish`

不要求前端提交 Browser Profile。`start-replay` 在请求未提供 Profile 时使用会话绑定的 Profile。

验证成功后，服务端会话状态更新为 `ready_to_publish`；验证失败则更新为 `draft_ready`，并保留错误摘要供前端展示。

## 错误处理

- 自动编译失败：显示“模板生成失败”，保留对话和浏览器状态，允许继续让 Agent 修复。
- 重放登录失败：显示重新登录提示，不展示底层参数名或 Profile。
- 页面变化：显示“页面结构发生变化，模板需要继续修复”。
- 下载失败：显示“文件下载验证失败，请继续修复下载步骤”。
- WebSocket 或请求中断：恢复后根据服务端会话状态和验证记录继续流程，不重复启动已完成动作。

## 验收标准

1. Agent 提交结果后无需用户确认 JSON，自动生成 Playbook并启动重放。
2. 用户界面不显示 Playbook JSON、结果契约 JSON、Browser Profile 或抽样验证控件。
3. Playbook API 和数据库内容不包含未设置字段对应的 `null`。
4. 本账号重放在已登录 Profile 下成功。
5. 清除 Profile 登录态后，只要当前制作会话仍持有临时登录参数，重放仍能成功登录并执行。
6. Playbook、日志、事件和 API 响应中不存在明文账号密码。
7. 自动重放成功后显示“验证通过”和“发布模板”按钮。
8. 发布只要求本账号重放成功，默认不要求抽样 Profile。
9. 验证失败时用户能返回对话继续修复，不暴露内部错误细节。

## 测试范围

- 前端组件测试：自动确认、自动重放、幂等保护、成功/失败状态、无 Profile 控件、发布按钮门槛。
- Data Agent API/Gateway 测试：默认 Profile、验证状态持久化、`ready_to_publish` 状态。
- Browser Agent 测试：临时凭据捕获、脱敏、重放参数注入、会话结束清理。
- Finance MCP 测试：`exclude_none` 输出、默认零抽样门槛、显式抽样门槛兼容。
- 端到端测试：自然语言制作完成后自动重放并发布，UI 全程不出现 Playbook JSON 和 Profile。
