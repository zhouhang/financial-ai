export type EnterpriseAiArtifactType =
  | 'script'
  | 'sql'
  | 'result_json'
  | 'answer_md'
  | 'trace'
  | 'file';

export interface RecordArtifactInput {
  sessionId: string;
  runId: string;
  artifactType: EnterpriseAiArtifactType;
  storageRef: string;
  contentPreview: string;
  originalFilename?: string;
  contentType?: string;
  sizeBytes?: number;
  checksum?: string;
  expiresAt?: string;
  metadata?: Record<string, unknown>;
}

export interface StoredArtifactForDownload {
  id: string;
  storageRef: string;
  originalFilename: string;
  contentType: string;
  sizeBytes: number;
  checksum: string;
  tokenExpiresAt: string;
  tokenRevokedAt: string | null;
}

export interface RunFileArtifact {
  id: string;
  storageRef: string;
  originalFilename: string;
  contentType: string;
  sizeBytes: number;
  expiresAt: string | null;
}

export interface ArtifactRepository {
  recordArtifact(input: RecordArtifactInput): Promise<string>;
  createDownloadToken(input: {
    artifactId: string;
    tokenHash: string;
    expiresAt: string;
  }): Promise<string>;
  getArtifactByDownloadTokenHash(tokenHash: string): Promise<StoredArtifactForDownload | null>;
  listFileArtifactsByRun(runId: string): Promise<RunFileArtifact[]>;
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

export class PostgresArtifactRepository implements ArtifactRepository {
  constructor(private readonly pool: PoolLike) {}

  async recordArtifact(input: RecordArtifactInput): Promise<string> {
    const client = await this.pool.connect();
    try {
      const result = await client.query<{ id: string }>(
        `
        INSERT INTO public.enterprise_ai_artifact (
          session_id,
          run_id,
          artifact_type,
          storage_ref,
          content_preview,
          original_filename,
          content_type,
          size_bytes,
          checksum,
          expires_at,
          metadata
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
        RETURNING id
        `,
        [
          input.sessionId,
          input.runId,
          input.artifactType,
          input.storageRef,
          input.contentPreview,
          input.originalFilename ?? '',
          input.contentType ?? '',
          input.sizeBytes ?? 0,
          input.checksum ?? '',
          input.expiresAt ?? null,
          input.metadata ?? {},
        ],
      );
      const row = result.rows[0];
      if (!row) {
        throw new Error('Failed to record enterprise AI artifact');
      }
      return row.id;
    } finally {
      client.release();
    }
  }

  async createDownloadToken(input: {
    artifactId: string;
    tokenHash: string;
    expiresAt: string;
  }): Promise<string> {
    const client = await this.pool.connect();
    try {
      const result = await client.query<{ id: string }>(
        `
        INSERT INTO public.enterprise_ai_artifact_download_token (
          artifact_id,
          token_hash,
          expires_at
        )
        VALUES ($1, $2, $3)
        RETURNING id
        `,
        [input.artifactId, input.tokenHash, input.expiresAt],
      );
      const row = result.rows[0];
      if (!row) {
        throw new Error('Failed to create enterprise AI artifact download token');
      }
      return row.id;
    } finally {
      client.release();
    }
  }

  async getArtifactByDownloadTokenHash(
    tokenHash: string,
  ): Promise<StoredArtifactForDownload | null> {
    const client = await this.pool.connect();
    try {
      const result = await client.query<{
        id: string;
        storage_ref: string;
        original_filename: string;
        content_type: string;
        size_bytes: string | number;
        checksum: string;
        token_expires_at: string;
        token_revoked_at: string | null;
      }>(
        `
        SELECT
          a.id,
          a.storage_ref,
          a.original_filename,
          a.content_type,
          a.size_bytes,
          a.checksum,
          t.expires_at AS token_expires_at,
          t.revoked_at AS token_revoked_at
        FROM public.enterprise_ai_artifact_download_token t
        JOIN public.enterprise_ai_artifact a ON a.id = t.artifact_id
        WHERE t.token_hash = $1
        `,
        [tokenHash],
      );
      const row = result.rows[0];
      if (!row) {
        return null;
      }
      return {
        id: row.id,
        storageRef: row.storage_ref,
        originalFilename: row.original_filename,
        contentType: row.content_type,
        sizeBytes: Number(row.size_bytes) || 0,
        checksum: row.checksum,
        tokenExpiresAt: toIsoString(row.token_expires_at),
        tokenRevokedAt: row.token_revoked_at ? toIsoString(row.token_revoked_at) : null,
      };
    } finally {
      client.release();
    }
  }

  async listFileArtifactsByRun(runId: string): Promise<RunFileArtifact[]> {
    const client = await this.pool.connect();
    try {
      const result = await client.query<{
        id: string;
        storage_ref: string;
        original_filename: string;
        content_type: string;
        size_bytes: string | number;
        expires_at: string | null;
      }>(
        `
        SELECT id, storage_ref, original_filename, content_type, size_bytes, expires_at
        FROM public.enterprise_ai_artifact
        WHERE run_id = $1 AND artifact_type = 'file'
        ORDER BY created_at ASC
        `,
        [runId],
      );
      return result.rows.map((row) => ({
        id: row.id,
        storageRef: row.storage_ref,
        originalFilename: row.original_filename,
        contentType: row.content_type,
        sizeBytes: Number(row.size_bytes) || 0,
        expiresAt: row.expires_at ? toIsoString(row.expires_at) : null,
      }));
    } finally {
      client.release();
    }
  }
}

function toIsoString(value: string | Date): string {
  return value instanceof Date ? value.toISOString() : new Date(value).toISOString();
}
