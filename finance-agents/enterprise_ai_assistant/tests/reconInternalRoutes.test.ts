import request from 'supertest';
import { describe, expect, it } from 'vitest';

import { createInternalServer, type InternalServerDeps } from '../src/internalServer.js';
import type { ReconDataAgentClient } from '../src/capabilities/reconciliation/dataAgentClient.js';

function makeDeps(client: ReconDataAgentClient): InternalServerDeps {
  return {
    verifySessionToken: async (input: { sessionId: string; token: string }) =>
      input.sessionId === 'session-1' && input.token === 'good-token'
        ? { id: 'session-1', companyId: 'company-1', workDir: '/tmp/session-1' }
        : null,
    queryGateway: {
      async runReadonlyQuery(): Promise<never> {
        throw new Error('not used');
      },
    },
    reconciliation: client,
  };
}

describe('internal reconciliation routes', () => {
  it('forwards a company-scoped runScheme request for a valid session token', async () => {
    const runSchemeCalls: unknown[] = [];
    const client: ReconDataAgentClient = {
      async listSchemes() {
        return { success: true, schemes: [] };
      },
      async checkReadiness() {
        return { success: true };
      },
      async runScheme(input) {
        runSchemeCalls.push(input);
        return { success: true, status: 'running', run_id: 'data-agent-run-1' };
      },
      async getRun() {
        return { success: true, run: { id: 'run-1' } };
      },
    };
    const app = createInternalServer(makeDeps(client));

    const response = await request(app)
      .post('/internal/capabilities/recon/run-scheme')
      .set('authorization', 'Bearer good-token')
      .send({
        session_id: 'session-1',
        scheme_code: 'WAN_YOU_ORDER_LEDGER',
        date_range: {
          start: '2026-06-01',
          end_exclusive: '2026-07-01',
        },
        run_id: 'enterprise-run-1',
        question: '核对万游六月订单和收支',
      });

    expect(response.status).toBe(200);
    expect(response.body).toEqual({
      success: true,
      result: { success: true, status: 'running', run_id: 'data-agent-run-1' },
    });
    expect(runSchemeCalls).toEqual([
      {
        companyId: 'company-1',
        schemeCode: 'WAN_YOU_ORDER_LEDGER',
        dateRange: {
          start: '2026-06-01',
          endExclusive: '2026-07-01',
        },
        runContext: {
          source: 'enterprise_ai_chat',
          skip_collection: true,
          collection_policy: 'skip',
          question: '核对万游六月订单和收支',
          enterprise_ai_session_id: 'session-1',
          enterprise_ai_run_id: 'enterprise-run-1',
        },
      },
    ]);
  });

  it('adds a safe business message for incomplete reconciliation data', async () => {
    const client: ReconDataAgentClient = {
      async listSchemes() {
        return { success: true, schemes: [] };
      },
      async checkReadiness() {
        return { success: true };
      },
      async runScheme() {
        return {
          success: false,
          status: 'data_incomplete',
          scheme_name: '万游订单-账面对账',
          date_range: {
            start: '2026-06-10',
            end_exclusive: '2026-06-11',
          },
          readiness: {
            sides: [
              {
                side: 'orders',
                display_name: '订单明细',
                missing_dates: ['2026-06-10'],
              },
              {
                side: 'bills',
                display_name: '账单明细',
                missing_dates: ['2026-06-10'],
              },
            ],
          },
        };
      },
      async getRun() {
        return { success: true, run: { id: 'run-1' } };
      },
    };
    const app = createInternalServer(makeDeps(client));

    const response = await request(app)
      .post('/internal/capabilities/recon/run-scheme')
      .set('authorization', 'Bearer good-token')
      .send({
        session_id: 'session-1',
        scheme_code: 'WAN_YOU_ORDER_LEDGER',
        date_range: {
          start: '2026-06-10',
          end_exclusive: '2026-06-11',
        },
        run_id: 'enterprise-run-1',
      });

    expect(response.status).toBe(200);
    expect(response.body.result.business_message).toContain('最终答案：');
    expect(response.body.result.business_message).toContain('订单');
    expect(response.body.result.business_message).toContain('账单');
    expect(response.body.result.business_message).toContain('2026-06-10 至 2026-06-10');
    expect(response.body.result.business_message).not.toContain('自动采集');
    expect(response.body.result.business_message).not.toContain('队列');
  });

  it('does not present a successful readiness check as a completed reconciliation', async () => {
    const client: ReconDataAgentClient = {
      async listSchemes() {
        return { success: true, schemes: [] };
      },
      async checkReadiness() {
        return {
          success: true,
          ready: true,
          scheme_name: '万游订单-账面对账',
          date_range: {
            start: '2026-06-10',
            end_exclusive: '2026-06-11',
          },
          sides: [],
        };
      },
      async runScheme() {
        throw new Error('not used');
      },
      async getRun() {
        return { success: true, run: { id: 'run-1' } };
      },
    };
    const app = createInternalServer(makeDeps(client));

    const response = await request(app)
      .post('/internal/capabilities/recon/check-readiness')
      .set('authorization', 'Bearer good-token')
      .send({
        session_id: 'session-1',
        scheme_code: 'WAN_YOU_ORDER_LEDGER',
        date_range: {
          start: '2026-06-10',
          end_exclusive: '2026-06-11',
        },
      });

    expect(response.status).toBe(200);
    expect(response.body.result.business_message).toBeUndefined();
  });

  it('uses persisted run anomaly_count when formatting completed reconciliation results', async () => {
    const client: ReconDataAgentClient = {
      async listSchemes() {
        return { success: true, schemes: [] };
      },
      async checkReadiness() {
        return { success: true };
      },
      async runScheme() {
        return {
          success: true,
          status: 'completed',
          scheme_name: '万游订单-账面对账',
          date_range: {
            start: '2026-06-10',
            end_exclusive: '2026-06-11',
          },
          runs: [
            {
              success: true,
              run: { id: 'run-1', anomaly_count: 3 },
              summary: {
                matched_with_diff: 9,
                source_only: 9,
                target_only: 0,
              },
            },
          ],
        };
      },
      async getRun() {
        return { success: true, run: { id: 'run-1' } };
      },
    };
    const app = createInternalServer(makeDeps(client));

    const response = await request(app)
      .post('/internal/capabilities/recon/run-scheme')
      .set('authorization', 'Bearer good-token')
      .send({
        session_id: 'session-1',
        scheme_code: 'WAN_YOU_ORDER_LEDGER',
        date_range: {
          start: '2026-06-10',
          end_exclusive: '2026-06-11',
        },
        run_id: 'enterprise-run-1',
      });

    expect(response.status).toBe(200);
    expect(response.body.result.business_message).toContain('异常笔数：3');
    expect(response.body.result.business_message).toContain('请复核差异明细');
    expect(response.body.result.business_message).not.toContain('无需处理差异');
  });

  it('derives anomaly count from standard summary fields when run count is absent', async () => {
    const client: ReconDataAgentClient = {
      async listSchemes() {
        return { success: true, schemes: [] };
      },
      async checkReadiness() {
        return { success: true };
      },
      async runScheme() {
        return {
          success: true,
          status: 'completed',
          scheme_name: '万游订单-账面对账',
          date_range: {
            start: '2026-06-10',
            end_exclusive: '2026-06-11',
          },
          runs: [
            {
              success: true,
              run: { id: 'run-1' },
              summary: {
                matched_with_diff: 2,
                source_only: 1,
                target_only: 4,
              },
            },
          ],
        };
      },
      async getRun() {
        return { success: true, run: { id: 'run-1' } };
      },
    };
    const app = createInternalServer(makeDeps(client));

    const response = await request(app)
      .post('/internal/capabilities/recon/run-scheme')
      .set('authorization', 'Bearer good-token')
      .send({
        session_id: 'session-1',
        scheme_code: 'WAN_YOU_ORDER_LEDGER',
        date_range: {
          start: '2026-06-10',
          end_exclusive: '2026-06-11',
        },
        run_id: 'enterprise-run-1',
      });

    expect(response.status).toBe(200);
    expect(response.body.result.business_message).toContain('异常笔数：7');
  });

  it('rejects reconciliation requests with an invalid session token', async () => {
    const client: ReconDataAgentClient = {
      async listSchemes() {
        throw new Error('should not call client');
      },
      async checkReadiness() {
        throw new Error('should not call client');
      },
      async runScheme() {
        throw new Error('should not call client');
      },
      async getRun() {
        throw new Error('should not call client');
      },
    };
    const app = createInternalServer(makeDeps(client));

    const response = await request(app)
      .get('/internal/capabilities/recon/schemes?session_id=session-1')
      .set('authorization', 'Bearer bad-token');

    expect(response.status).toBe(401);
    expect(response.body).toMatchObject({ success: false });
  });

  it('rejects invalid date ranges before calling the reconciliation client', async () => {
    const checkReadinessCalls: unknown[] = [];
    const client: ReconDataAgentClient = {
      async listSchemes() {
        throw new Error('should not call client');
      },
      async checkReadiness(input) {
        checkReadinessCalls.push(input);
        return { success: true };
      },
      async runScheme() {
        throw new Error('should not call client');
      },
      async getRun() {
        throw new Error('should not call client');
      },
    };
    const app = createInternalServer(makeDeps(client));

    const response = await request(app)
      .post('/internal/capabilities/recon/check-readiness')
      .set('authorization', 'Bearer good-token')
      .send({
        session_id: 'session-1',
        scheme_code: 'WAN_YOU_ORDER_LEDGER',
        date_range: {
          start: '2026/06/01',
          end_exclusive: '2026-07-01',
        },
      });

    expect(response.status).toBe(400);
    expect(response.body).toMatchObject({ success: false });
    expect(checkReadinessCalls).toEqual([]);
  });

  it('rejects non-calendar dates before calling the reconciliation client', async () => {
    const checkReadinessCalls: unknown[] = [];
    const client: ReconDataAgentClient = {
      async listSchemes() {
        throw new Error('should not call client');
      },
      async checkReadiness(input) {
        checkReadinessCalls.push(input);
        return { success: true };
      },
      async runScheme() {
        throw new Error('should not call client');
      },
      async getRun() {
        throw new Error('should not call client');
      },
    };
    const app = createInternalServer(makeDeps(client));

    const response = await request(app)
      .post('/internal/capabilities/recon/check-readiness')
      .set('authorization', 'Bearer good-token')
      .send({
        session_id: 'session-1',
        scheme_code: 'WAN_YOU_ORDER_LEDGER',
        date_range: {
          start: '2026-02-30',
          end_exclusive: '2026-03-01',
        },
      });

    expect(response.status).toBe(400);
    expect(response.body).toMatchObject({ success: false });
    expect(checkReadinessCalls).toEqual([]);
  });

  it('rejects reversed date ranges before calling the reconciliation client', async () => {
    const checkReadinessCalls: unknown[] = [];
    const client: ReconDataAgentClient = {
      async listSchemes() {
        throw new Error('should not call client');
      },
      async checkReadiness(input) {
        checkReadinessCalls.push(input);
        return { success: true };
      },
      async runScheme() {
        throw new Error('should not call client');
      },
      async getRun() {
        throw new Error('should not call client');
      },
    };
    const app = createInternalServer(makeDeps(client));

    const response = await request(app)
      .post('/internal/capabilities/recon/check-readiness')
      .set('authorization', 'Bearer good-token')
      .send({
        session_id: 'session-1',
        scheme_code: 'WAN_YOU_ORDER_LEDGER',
        date_range: {
          start: '2026-07-01',
          end_exclusive: '2026-06-01',
        },
      });

    expect(response.status).toBe(400);
    expect(response.body).toMatchObject({ success: false });
    expect(checkReadinessCalls).toEqual([]);
  });
});
