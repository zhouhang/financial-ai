export type EnterpriseAiStage =
  | 'understanding'
  | 'planning'
  | 'querying'
  | 'coding'
  | 'running'
  | 'summarizing'
  | 'done'
  | 'error';

export interface EnterpriseAiStreamEvent {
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
  payload?: Record<string, unknown>;
  run_id?: string;
  answer_id?: string;
  session_id?: string;
  chat_session_id?: string;
  code?: string;
  message?: string;
}

export interface EnterpriseAiMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  createdAt: Date;
}

export interface EnterpriseAiStageEntry {
  stage: EnterpriseAiStage;
  text: string;
  createdAt: Date;
}
