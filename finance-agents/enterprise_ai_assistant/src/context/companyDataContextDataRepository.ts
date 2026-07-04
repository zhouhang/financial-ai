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

export interface DatasetRow {
  id: string;
  data_source_id: string;
  resource_key: string;
  dataset_code: string;
  dataset_name: string;
  business_domain: string;
  business_object_type: string;
  grain: string;
  publish_status: string;
  health_status: string;
  search_text: string;
  schema_summary: Record<string, unknown>;
  meta: Record<string, unknown>;
  updated_at?: string;
}

export interface CollectionStatsRow {
  dataset_id: string;
  row_count: string;
  active_count: string;
  biz_date_count: string;
  min_biz_date: string | null;
  max_biz_date: string | null;
  data_cutoff: string | null;
}

export interface BindingUsageRow {
  data_source_id: string;
  resource_key: string;
  used_by_recon_count: string;
  used_by_proc_count: string;
  used_by_generic_count: string;
  used_by_execution_count: string;
}

export interface CompanyDataContextSnapshot {
  datasets: DatasetRow[];
  datasetStatsByDatasetId: Map<string, CollectionStatsRow>;
  browserStatsByDatasetId: Map<string, CollectionStatsRow>;
  bindingUsage: BindingUsageRow[];
  rollupUpdatedAt: string;
}

export class PostgresCompanyDataContextDataRepository {
  constructor(private readonly pool: PoolLike) {}

  async loadSnapshot(
    companyId: string,
    options: { includeStats?: boolean } = {},
  ): Promise<CompanyDataContextSnapshot> {
    const client = await this.pool.connect();
    try {
      const datasets = await client.query<DatasetRow>(
        `
        SELECT
          id::text,
          data_source_id::text,
          resource_key,
          dataset_code,
          dataset_name,
          business_domain,
          business_object_type,
          grain,
          publish_status,
          health_status,
          search_text,
          schema_summary,
          meta,
          updated_at::text
        FROM public.data_source_datasets
        WHERE company_id = $1
          AND publish_status = $2
          AND status = 'active'
          AND is_enabled = true
        ORDER BY usage_count DESC, last_used_at DESC NULLS LAST, updated_at DESC NULLS LAST, dataset_name ASC
        LIMIT 200
        `,
        [companyId, 'published'],
      );

      const datasetIds = datasets.rows.map((row) => row.id).filter(Boolean);
      if (options.includeStats === false || datasetIds.length === 0) {
        return {
          datasets: datasets.rows,
          datasetStatsByDatasetId: new Map(),
          browserStatsByDatasetId: new Map(),
          bindingUsage: [],
          rollupUpdatedAt: '',
        };
      }

      const datasetStats = await client.query<CollectionStatsRow>(
        `
        SELECT
          dataset_id::text,
          COUNT(*)::text AS row_count,
          COUNT(*) FILTER (WHERE record_status = 'active')::text AS active_count,
          COUNT(DISTINCT biz_date)::text AS biz_date_count,
          MIN(biz_date)::text AS min_biz_date,
          MAX(biz_date)::text AS max_biz_date,
          MAX(latest_seen_at)::text AS data_cutoff
        FROM public.dataset_collection_records
        WHERE company_id = $1
          AND dataset_id = ANY($2::uuid[])
        GROUP BY dataset_id
        `,
        [companyId, datasetIds],
      );

      const browserStats = await client.query<CollectionStatsRow>(
        `
        SELECT
          dataset_id::text,
          COUNT(*)::text AS row_count,
          COUNT(*) FILTER (WHERE record_status = 'active')::text AS active_count,
          COUNT(DISTINCT biz_date)::text AS biz_date_count,
          MIN(biz_date)::text AS min_biz_date,
          MAX(biz_date)::text AS max_biz_date,
          MAX(COALESCE(captured_at, latest_seen_at))::text AS data_cutoff
        FROM public.browser_collection_records
        WHERE company_id = $1
          AND dataset_id = ANY($2::uuid[])
          AND record_status <> 'deleted'
        GROUP BY dataset_id
        `,
        [companyId, datasetIds],
      );

      const bindingUsage = await client.query<BindingUsageRow>(
        `
        SELECT
          data_source_id::text,
          resource_key,
          COUNT(*) FILTER (WHERE binding_scope IN ('recon', 'recon_scheme', 'recon_task') AND status = 'active')::text AS used_by_recon_count,
          COUNT(*) FILTER (WHERE binding_scope = 'proc' AND status = 'active')::text AS used_by_proc_count,
          COUNT(*) FILTER (WHERE binding_scope = 'generic' AND status = 'active')::text AS used_by_generic_count,
          COUNT(*) FILTER (WHERE binding_scope IN ('execution_scheme', 'execution_run_plan') AND status = 'active')::text AS used_by_execution_count
        FROM public.dataset_bindings
        WHERE company_id = $1
          AND data_source_id IN (
            SELECT DISTINCT data_source_id
            FROM public.data_source_datasets
            WHERE company_id = $1
              AND id = ANY($2::uuid[])
          )
        GROUP BY data_source_id, resource_key
        `,
        [companyId, datasetIds],
      );

      const rollup = await client.query<{ updated_at: string }>(
        `
        SELECT MAX(updated_at)::text AS updated_at
        FROM public.recon_period_rollup
        WHERE company_id = $1
        `,
        [companyId],
      );

      return {
        datasets: datasets.rows,
        datasetStatsByDatasetId: mapByDatasetId(datasetStats.rows),
        browserStatsByDatasetId: mapByDatasetId(browserStats.rows),
        bindingUsage: bindingUsage.rows,
        rollupUpdatedAt: rollup.rows[0]?.updated_at || '',
      };
    } finally {
      client.release();
    }
  }
}

function mapByDatasetId(rows: CollectionStatsRow[]): Map<string, CollectionStatsRow> {
  return new Map(rows.filter((row) => row.dataset_id).map((row) => [row.dataset_id, row]));
}
