import {
  COMPANY_DATA_CONTEXT_PACK_TYPE,
  type CompanyDataContextPack,
} from './companyDataContextTypes.js';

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

export interface CachedCompanyDataContextPack {
  pack: CompanyDataContextPack | null;
  markdown: string;
  sourceHash: string;
  status: 'ready' | 'failed';
  expiresAt: string | null;
}

export interface CompanyDataContextPackRepository {
  getPack(companyId: string): Promise<CachedCompanyDataContextPack | null>;
  upsertPack(input: {
    companyId: string;
    pack: CompanyDataContextPack;
    markdown: string;
    expiresAt: string;
  }): Promise<void>;
  markFailed(input: { companyId: string; errorMessage: string }): Promise<void>;
}

export class PostgresCompanyDataContextPackRepository implements CompanyDataContextPackRepository {
  constructor(private readonly pool: PoolLike) {}

  async getPack(companyId: string): Promise<CachedCompanyDataContextPack | null> {
    return this.withClient(async (client) => {
      const result = await client.query<{
        pack_json: CompanyDataContextPack | null;
        pack_markdown: string;
        source_hash: string;
        status: 'ready' | 'failed';
        expires_at: string | null;
      }>(
        `
        SELECT pack_json, pack_markdown, source_hash, status, expires_at::text
        FROM public.enterprise_ai_context_packs
        WHERE company_id = $1 AND pack_type = $2
        `,
        [companyId, COMPANY_DATA_CONTEXT_PACK_TYPE],
      );
      const row = result.rows[0];
      if (!row) return null;
      return {
        pack: row.pack_json,
        markdown: row.pack_markdown,
        sourceHash: row.source_hash,
        status: row.status,
        expiresAt: row.expires_at,
      };
    });
  }

  async upsertPack(input: {
    companyId: string;
    pack: CompanyDataContextPack;
    markdown: string;
    expiresAt: string;
  }): Promise<void> {
    await this.withClient(async (client) => {
      await client.query(
        `
        INSERT INTO public.enterprise_ai_context_packs (
          company_id,
          pack_type,
          status,
          pack_json,
          pack_markdown,
          source_hash,
          generated_at,
          expires_at,
          error_message
        )
        VALUES ($1, $2, 'ready', $3, $4, $5, $6, $7, '')
        ON CONFLICT (company_id, pack_type) DO UPDATE
        SET
          status = 'ready',
          pack_json = EXCLUDED.pack_json,
          pack_markdown = EXCLUDED.pack_markdown,
          source_hash = EXCLUDED.source_hash,
          generated_at = EXCLUDED.generated_at,
          expires_at = EXCLUDED.expires_at,
          error_message = '',
          updated_at = CURRENT_TIMESTAMP
        `,
        [
          input.companyId,
          COMPANY_DATA_CONTEXT_PACK_TYPE,
          input.pack,
          input.markdown,
          input.pack.sourceHash,
          input.pack.generatedAt,
          input.expiresAt,
        ],
      );
    });
  }

  async markFailed(input: { companyId: string; errorMessage: string }): Promise<void> {
    await this.withClient(async (client) => {
      await client.query(
        `
        INSERT INTO public.enterprise_ai_context_packs (
          company_id,
          pack_type,
          status,
          error_message,
          pack_json,
          pack_markdown,
          source_hash,
          generated_at
        )
        VALUES ($1, $2, 'failed', $3, '{}'::jsonb, '', '', CURRENT_TIMESTAMP)
        ON CONFLICT (company_id, pack_type) DO UPDATE
        SET
          status = 'failed',
          error_message = EXCLUDED.error_message,
          updated_at = CURRENT_TIMESTAMP
        `,
        [input.companyId, COMPANY_DATA_CONTEXT_PACK_TYPE, input.errorMessage.slice(0, 1000)],
      );
    });
  }

  private async withClient<T>(fn: (client: PoolClientLike) => Promise<T>): Promise<T> {
    const client = await this.pool.connect();
    try {
      return await fn(client);
    } finally {
      client.release();
    }
  }
}
