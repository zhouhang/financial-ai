# 浏览器模板制作多轮纠正与中断设计

## 1. 背景

浏览器模板制作工作台已经支持管理员通过自然语言驱动 browser-agent 操作真实浏览器，并在探索完成后生成确定性 Playbook。当前多轮对话存在两个直接影响可用性的问题：

- Agent 会把用户没有提及的概念擅自收窄到具体品牌。例如用户要求查找“最新的一封电子发票有关的邮件”，Agent 可能错误理解为“阿里云电子发票”；
- 管理员在 Agent 执行中发送纠正消息时，browser-agent coordinator 返回 `authoring session is already running`，导致纠正消息无法中断当前错误执行。

本设计在不丢失当前浏览器页面、登录状态和有效探索轨迹的前提下，让模板制作成为真正可纠正的多轮 Agent 会话。

## 2. 目标

- 管理员可以在 Agent 推理或操作期间随时发送补充或纠正消息；
- 最新用户消息优先于与其冲突的历史理解和 Agent 推断；
- 中断后保留 Chrome、当前页面、登录状态和已完成轨迹；
- 被中断的旧运行不能继续发起浏览器动作或覆盖新运行状态；
- Agent 不得把宽泛概念擅自收窄为用户未提及的品牌、平台、组织或对象；
- 信息不足时 Agent 必须基于页面证据继续观察，仍无法判断时向用户追问；
- 多轮探索完成后仍生成确定性 Playbook，并通过制作账号重放和不同账号/Profile 验证。

## 3. 非目标

- 不支持撤销已经完成且对远端系统产生不可逆影响的浏览器动作；
- 不允许两个 Agent generation 并发控制同一浏览器 Profile；
- 不通过重开浏览器实现纠正；
- 不把完整对话或账号密码写入 Playbook；
- 不降低验证码、风险验证和人工接管的现有约束。

## 4. 已确认决策

- 采用“最新纠正优先”语义；
- 收到执行中消息后立即取消当前 Claude Agent 推理；
- 已经进入单线程 Playwright executor 的同步动作允许完成，但旧 Agent 不得发起下一步动作；
- 保留当前浏览器页面和会话，随后从当前页面重新 `observe_page`；
- 新运行携带原始目标、按顺序排列的用户消息和明确的覆盖规则；
- 使用 generation 隔离旧运行的迟到事件；
- 页面证据不足时询问用户，不猜测具体品牌或实体。

## 5. 状态模型

`_AuthoringState` 增加：

- `user_messages: list[str]`：原始目标之后的用户补充与纠正消息；
- `run_generation: int`：每次开始或继续运行时递增；
- `interrupt_lock: asyncio.Lock`：串行处理连续到达的纠正消息；
- `pending_message: str`：中断过程中最后到达的用户消息，采用 latest-wins 合并；
- `runtime_started: bool`：区分浏览器仍在打开和 Agent 已开始推理的阶段。

原始目标保存在 `original_goal`。`current_goal` 不再简单等于最新消息，而是每次运行前根据完整用户消息历史生成 continuation prompt。

## 6. 中断流程

管理员发送消息时：

1. data-agent 持久化用户消息并发送 `authoring_user_message`；
2. coordinator 将消息追加到 `user_messages`；
3. 如果当前运行仍活跃，递增 `run_generation`，取消 `active_task` 并等待 Claude SDK 断开；
4. 已进入 Playwright 单线程 executor 的动作自然结束，新动作必须等待同一 executor；
5. coordinator 保留 `AuthoringBrowserSession`、页面、Profile 和已完成轨迹；
6. coordinator 生成包含覆盖规则的 continuation prompt；
7. 使用已有 `provider_session_id` 恢复 Claude 会话，从当前页面重新观察并继续；
8. 向工作台发送 `exploring` 状态，而不是返回“会话正在运行”错误。

连续纠正消息采用 latest-wins：中断尚未完成时，新消息仍追加到历史，但只启动一次新运行，新运行使用最后一条消息作为最高优先级指令。

