# 企业 AI 多轮对话失忆修复规格（resume 降级注入历史 + provider 会话持久化）

**日期**: 2026-07-08
**症状**: 追问轮（如"6月"）丢失第一轮意图（"按照文件模板，将万游店铺的数据填充进去"），agent 把追问当独立新问题冷解读。
**影响面**: 所有多轮对话。生产每次发版/容器重启后必然批量触发（静默失忆，用户只觉得 AI 变傻）。

## 根因链（2026-07-08 本地实锤）

1. 多轮记忆唯一载体 = Claude Agent SDK 磁盘对话文件：`<session.home_dir>/.claude/projects/<workdir哈希>/<provider_session_id>.jsonl`
2. home/work 根在 `/private/tmp/tally-enterprise-ai-local`（本地）/ 容器 `/tmp`（生产，非持久卷）→ macOS periodic 清理 3 天未访问文件 / 容器重启清空
3. 文件消失后 resume 报 `No conversation found with session ID: <id>`
4. `claudeAgentRuntime.ts` 降级逻辑 = `resume = undefined` 全新对话重试，**prompt 只有当轮 question.md**（如"6月"二字）→ 失忆
5. 降级新对话产生的新 provider_session_id **未持久化**（写回只挂在 `done` 事件，server.ts:526；失败/超时的 run 不发 done；实测 completed run eb7f590b 也没写回成功）→ DB 永远指着死 id，**之后每一轮都重复失忆**

实证：session `smoke-probe-uuid`（chat-cb4f5618）DB 存 `provider_session_id=8aef18dd`（文件已不存在），磁盘实际只有今天新生成的 `1ab1c8f0.jsonl`，DB 未更新。

## 修复（按优先级）

### Fix 1（治本）：resume 降级时注入自有 DB 对话历史

- `enterprise_ai_message` 表存有完整对话（role/content/created_at），失忆没有理由
- `RuntimeRequest`（runtime/types.ts）增加可选 `conversationHistory: Array<{ role: 'user'|'assistant'; content: string }>`
- server.ts 构造 request 时：若 session 有 providerSessionId（即预期走 resume），从消息仓库取最近 N 轮（建议 8 条、单条截断 2000 字符、按时间正序）填入
- `claudeAgentRuntime.ts` 的 `RecoverableProviderSessionError` 降级分支：重试前把 prompt 重建为「历史对话块 + 原 prompt」。历史块格式建议：

```
# 此前对话（会话恢复失败，以下为历史记录，请延续其中的任务意图）
[用户] 按照文件模板，将万游店铺的数据填充进去
[助手] 请问需要填充哪个月份的数据？
# 当前用户消息
6月
```

- 注意：仅降级路径注入（resume 成功时 SDK 自带记忆，重复注入浪费 token）

### Fix 2：provider_session_id 尽早持久化

- runtime 在收到 SDK 首个带 session_id 的事件（init/system）时就产出一个归一化事件（如 `{type:'provider_session', providerSessionId}`），server 收到即 `sessionStore.setProviderSessionId(...)`——不等 done
- 降级重试产生的新会话 id 同样走此路径
- 保留 done 时的写回作为兜底

### Fix 3（缓解，可后置）：work/home 根挪出 /tmp

- 本地：`~/tally-enterprise-ai-local` 或项目内 var/ 目录；生产：持久卷
- 只是延长寿命，Fix 1 才是根治（磁盘丢失总会发生：清理/迁移/换机）

## 测试要求（TDD）

1. runtime 单测（tests/claudeAgentRuntime.test.ts）：fake query 第一次抛 `No conversation found with session ID: x`（resume 有值时），第二次成功——断言：第二次调用 options.resume===undefined 且 prompt 含历史块中的第一轮内容；断言收到 provider_session 事件携带新 id
2. server/stream 测试：provider_session 事件到达即触发 setProviderSessionId（不依赖 done）
3. 回归：resume 成功路径 prompt 不含历史块（不重复注入）

## 现场排查工具（复盘用）

- 会话/运行记录：`enterprise_ai_session`（provider_session_id/home_dir）、`enterprise_ai_run`（error_message）、`enterprise_ai_message`
- 磁盘对话：`<home_dir>/.claude/projects/*/<id>.jsonl`
- 服务日志：`logs/enterprise-ai-assistant.log` 搜 `No conversation found` / `chat stream failed`
