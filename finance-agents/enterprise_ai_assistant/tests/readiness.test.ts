import { describe, expect, it } from 'vitest';

import { runReadinessChecks } from '../src/readiness.js';

class FakePool {
  constructor(private readonly handler: (sql: string) => unknown[]) {}

  async query(sql: string) {
    return { rows: this.handler(sql) };
  }
}

const readyConfig = {
  runtime: 'claude',
  apiKey: 'key',
  companyContextSecret: 'secret',
  database: { connectionString: 'postgresql://enterprise_ai_ro:pw@localhost:5432/tally' },
  persistenceDatabase: { connectionString: 'postgresql://tally_user:pw@localhost:5432/tally' },
};

describe('runReadinessChecks', () => {
  it('passes when persistence schema exists and readonly role boundary is active', async () => {
    const persistencePool = new FakePool(() => [{ exists: true }]);
    const queryPool = new FakePool(() => [
      {
        current_user: 'enterprise_ai_ro',
        can_read_enterprise_views: true,
        can_read_public_company: false,
      },
    ]);

    const report = await runReadinessChecks({
      config: readyConfig,
      persistencePool,
      queryPool,
    });

    expect(report.ready).toBe(true);
    expect(report.checks.every((check) => check.ok)).toBe(true);
  });

  it('fails readiness when readonly connection uses a privileged role', async () => {
    const persistencePool = new FakePool(() => [{ exists: true }]);
    const queryPool = new FakePool(() => [
      {
        current_user: 'tally_user',
        can_read_enterprise_views: true,
        can_read_public_company: true,
      },
    ]);

    const report = await runReadinessChecks({
      config: readyConfig,
      persistencePool,
      queryPool,
    });

    expect(report.ready).toBe(false);
    expect(report.checks).toContainEqual({
      name: 'readonly_database_boundary',
      ok: false,
      detail: 'role=tally_user, enterprise_views=select, public_company=select',
    });
  });

  it('allows mock runtime without database pools', async () => {
    const report = await runReadinessChecks({
      config: {
        ...readyConfig,
        runtime: 'mock',
        apiKey: '',
        companyContextSecret: '',
        database: {},
        persistenceDatabase: {},
      },
    });

    expect(report.ready).toBe(true);
  });
});
