export interface StorageObjectRecord {
  logicalPath: string;
  companyId: string;
  storageProvider: string;
  storageBucket: string;
  storageKey: string;
  storageUri: string;
  localPath: string;
  originalFilename: string;
  contentType: string;
  sizeBytes: number;
  checksum: string;
}

export interface StorageObjectRepository {
  getByLogicalPath(logicalPath: string): Promise<StorageObjectRecord | null>;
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

interface StorageObjectRow {
  logical_path: string;
  company_id: string | null;
  storage_provider: string;
  storage_bucket: string;
  storage_key: string;
  storage_uri: string;
  local_path: string;
  original_filename: string;
  content_type: string;
  size_bytes: string | number;
  checksum: string;
}

export class PostgresStorageObjectRepository implements StorageObjectRepository {
  constructor(private readonly pool: PoolLike) {}

  async getByLogicalPath(logicalPath: string): Promise<StorageObjectRecord | null> {
    const client = await this.pool.connect();
    try {
      const result = await client.query<StorageObjectRow>(
        `
        SELECT
          logical_path,
          company_id,
          storage_provider,
          storage_bucket,
          storage_key,
          storage_uri,
          local_path,
          original_filename,
          content_type,
          size_bytes,
          checksum
        FROM public.storage_objects
        WHERE logical_path = $1
        `,
        [logicalPath],
      );
      const row = result.rows[0];
      return row ? mapStorageObjectRow(row) : null;
    } finally {
      client.release();
    }
  }
}

function mapStorageObjectRow(row: StorageObjectRow): StorageObjectRecord {
  return {
    logicalPath: row.logical_path,
    companyId: row.company_id || '',
    storageProvider: row.storage_provider || '',
    storageBucket: row.storage_bucket || '',
    storageKey: row.storage_key || '',
    storageUri: row.storage_uri || '',
    localPath: row.local_path || '',
    originalFilename: row.original_filename || '',
    contentType: row.content_type || '',
    sizeBytes: Number(row.size_bytes || 0),
    checksum: row.checksum || '',
  };
}
