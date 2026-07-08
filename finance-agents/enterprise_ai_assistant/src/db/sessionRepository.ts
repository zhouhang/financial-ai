export interface EnterpriseAiSessionRecord {
  id: string;
  companyId: string;
  userId: string | null;
  chatSessionId: string;
  provider: string;
  model: string;
  providerSessionId: string;
  homeDir: string;
  workDir: string;
  title: string;
  sessionSummary: string;
  status: string;
  sessionSecretHash: string;
}

export interface InternalSessionRecord {
  id: string;
  companyId: string;
  workDir: string;
  sessionSecretHash: string;
}

export interface EnterpriseAiConversationSummary {
  id: string;
  chat_session_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  status: string;
}

export interface EnterpriseAiConversationMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface EnterpriseAiConversationDetail extends EnterpriseAiConversationSummary {
  messages: EnterpriseAiConversationMessage[];
}

export interface SessionRepository {
  getOrCreateSession(input: {
    companyId: string;
    userId: string;
    chatSessionId: string;
    model: string;
    homeDir: string;
    workDir: string;
  }): Promise<EnterpriseAiSessionRecord>;
  createMessage(input: {
    sessionId: string;
    role: 'user' | 'assistant' | 'system';
    content: string;
    metadata?: Record<string, unknown>;
  }): Promise<string>;
  createRun(input: { sessionId: string; userMessageId: string }): Promise<string>;
  updateRunStage(runId: string, stage: string): Promise<void>;
  finishRun(
    runId: string,
    status: 'completed' | 'failed',
    error?: { code: string; message: string },
  ): Promise<void>;
  setProviderSessionId(sessionId: string, providerSessionId: string): Promise<void>;
  listRecentMessages(input: {
    sessionId: string;
    limit: number;
  }): Promise<Array<{ role: 'user' | 'assistant' | 'system'; content: string }>>;
  setSessionSecretHash(sessionId: string, secretHash: string): Promise<void>;
  getSessionForInternalToken(sessionId: string): Promise<InternalSessionRecord | null>;
  listConversations(input: {
    companyId: string;
    userId: string;
    limit: number;
    offset: number;
  }): Promise<EnterpriseAiConversationSummary[]>;
  getConversation(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<EnterpriseAiConversationDetail | null>;
  deleteConversation(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<boolean>;
}

interface QueryResult<T> {
  rows: T[];
}

interface PoolClientLike {
  query<T = Record<string, unknown>>(sql: string, params?: unknown[]): Promise<QueryResult<T>>;
  release(): void;
}

interface PoolLike {
  connect(): Promise<PoolClientLike>;
}

interface SessionRow {
  id: string;
  company_id: string;
  user_id: string | null;
  chat_session_id: string;
  provider: string;
  model: string;
  provider_session_id: string;
  home_dir: string;
  work_dir: string;
  title: string;
  session_summary: string;
  status: string;
  session_secret_hash: string;
}

interface InternalSessionRow {
  id: string;
  company_id: string;
  work_dir: string;
  session_secret_hash: string;
}

interface ConversationRow {
  id: string;
  chat_session_id: string;
  title: string;
  created_at: string;
  last_used_at: string;
  status: string;
}

interface MessageRow {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export class PostgresSessionRepository implements SessionRepository {
  constructor(private readonly pool: PoolLike) {}

  async getOrCreateSession(input: {
    companyId: string;
    userId: string;
    chatSessionId: string;
    model: string;
    homeDir: string;
    workDir: string;
  }): Promise<EnterpriseAiSessionRecord> {
    const row = await this.withClient(async (client) => {
      const result = await client.query<SessionRow>(
        `
        INSERT INTO public.enterprise_ai_session (
          company_id,
          user_id,
          chat_session_id,
          model,
          home_dir,
          work_dir
        )
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (company_id, user_id, chat_session_id) DO UPDATE
        SET
          last_used_at = CURRENT_TIMESTAMP,
          model = EXCLUDED.model,
          home_dir = EXCLUDED.home_dir,
          work_dir = EXCLUDED.work_dir
        RETURNING
          id,
          company_id,
          user_id,
          chat_session_id,
          provider,
          model,
          provider_session_id,
          home_dir,
          work_dir,
          title,
          session_summary,
          status,
          session_secret_hash
        `,
        [
          input.companyId,
          input.userId,
          input.chatSessionId,
          input.model,
          input.homeDir,
          input.workDir,
        ],
      );
      return requireOne(result.rows, 'enterprise_ai_session');
    });

    return mapSessionRow(row);
  }

  async createMessage(input: {
    sessionId: string;
    role: 'user' | 'assistant' | 'system';
    content: string;
    metadata?: Record<string, unknown>;
  }): Promise<string> {
    return this.withClient(async (client) => {
      const result = await client.query<{ id: string }>(
        `
        INSERT INTO public.enterprise_ai_message (session_id, role, content, metadata)
        VALUES ($1, $2, $3, $4)
        RETURNING id
        `,
        [input.sessionId, input.role, input.content, input.metadata ?? {}],
      );
      const messageId = requireOne(result.rows, 'enterprise_ai_message').id;
      await client.query(
        `
        UPDATE public.enterprise_ai_session
        SET
          last_used_at = CURRENT_TIMESTAMP,
          title = CASE
            WHEN $2 = 'user' AND COALESCE(NULLIF(title, ''), '') = ''
              THEN LEFT($3, 80)
            ELSE title
          END
        WHERE id = $1
        `,
        [input.sessionId, input.role, input.content],
      );
      return messageId;
    });
  }

  async createRun(input: { sessionId: string; userMessageId: string }): Promise<string> {
    return this.withClient(async (client) => {
      const result = await client.query<{ id: string }>(
        `
        INSERT INTO public.enterprise_ai_run (session_id, user_message_id)
        VALUES ($1, $2)
        RETURNING id
        `,
        [input.sessionId, input.userMessageId],
      );
      return requireOne(result.rows, 'enterprise_ai_run').id;
    });
  }

  async updateRunStage(runId: string, stage: string): Promise<void> {
    await this.withClient(async (client) => {
      await client.query(
        `
        UPDATE public.enterprise_ai_run
        SET stage = $2
        WHERE id = $1
        `,
        [runId, stage],
      );
    });
  }

  async finishRun(
    runId: string,
    status: 'completed' | 'failed',
    error?: { code: string; message: string },
  ): Promise<void> {
    await this.withClient(async (client) => {
      await client.query(
        `
        UPDATE public.enterprise_ai_run
        SET
          ended_at = CURRENT_TIMESTAMP,
          status = $2,
          error_code = $3,
          error_message = $4
        WHERE id = $1
        `,
        [runId, status, error?.code ?? '', error?.message ?? ''],
      );
    });
  }

  async setProviderSessionId(sessionId: string, providerSessionId: string): Promise<void> {
    await this.withClient(async (client) => {
      await client.query(
        `
        UPDATE public.enterprise_ai_session
        SET provider_session_id = $2, last_used_at = CURRENT_TIMESTAMP
        WHERE id = $1
        `,
        [sessionId, providerSessionId],
      );
    });
  }

  async listRecentMessages(input: {
    sessionId: string;
    limit: number;
  }): Promise<Array<{ role: 'user' | 'assistant' | 'system'; content: string }>> {
    return this.withClient(async (client) => {
      const result = await client.query<{ role: 'user' | 'assistant' | 'system'; content: string }>(
        `
        SELECT role, content
        FROM (
          SELECT role, content, created_at, id
          FROM public.enterprise_ai_message
          WHERE session_id = $1
          ORDER BY created_at DESC, id DESC
          LIMIT $2
        ) recent
        ORDER BY created_at ASC, id ASC
        `,
        [input.sessionId, input.limit],
      );
      return result.rows;
    });
  }

  async setSessionSecretHash(sessionId: string, secretHash: string): Promise<void> {
    await this.withClient(async (client) => {
      await client.query(
        `
        UPDATE public.enterprise_ai_session
        SET session_secret_hash = $2, last_used_at = CURRENT_TIMESTAMP
        WHERE id = $1
        `,
        [sessionId, secretHash],
      );
    });
  }

  async getSessionForInternalToken(sessionId: string): Promise<InternalSessionRecord | null> {
    return this.withClient(async (client) => {
      const result = await client.query<InternalSessionRow>(
        `
        SELECT id, company_id, work_dir, session_secret_hash
        FROM public.enterprise_ai_session
        WHERE id = $1 AND status = 'active'
        `,
        [sessionId],
      );
      const row = result.rows[0];
      if (!row) {
        return null;
      }
      return {
        id: row.id,
        companyId: row.company_id,
        workDir: row.work_dir,
        sessionSecretHash: row.session_secret_hash,
      };
    });
  }

  async listConversations(input: {
    companyId: string;
    userId: string;
    limit: number;
    offset: number;
  }): Promise<EnterpriseAiConversationSummary[]> {
    return this.withClient(async (client) => {
      const result = await client.query<ConversationRow>(
        `
        SELECT id, chat_session_id, title, created_at, last_used_at, status
        FROM public.enterprise_ai_session
        WHERE company_id = $1 AND user_id = $2 AND status = 'active'
        ORDER BY last_used_at DESC
        LIMIT $3 OFFSET $4
        `,
        [input.companyId, input.userId, input.limit, input.offset],
      );
      return result.rows.map(mapConversationRow);
    });
  }

  async getConversation(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<EnterpriseAiConversationDetail | null> {
    return this.withClient(async (client) => {
      const sessionResult = await client.query<ConversationRow>(
        `
        SELECT id, chat_session_id, title, created_at, last_used_at, status
        FROM public.enterprise_ai_session
        WHERE id = $1 AND company_id = $2 AND user_id = $3 AND status = 'active'
        `,
        [input.sessionId, input.companyId, input.userId],
      );
      const session = sessionResult.rows[0];
      if (!session) {
        return null;
      }

      const messageResult = await client.query<MessageRow>(
        `
        SELECT id, role, content, metadata, created_at
        FROM public.enterprise_ai_message
        WHERE session_id = $1
        ORDER BY created_at ASC, id ASC
        `,
        [input.sessionId],
      );

      return {
        ...mapConversationRow(session),
        messages: messageResult.rows.map(mapMessageRow),
      };
    });
  }

  async deleteConversation(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<boolean> {
    return this.withClient(async (client) => {
      const result = await client.query<{ id: string }>(
        `
        UPDATE public.enterprise_ai_session
        SET status = 'deleted', last_used_at = CURRENT_TIMESTAMP
        WHERE id = $1 AND company_id = $2 AND user_id = $3
        RETURNING id
        `,
        [input.sessionId, input.companyId, input.userId],
      );
      return result.rows.length > 0;
    });
  }

  private async withClient<T>(callback: (client: PoolClientLike) => Promise<T>): Promise<T> {
    const client = await this.pool.connect();
    try {
      return await callback(client);
    } finally {
      client.release();
    }
  }
}

function requireOne<T>(rows: T[], entity: string): T {
  const row = rows[0];
  if (!row) {
    throw new Error(`Failed to load ${entity}`);
  }
  return row;
}

function mapSessionRow(row: SessionRow): EnterpriseAiSessionRecord {
  return {
    id: row.id,
    companyId: row.company_id,
    userId: row.user_id,
    chatSessionId: row.chat_session_id,
    provider: row.provider,
    model: row.model,
    providerSessionId: row.provider_session_id,
    homeDir: row.home_dir,
    workDir: row.work_dir,
    title: row.title,
    sessionSummary: row.session_summary,
    status: row.status,
    sessionSecretHash: row.session_secret_hash,
  };
}

function mapConversationRow(row: ConversationRow): EnterpriseAiConversationSummary {
  return {
    id: row.id,
    chat_session_id: row.chat_session_id,
    title: row.title || '新对话',
    created_at: toIsoString(row.created_at),
    updated_at: toIsoString(row.last_used_at || row.created_at),
    status: row.status,
  };
}

function mapMessageRow(row: MessageRow): EnterpriseAiConversationMessage {
  return {
    id: row.id,
    role: row.role,
    content: row.content,
    metadata: row.metadata || {},
    created_at: toIsoString(row.created_at),
  };
}

function toIsoString(value: unknown): string {
  if (value instanceof Date) {
    return value.toISOString();
  }
  return String(value || '');
}
