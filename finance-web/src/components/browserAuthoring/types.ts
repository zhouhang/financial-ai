export type BrowserAuthoringSessionStatus =
  | 'clarifying'
  | 'connecting_agent'
  | 'running'
  | 'paused'
  | 'completed'
  | 'cancelled'
  | 'failed'
  | 'result_review'
  | 'draft_ready'
  | 'validating'
  | 'ready_to_publish'
  | string;

export interface BrowserAuthoringSession {
  id: string;
  status: BrowserAuthoringSessionStatus;
  natural_language_goal: string;
  browser_agent_id?: string;
  control_actor?: 'agent' | 'admin' | 'none';
  error_message?: string;
  current_error?: string;
  instruction_revision?: number;
}

export interface CreateBrowserAuthoringSessionResponse {
  session: BrowserAuthoringSession;
  stream_token: string;
}

export interface GetBrowserAuthoringSessionResponse {
  session: BrowserAuthoringSession;
  events?: BrowserAuthoringEvent[];
}

export interface BrowserAuthoringEvent {
  sequence_no?: number;
  event_type: string;
  event_summary?: Record<string, unknown>;
}

export interface BrowserAuthoringFrame {
  frame_id: number;
  mime: string;
  width: number;
  height: number;
  data: string;
}

export interface BrowserAuthoringMessage {
  id: string;
  role: 'user' | 'assistant';
  text: string;
}

export interface BrowserAuthoringToolEvent {
  id: string;
  tool: string;
  status: 'running' | 'completed' | 'failed';
  summary?: string;
  occurredAt: number;
}

export type BrowserAuthoringConnectionStatus =
  | 'idle'
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'closed';

export interface BrowserAuthoringStreamEvent {
  type: string;
  code?: string;
  revision?: number;
  instruction_revision?: number;
  replayed?: boolean;
  id?: string;
  status?: BrowserAuthoringSessionStatus;
  browser_agent_id?: string;
  agent_id?: string;
  control_actor?: 'agent' | 'admin' | 'none';
  text?: string;
  tool?: string;
  tool_name?: string;
  summary?: string;
  error?: string;
  message?: string;
  frame_id?: number;
  mime?: string;
  width?: number;
  height?: number;
  data?: string;
  result_contract?: Record<string, unknown>;
  validation_type?: 'replay' | 'sample';
  browser_profile_reference?: string;
  result_summary?: Record<string, unknown>;
  failed_step_id?: string;
  error_message?: string;
  draft_revision?: number;
  created_at?: string;
  completed_at?: string;
}

export interface BrowserAuthoringValidation {
  id?: string;
  validation_type: 'replay' | 'sample';
  browser_profile_reference: string;
  status: 'running' | 'success' | 'failed';
  result_summary?: Record<string, unknown>;
  failed_step_id?: string;
  error_message?: string;
  draft_revision?: number;
  created_at?: string;
  completed_at?: string;
}

export interface BrowserAuthoringValidationsResponse {
  validations: BrowserAuthoringValidation[];
}
