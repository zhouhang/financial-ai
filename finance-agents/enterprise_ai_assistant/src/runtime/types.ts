export interface RuntimeConversationHistoryMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface RuntimeRequest {
  sessionId: string;
  runId?: string;
  companyId: string;
  userId: string;
  prompt: string;
  model: string;
  providerSessionId?: string;
  // 仅当预期会走 resume（session 已有 providerSessionId）时由 server.ts 填充：
  // resume 失败降级为新会话时，用于把 DB 里的历史对话重新注入 prompt，
  // 避免降级后的新会话只看到当轮问题（多轮记忆静默丢失）。
  conversationHistory?: RuntimeConversationHistoryMessage[];
  homeDir: string;
  workDir: string;
  env: Record<string, string>;
}

export type RuntimeTraceType =
  | 'stage'
  | 'tool_call'
  | 'tool_result'
  | 'tool_progress'
  | 'execution_summary'
  | 'error';

export type RuntimeTraceStatus =
  | 'running'
  | 'completed'
  | 'blocked'
  | 'failed'
  | 'closed'
  | 'info';

export interface RuntimeTraceEvent {
  traceType: RuntimeTraceType;
  title: string;
  detail?: string;
  status: RuntimeTraceStatus;
  toolName?: string;
  metadata?: Record<string, unknown>;
}

export interface RuntimeEvent {
  type: 'raw' | 'assistant_delta' | 'artifact' | 'trace' | 'done' | 'error' | 'provider_session';
  text?: string;
  raw?: unknown;
  trace?: RuntimeTraceEvent;
  providerSessionId?: string;
  artifact?: {
    type: 'script' | 'sql' | 'result_json' | 'answer_md' | 'trace' | 'file';
    path?: string;
    preview?: string;
    metadata?: Record<string, unknown>;
  };
  error?: { code: string; message: string };
}

export interface AgentRuntime {
  run(request: RuntimeRequest): AsyncIterable<RuntimeEvent>;
}
