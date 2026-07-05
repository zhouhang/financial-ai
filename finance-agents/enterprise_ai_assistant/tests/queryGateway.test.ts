import { describe, expect, it } from 'vitest';
import { createHmac } from 'node:crypto';

import { QueryGatewayError, ReadonlyQueryGateway } from '../src/db/queryGateway.js';

class FakeClient {
  queries: Array<{ sql: string; params?: unknown[] }> = [];

  constructor(private readonly resultRows: Record<string, unknown>[] = []) {}

  async query<T = Record<string, unknown>>(sql: string, params?: unknown[]) {
    this.queries.push({ sql, params });
    if (sql.includes('enterprise_ai_query_result')) {
      return {
        fields: Object.keys(this.resultRows[0] ?? {}).map((name) => ({ name })),
        rows: this.resultRows as T[],
        rowCount: this.resultRows.length,
      };
    }
    return { rows: [] as T[], fields: [], rowCount: 0 };
  }

  release() {}
}

class FakePool {
  constructor(private readonly client: FakeClient) {}

  async connect() {
    return this.client;
  }
}

function createGateway(client: FakeClient, maxResultRows = 2) {
  return new ReadonlyQueryGateway(new FakePool(client), {
    statementTimeoutMs: 60000,
    maxResultRows,
    companyContextSecret: 'company-context-secret',
  });
}