## 7. 多轮语义规则

continuation prompt 必须明确包含：

- 原始任务目标；
- 用户后续消息的时间顺序；
- 最新用户消息；
- “最新消息覆盖所有冲突的旧理解和 Agent 推断”；
- “不得引入用户未明确提出且页面证据不能证明的品牌、平台或实体”；
- “继续前先调用 `observe_page`”；
- “存在多个合理解释且页面证据不足时，停止操作并向用户询问”。

例如：

```text
原始目标：打开邮箱并下载第五封邮件的附件。
用户补充 1：找到最新的一封电子发票有关的邮件，下载附件吧。
用户补充 2：不是阿里云发票，只要是电子发票邮件即可。

用户补充 2 是最高优先级纠正。不得继续使用“阿里云发票”这一旧推断。
保留当前页面状态，先重新观察页面，再按纠正后的目标继续。
```

系统提示同时增加通用约束：不得把“电子发票”等宽泛条件自动改写为具体供应商；只有用户明确说明或页面证据唯一确定时才能使用具体实体。

## 8. Generation 隔离

每次 `_run_runtime` 接收启动时的 generation。处理 runtime event 前比较：

```text
event_generation == state.run_generation
```

不相等时丢弃旧运行的 assistant delta、工具状态、done、error 和 provider session 更新。工具本身仍通过单线程 executor 串行，确保新运行不会与尚未返回的旧同步动作并发操作页面。

取消导致的 `asyncio.CancelledError` 是正常控制流，不发送失败状态，不关闭浏览器会话。

## 9. 前端行为

工作台继续允许在 `exploring`、`running` 和 `waiting_agent` 状态输入消息。

- 发送纠正后立即把用户消息加入对话；
- 服务端进入新 generation 后继续显示“制作中”；
- 不把主动中断显示为失败；
- 真正的模型、工具或连接错误仍按现有错误状态展示；
- 终态会话仍禁止发送消息。

第一版不增加单独的“停止并纠正”按钮，自然语言发送动作本身即表示补充或纠正。

## 10. 测试设计

### 10.1 coordinator 单元测试

- 空闲状态发送消息：恢复 provider session 并携带完整多轮上下文；
- 运行中发送消息：取消旧 runtime，不返回 already-running 错误，并启动新 generation；
- 连续发送两条纠正：仅最后 generation 有效，prompt 包含全部用户消息且最新消息优先；
- 旧 generation 迟到事件：不再发送到 data-agent；
- 中断后浏览器 session 不关闭，Profile 和页面对象保持不变；
- 主动取消整个制作会话仍关闭浏览器。

### 10.2 语义回归测试

使用确定性 runtime 测试以下对话：

1. “打开邮箱并下载第五封邮件的附件”；
2. Agent 表示未找到并请求确认；
3. “找到最新的一封电子发票有关的邮件，下载附件吧”；
4. 执行中发送“不是阿里云发票，只要是电子发票邮件即可”；
5. 新运行 prompt 明确排除阿里云这一旧推断，并要求重新观察当前页面。

### 10.3 Playbook 验证

- 在制作账号完成探索并生成 Playbook；
- 使用制作账号执行 replay，证明 Playbook 不依赖 Agent 对话；
- 使用不同账号/Profile 执行 sample verification；
- 两个账号的邮件数量、顺序或内容可以不同，Playbook 应按“最新电子发票邮件”这一语义稳定定位，而不是固化第五行或特定品牌文本；
- 登录凭据来自 Profile/参数，不写入 Playbook 明文；
- 两次验证均成功后才允许发布。

## 11. 完成标准

- 运行中纠正不再产生 `authoring session is already running`；
- 最新纠正能中断错误理解并从现有页面继续；
- 测试证明旧 generation 不能继续更新会话；
- 邮箱案例能够通过多轮对话完成探索；
- 生成的 Playbook 在制作账号重放成功；
- 同一 Playbook 在不同账号/Profile 验证成功；
- 现有暂停、人工接管、取消、验证码处理和确定性执行路径无回归。
