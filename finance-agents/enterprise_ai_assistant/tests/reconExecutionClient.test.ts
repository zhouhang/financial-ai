import { describe, expect, it } from 'vitest';

import { createHttpReconExecutionClient } from './legacy/reconExecutionClient.js';

describe('createHttpReconExecutionClient', () => {
  it('lists run plans from data-agent and maps backend field names', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const client = createHttpReconExecutionClient({
      baseUrl: 'http://data-agent.local/',
      fetchImpl: async (url: string, init?: RequestInit) => {
        calls.push({ url, init });
        return new Response(JSON.stringify({
          success: true,
          tasks: [
            {
              id: 'plan-id-1',
              plan_code: 'WAN_YOU_ORDER_LEDGER',
              plan_name: '万游订单-账面对账',
              scheme_code: 'WAN_YOU',
              is_enabled: true,
              plan_meta_json: { owner: 'finance' },
            },
          ],
        }), { status: 200, headers: { 'content-type': 'application/json' } });
      },
    });

    const tasks = await client.listRunPlans({
      authToken: 'token-1',
      includeDisabled: false,
      limit: 100,
      offset: 0,
    });

    expect(calls[0]).toMatchObject({
      url: 'http://data-agent.local/recon/tasks?include_disabled=false&limit=100&offset=0',
      init: {
        method: 'GET',
        headers: {
          Authorization: 'Bearer token-1',
        },
      },
    });
    expect(tasks).toEqual([
      {
        id: 'plan-id-1',
        planCode: 'WAN_YOU_ORDER_LEDGER',
        planName: '万游订单-账面对账',
        schemeCode: 'WAN_YOU',
        isEnabled: true,
        raw: expect.objectContaining({ plan_code: 'WAN_YOU_ORDER_LEDGER' }),
      },
    ]);
  });

  it('enqueues a run plan through data-agent run-plan endpoint', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const client = createHttpReconExecutionClient({
      baseUrl: 'http://data-agent.local',
      fetchImpl: async (url: string, init?: RequestInit) => {
        calls.push({ url, init });
        return new Response(JSON.stringify({
          queued: true,
          run_plan_code: 'WAN_YOU_ORDER_LEDGER',
          job_id: 'job-001',
          message: '对账任务已进入执行队列，请稍后查询运行结果',
        }), { status: 200, headers: { 'content-type': 'application/json' } });
      },
    });

    const result = await client.enqueueRunPlan({
      authToken: 'token-1',
      companyId: 'company-1',
      runPlanCode: 'WAN_YOU_ORDER_LEDGER',
      bizDate: '2026-06-08',
      triggerMode: 'manual',
      runContext: { source: 'enterprise_ai_chat' },
    });

    expect(calls[0]?.url).toBe('http://data-agent.local/recon/run-plans/WAN_YOU_ORDER_LEDGER/run');
    expect(calls[0]?.init).toMatchObject({
      method: 'POST',
      headers: {
        Authorization: 'Bearer token-1',
        'Content-Type': 'application/json',
      },
    });
    expect(JSON.parse(String(calls[0]?.init?.body))).toEqual({
      biz_date: '2026-06-08',
      trigger_mode: 'manual',
      run_context: { source: 'enterprise_ai_chat' },
    });
    expect(result).toEqual({
      queued: true,
      runPlanCode: 'WAN_YOU_ORDER_LEDGER',
      jobId: 'job-001',
      message: '对账任务已进入执行队列，请稍后查询运行结果',
      raw: expect.objectContaining({ job_id: 'job-001' }),
    });
  });

  it('finds an execution run by queue job id without exposing queue details to chat users', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const client = createHttpReconExecutionClient({
      baseUrl: 'http://data-agent.local',
      fetchImpl: async (url: string, init?: RequestInit) => {
        calls.push({ url, init });
        return new Response(JSON.stringify({
          success: true,
          runs: [
            {
              id: 'run-001',
              execution_status: 'success',
              failed_stage: '',
              failed_reason: '',
              anomaly_count: 2,
              recon_result_summary_json: { diff_amount_total: '-12.50' },
              run_context_json: { queue_job_id: 'job-001' },
            },
            {
              id: 'run-older',
              execution_status: 'running',
              run_context_json: { queue_job_id: 'job-other' },
            },
          ],
        }), { status: 200, headers: { 'content-type': 'application/json' } });
      },
    });

    const run = await client.findRunByQueueJobId({
      authToken: 'token-1',
      jobId: 'job-001',
      runPlanCode: 'WAN_YOU_ORDER_LEDGER',
    });

    expect(calls[0]?.url).toBe(
      'http://data-agent.local/recon/runs?plan_code=WAN_YOU_ORDER_LEDGER&limit=20&offset=0',
    );
    expect(run).toEqual({
      id: 'run-001',
      executionStatus: 'success',
      failedStage: '',
      failedReason: '',
      anomalyCount: 2,
      reconResultSummary: { diff_amount_total: '-12.50' },
      raw: expect.objectContaining({ id: 'run-001' }),
    });
  });
});