describe('ReadonlyQueryGateway', () => {
  it('sets signed company context and enterprise search path before querying', async () => {
    const client = new FakeClient([{ total: '100' }]);
    const gateway = createGateway(client);

    const result = await gateway.runReadonlyQuery({
      companyId: '11111111-1111-1111-1111-111111111111',
      sql: 'SELECT * FROM recon_period_rollup',
    });

    expect(result.rows).toEqual([{ total: '100' }]);
    expect(client.queries.map((entry) => entry.sql).slice(0, 5)).toEqual([
      'BEGIN READ ONLY',
      "SET LOCAL statement_timeout = '60000ms'",
      "SELECT set_config('app.company_id', $1, true)",
      "SELECT set_config('app.company_id_sig', $1, true)",
      'SET LOCAL search_path = enterprise_ai',
    ]);
    expect(client.queries[5].sql).toContain('SELECT * FROM (');
    expect(client.queries[5].sql).toContain('SELECT * FROM recon_period_rollup');
    expect(client.queries[5].sql).toContain('enterprise_ai_query_result LIMIT 3');
    expect(client.queries[6].sql).toBe('COMMIT');
    expect(client.queries[2].params).toEqual(['11111111-1111-1111-1111-111111111111']);
    expect(client.queries[3].params).toEqual([
      createHmac('sha256', 'company-context-secret')
        .update('11111111-1111-1111-1111-111111111111')
        .digest('hex'),
    ]);
  });

  it('honors a shorter caller-supplied statement timeout so abandoned queries release the connection', async () => {
    const client = new FakeClient([{ total: '1' }]);
    const gateway = createGateway(client);

    await gateway.runReadonlyQuery({
      companyId: '11111111-1111-1111-1111-111111111111',
      sql: 'SELECT * FROM recon_period_rollup',
      statementTimeoutMs: 3000,
    });

    expect(client.queries[1].sql).toBe("SET LOCAL statement_timeout = '3000ms'");
  });

  it('caps a caller-supplied statement timeout to the configured maximum', async () => {
    const client = new FakeClient([{ total: '1' }]);
    const gateway = createGateway(client);

    await gateway.runReadonlyQuery({
      companyId: '11111111-1111-1111-1111-111111111111',
      sql: 'SELECT * FROM recon_period_rollup',
      statementTimeoutMs: 999_000,
    });

    expect(client.queries[1].sql).toBe("SET LOCAL statement_timeout = '60000ms'");
  });

  it('rejects explicit public schema references', async () => {
    const gateway = createGateway(new FakeClient());

    await expect(
      gateway.runReadonlyQuery({
        companyId: 'company-1',
        sql: 'SELECT * FROM public.company',
      }),
    ).rejects.toThrow(QueryGatewayError);
  });

  it('rejects write statements', async () => {
    const gateway = createGateway(new FakeClient());

    await expect(
      gateway.runReadonlyQuery({
        companyId: 'company-1',
        sql: 'DELETE FROM enterprise_ai.recon_period_rollup',
      }),
    ).rejects.toThrow(/Only SELECT/);
  });

  it('rejects multiple statements', async () => {
    const gateway = createGateway(new FakeClient());

    await expect(
      gateway.runReadonlyQuery({
        companyId: 'company-1',
        sql: 'SELECT 1; SELECT 2',
      }),
    ).rejects.toThrow(/single SELECT/);
  });

  it('rejects unknown unqualified relations instead of resolving public tables', async () => {
    const gateway = createGateway(new FakeClient());

    await expect(
      gateway.runReadonlyQuery({
        companyId: 'company-1',
        sql: 'SELECT * FROM company',
      }),
    ).rejects.toThrow(/not allowlisted/);
  });

  it('rejects set_config and current_setting calls in agent SQL', async () => {
    const gateway = createGateway(new FakeClient());

    await expect(
      gateway.runReadonlyQuery({
        companyId: 'company-1',
        sql: "SELECT set_config('app.company_id','other-company',true)",
      }),
    ).rejects.toThrow(/function/);

    await expect(
      gateway.runReadonlyQuery({
        companyId: 'company-1',
        sql: "SELECT current_setting('app.company_id')",
      }),
    ).rejects.toThrow(/function/);

    await expect(
      gateway.runReadonlyQuery({
        companyId: 'company-1',
        sql: "SELECT pg_catalog.current_setting('app.company_id')",
      }),
    ).rejects.toThrow(/Schema pg_catalog/);
  });

  it('does not reject safe words inside identifiers', async () => {
    const client = new FakeClient([{ id: 'row-1', updated_at: '2026-07-02' }]);
    const gateway = createGateway(client);

    const result = await gateway.runReadonlyQuery({
      companyId: 'company-1',
      sql: 'SELECT * FROM enterprise_ai.recon_period_rollup WHERE updated_at IS NOT NULL',
    });

    expect(result.rowCount).toBe(1);
  });

  it('allows numeric aggregation from JSONB payload string fields', async () => {
    const client = new FakeClient([{ total: '100.50' }]);
    const gateway = createGateway(client);

    const result = await gateway.runReadonlyQuery({
      companyId: 'company-1',
      sql: "SELECT sum((payload->>'订单实际金额（元）')::numeric) AS total FROM enterprise_ai.dataset_collection_records",
    });

    expect(result.rows).toEqual([{ total: '100.50' }]);
  });

  it('allows regexp_replace numeric cleaning guarded by a numeric regex', async () => {
    const client = new FakeClient([{ total: '100.50' }]);
    const gateway = createGateway(client);

    const result = await gateway.runReadonlyQuery({
      companyId: 'company-1',
      sql: `
        WITH cleaned_rows AS (
          SELECT regexp_replace(payload->>'收入', '[^0-9.-]', '', 'g') AS cleaned
          FROM enterprise_ai.dataset_collection_records
        )
        SELECT
          sum(
            CASE
              WHEN cleaned ~ '^-?\\d+(\\.\\d+)?$' THEN cleaned::numeric
              ELSE 0
            END
          ) AS total
        FROM cleaned_rows
      `,
    });

    expect(result.rows).toEqual([{ total: '100.50' }]);
  });

  it('allows WITH queries when CTEs read allowlisted views', async () => {
    const client = new FakeClient([{ total: '100' }]);
    const gateway = createGateway(client);

    const result = await gateway.runReadonlyQuery({
      companyId: 'company-1',
      sql: `
        WITH monthly AS (
          SELECT receivable_amount_total
          FROM enterprise_ai.recon_period_rollup
        )
        SELECT sum(receivable_amount_total) AS total FROM monthly
      `,
    });

    expect(result.rows).toEqual([{ total: '100' }]);
  });

  it('allows aliases for allowlisted relations and CTEs', async () => {
    const client = new FakeClient([{ shop: '旗舰店', total: '100' }]);
    const gateway = createGateway(client);

    const result = await gateway.runReadonlyQuery({
      companyId: 'company-1',
      sql: `
        WITH d AS (
          SELECT bcr.shop_name, bcr.payload
          FROM enterprise_ai.browser_collection_records bcr
        )
        SELECT d.shop_name AS shop, sum((d.payload->>'收入')::numeric) AS total
        FROM d
        GROUP BY d.shop_name
      `,
    });

    expect(result.rows).toEqual([{ shop: '旗舰店', total: '100' }]);
  });

  it('reduces requested max rows to the configured cap and marks capped results truncated', async () => {
    const client = new FakeClient([{ id: 1 }, { id: 2 }, { id: 3 }]);
    const gateway = createGateway(client, 2);

    const result = await gateway.runReadonlyQuery({
      companyId: 'company-1',
      sql: 'SELECT * FROM enterprise_ai.recon_period_rollup',
      maxRows: 99,
    });

    expect(client.queries[5].sql).toContain('LIMIT 3');
    expect(result.rows).toEqual([{ id: 1 }, { id: 2 }]);
    expect(result.rowCount).toBe(2);
    expect(result.truncated).toBe(true);
  });
});
