import type { PoolConfig } from 'pg';

export interface ReadinessCheck {
  name: string;
  ok: boolean;
  detail?: string;
}

export interface ReadinessReport {
  ready: boolean;
  checks: ReadinessCheck[];
}

export interface ReadinessConfig {
  runtime: string;
  apiKey: string;
  companyContextSecret: string;
  database: PoolConfig;
  persistenceDatabase: PoolConfig;
}

interface QueryResult<T> {
  rows: T[];
}

interface PoolLike {
  query<T = Record<string, unknown>>(sql: string, params?: unknown[]): Promise<QueryResult<T>>;
}

export async function runReadinessChecks(input: {
  config: ReadinessConfig;
  persistencePool?: PoolLike | null;
  queryPool?: PoolLike | null;
}): Promise<ReadinessReport> {
  const checks: ReadinessCheck[] = [];

  checks.push({
    name: 'api_key',
    ok: input.config.runtime === 'mock' || Boolean(input.config.apiKey),
    detail: input.config.runtime === 'mock' ? 'mock runtime' : undefined,
  });
  checks.push({
    name: 'company_context_secret',
    ok: input.config.runtime === 'mock' || Boolean(input.config.companyContextSecret),
    detail: input.config.runtime === 'mock' ? 'mock runtime' : undefined,
  });
  checks.push({
    name: 'persistence_database_config',
    ok: hasDatabaseConfig(input.config.persistenceDatabase) || input.config.runtime === 'mock',
  });
  checks.push({
    name: 'readonly_database_config',
    ok: hasDatabaseConfig(input.config.database) || input.config.runtime === 'mock',
  });

  if (input.persistencePool) {
    checks.push(await checkPersistenceSchema(input.persistencePool));
  }
  if (input.queryPool) {
    checks.push(await checkReadonlyDatabase(input.queryPool));
  }

  return {
    ready: checks.every((check) => check.ok),
    checks,
  };
}

async function checkPersistenceSchema(pool: PoolLike): Promise<ReadinessCheck> {
  // The context pack cache table is required, not optional: when it is missing
  // the service still answers (cold buildPack), but it can never persist the
  // pack, so it re-runs the expensive stats refresh forever on the backoff
  // cadence. Fail readiness loudly here so a missing migration 050 surfaces at
  // deploy time instead of silently degrading the DB.
  try {
    const result = await pool.query<{ table_name: string }>(
      `SELECT t.table_name
       FROM (VALUES
         ('public.enterprise_ai_session'),
         ('public.enterprise_ai_context_packs')
       ) AS t(table_name)
       WHERE to_regclass(t.table_name) IS NULL`,
    );
    const missing = result.rows.map((row) => row.table_name);
    return {
      name: 'persistence_schema',
      ok: missing.length === 0,
      detail: missing.length === 0 ? undefined : `missing tables: ${missing.join(', ')}`,
    };
  } catch (error) {
    return failedCheck('persistence_schema', error);
  }
}

async function checkReadonlyDatabase(pool: PoolLike): Promise<ReadinessCheck> {
  try {
    const result = await pool.query<{
      current_user: string;
      can_read_enterprise_views: boolean;
      can_read_public_company: boolean;
    }>(`
      SELECT
        current_user,
        has_table_privilege(current_user, 'enterprise_ai.recon_period_rollup', 'SELECT') AS can_read_enterprise_views,
        has_table_privilege(current_user, 'public.company', 'SELECT') AS can_read_public_company
    `);
    const row = result.rows[0];
    const role = row?.current_user || '';
    const canReadEnterpriseViews = Boolean(row?.can_read_enterprise_views);
    const canReadPublicCompany = Boolean(row?.can_read_public_company);
    const isExpectedRole = role === 'enterprise_ai_ro';
    return {
      name: 'readonly_database_boundary',
      ok: isExpectedRole && canReadEnterpriseViews && !canReadPublicCompany,
      detail: [
        `role=${role || 'unknown'}`,
        `enterprise_views=${canReadEnterpriseViews ? 'select' : 'no_select'}`,
        `public_company=${canReadPublicCompany ? 'select' : 'no_select'}`,
      ].join(', '),
    };
  } catch (error) {
    return failedCheck('readonly_database_boundary', error);
  }
}

function failedCheck(name: string, error: unknown): ReadinessCheck {
  return {
    name,
    ok: false,
    detail: error instanceof Error ? error.message : String(error),
  };
}

function hasDatabaseConfig(config: PoolConfig): boolean {
  return Boolean(config.connectionString || config.host);
}
