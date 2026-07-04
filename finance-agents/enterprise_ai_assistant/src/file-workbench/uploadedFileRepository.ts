import type { UploadedFileManifestEntry } from './types.js';

export interface UploadedFileRepository {
  recordUploadedFile(input: {
    sessionId: string;
    companyId: string;
    ownerUserId: string;
    file: UploadedFileManifestEntry;
  }): Promise<string>;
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

export class PostgresUploadedFileRepository implements UploadedFileRepository {
  constructor(private readonly pool: PoolLike) {}

  async recordUploadedFile(input: {
    sessionId: string;
    companyId: string;
    ownerUserId: string;
    file: UploadedFileManifestEntry;
  }): Promise<string> {
    const client = await this.pool.connect();
    try {
      const result = await client.query<{ id: string }>(
        `
        INSERT INTO public.enterprise_ai_uploaded_file (
          session_id,
          company_id,
          owner_user_id,
          original_filename,
          safe_filename,
          content_type,
          size_bytes,
          checksum,
          storage_ref,
          role_hint,
          manifest
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
        RETURNING id
        `,
        [
          input.sessionId,
          input.companyId,
          input.ownerUserId || null,
          input.file.originalFilename,
          input.file.safeFilename,
          input.file.contentType,
          input.file.sizeBytes,
          input.file.checksum,
          input.file.sourceLogicalPath || input.file.relativePath,
          input.file.roleHint,
          input.file,
        ],
      );
      return result.rows[0]?.id || '';
    } finally {
      client.release();
    }
  }
}
