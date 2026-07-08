import { describe, expect, it } from 'vitest';

import { createReconDataAgentClient } from '../src/capabilities/reconciliation/dataAgentClient.js';

describe('createReconDataAgentClient', () => {
  it('forwards scheme runs with company-scoped auth and snake date range', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const client = createReconDataAgentClient({
      baseUrl: 'http://data-agent.local/',
      authTokenProvider: (companyId) => `token-for-${companyId}`,
      fetchImpl: async (url: string, init?: RequestInit) => {
        calls.push({ url, init });
        return new Response(JSON.stringify({ success: false, status: 'data_incomplete' }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      },
    });

    const result = await client.runScheme({
      companyId: 'company-1',
      schemeCode: 'WAN_YOU_ORDER_LEDGER',
      dateRange: { start: '2026-06-01', endExclusive: '2026-07-01' },
      runContext: { source: 'enterprise_ai_chat' },
    });

    expect(result).toEqual({ success: false, status: 'data_incomplete' });
    expect(calls[0]?.url).toBe(
      'http://data-agent.local/recon/schemes/WAN_YOU_ORDER_LEDGER/run',
    );
    expect(calls[0]?.init).toMatchObject({
      method: 'POST',
      headers: {
        Authorization: 'Bearer token-for-company-1',
        'Content-Type': 'application/json',
      },
    });
    expect(JSON.parse(String(calls[0]?.init?.body))).toEqual({
      date_range: {
        start: '2026-06-01',
        end_exclusive: '2026-07-01',
      },
      trigger_mode: 'enterprise_ai',
      run_context: { source: 'enterprise_ai_chat' },
    });
  });

  it('throws for non-OK data-agent responses', async () => {
    const client = createReconDataAgentClient({
      baseUrl: 'http://data-agent.local',
      authTokenProvider: () => 'token-1',
      fetchImpl: async () =>
        new Response(JSON.stringify({ error: 'upstream unavailable' }), {
          status: 503,
          headers: { 'content-type': 'application/json' },
        }),
    });

    await expect(client.listSchemes({ companyId: 'company-1' })).rejects.toThrow(
      'upstream unavailable',
    );
  });
});
