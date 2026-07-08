export type EnterpriseAiStage =
  | 'understanding'
  | 'planning'
  | 'querying'
  | 'coding'
  | 'running'
  | 'summarizing'
  | 'done'
  | 'error';

export interface AuthenticatedUser {
  userId: string;
  companyId: string;
  role?: string;
  raw: Record<string, unknown>;
}

export interface ChatStreamRequest {
  chatSessionId?: string;
  message: string;
}

export interface StreamEvent {
  type: 'stage' | 'assistant_delta' | 'artifact' | 'trace' | 'done' | 'error';
  stage?: EnterpriseAiStage;
  text?: string;
  trace_id?: string;
  trace_type?: string;
  title?: string;
  detail?: string;
  status?: string;
  tool_name?: string;
  artifact_type?: string;
  artifact_id?: string;
  run_id?: string;
  answer_id?: string;
  session_id?: string;
  chat_session_id?: string;
  trust_status?: string;
  verification_status?: string;
  code?: string;
  message?: string;
  payload?: Record<string, unknown>;
}
