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

export interface RuntimeEvent {
  type: 'raw' | 'assistant_delta' | 'artifact' | 'done' | 'error';
  text?: string;
  raw?: unknown;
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
