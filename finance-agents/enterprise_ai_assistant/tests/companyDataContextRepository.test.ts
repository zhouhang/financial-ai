import { describe, expect, it } from 'vitest';

import { PostgresCompanyDataContextDataRepository } from '../src/context/companyDataContextDataRepository.js';

class FakeClient {
  queries: Array<{ sql: string; params?: unknown[] }> = [];

  async query<T = Record<string, unknown>>(sql: string, params?: unknown[]) {
    this.queries.push({ sql, params });
    if (sql.includes('FROM public.dataset_bindings')) {
      return {
        rows: [
          {
            data_source_id: 'source-1',
            resource_key: 'orders',
            used_by_recon_count: '1',
            used_by_proc_count: '0',
            used_by_generic_count: '0',
            used_by_execution_count: '2',
          },
        ] as T[],
      };
    }
    if (sql.includes('FROM public.data_source_datasets')) {
      return {
        rows: [
          {
            id: 'dataset-1',
            data_source_id: 'source-1',
            dataset_code: 'orders',
            dataset_name: '订单明细',
            resource_key: 'orders',
            business_domain: 'ecommerce',
            business_object_type: 'sold_orders',
            grain: 'order',
            publish_status: 'published',
            health_status: 'healthy',
            search_text: '订单 收入',
            schema_summary: { columns: [{ name: '订单编号', data_type: 'string' }] },
            meta: {
              semantic_profile: {
                business_name: '店铺订单',
                key_fields: ['订单编号'],
                field_label_map: { 订单编号: '订单编号' },
                fields: [
                  {
                    raw_name: '订单编号',
                    semantic_type: 'identifier',
                    business_role: 'identifier',
                    confidence: 0.9,
                    confirmed_by_user: true,
                  },
                ],
                low_confidence_fields: [],
              },
            },
            updated_at: '2026-07-03T04:00:00.000Z',
          },
        ] as T[],
      };
    }
    if (sql.includes('FROM public.dataset_collection_records')) {
      return { rows: [] as T[] };
    }
    if (sql.includes('FROM public.browser_collection_records')) {
      return {
        rows: [
          {
            dataset_id: 'dataset-1',
            row_count: '12',
            active_count: '12',
            biz_date_count: '2',
            min_biz_date: '2026-07-01',
            max_biz_date: '2026-07-02',
            data_cutoff: '2026-07-03T04:00:00.000Z',
          },
        ] as T[],
      };
    }
    if (sql.includes('FROM public.recon_period_rollup')) {
      return { rows: [{ updated_at: '2026-07-03T03:00:00.000Z' }] as T[] };
    }
    return { rows: [] as T[] };
  }

  release() {}
}

class FakePool {
  constructor(readonly client: FakeClient) {}

  async connect() {
    return this.client;
  }
}

describe('PostgresCompanyDataContextDataRepository', () => {
  it('loads active enabled published datasets and current-company scoped stats', async () => {
    const client = new FakeClient();
    const repository = new PostgresCompanyDataContextDataRepository(new FakePool(client) as never);

    const snapshot = await repository.loadSnapshot('company-1');

    expect(snapshot.datasets).toHaveLength(1);
    expect(snapshot.datasets[0].dataset_name).toBe('订单明细');
    expect(snapshot.datasets[0].resource_key).toBe('orders');
    expect(snapshot.browserStatsByDatasetId.get('dataset-1')?.row_count).toBe('12');
    expect(snapshot.bindingUsage[0].used_by_execution_count).toBe('2');
    expect(client.queries[0].sql).toContain('publish_status = $2');
    expect(client.queries[0].params).toEqual(['company-1', 'published']);
    expect(client.queries.some((entry) => entry.sql.includes('dataset_id = ANY($2::uuid[])'))).toBe(
      true,
    );
  });

  it('skips collection stats, usage, and rollup queries when includeStats is false', async () => {
    const client = new FakeClient();
    const repository = new PostgresCompanyDataContextDataRepository(new FakePool(client) as never);

    const snapshot = await repository.loadSnapshot('company-1', { includeStats: false });

    expect(snapshot.datasets).toHaveLength(1);
    expect(snapshot.datasetStatsByDatasetId.size).toBe(0);
    expect(snapshot.browserStatsByDatasetId.size).toBe(0);
    expect(snapshot.bindingUsage).toEqual([]);
    expect(client.queries).toHaveLength(1);
    expect(client.queries[0].sql).not.toContain('dataset_collection_records');
    expect(client.queries[0].sql).not.toContain('browser_collection_records');
  });
});
