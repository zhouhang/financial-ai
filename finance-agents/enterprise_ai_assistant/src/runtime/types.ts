export interface RuntimeRequest {
  sessionId: string;
  runId?: string;
  companyId: string;
  userId: string;
  prompt: string;
  model: string;
  providerSessionId?: string;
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
  type: 'raw' | 'assistant_delta' | 'artifact' | 'trace' | 'done' | 'error';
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
