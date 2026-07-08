export interface ReconDateRange {
  start: string;
  endExclusive: string;
}

export interface ReconDataAgentClient {
  listSchemes(input: { companyId: string }): Promise<Record<string, unknown>>;
  checkReadiness(input: {
    companyId: string;
    schemeCode: string;
    dateRange: ReconDateRange;
  }): Promise<Record<string, unknown>>;
  runScheme(input: {
    companyId: string;
    schemeCode: string;
    dateRange: ReconDateRange;
    runContext: Record<string, unknown>;
  }): Promise<Record<string, unknown>>;
  getRun(input: { companyId: string; runId: string }): Promise<Record<string, unknown>>;
}

type FetchLike = (url: string, init?: RequestInit) => Promise<Response>;

export interface ReconDataAgentClientOptions {
  baseUrl: string;
  authTokenProvider(companyId: string): string | Promise<string>;
  fetchImpl?: FetchLike;
}

export function createReconDataAgentClient(
  options: ReconDataAgentClientOptions,
): ReconDataAgentClient {
  const baseUrl = options.baseUrl.replace(/\/+$/, '');
  const fetchImpl = options.fetchImpl || globalThis.fetch.bind(globalThis);

  return {
    async listSchemes(input) {
      return requestJson(fetchImpl, {
        url: `${baseUrl}/recon/schemes/manifest`,
        method: 'GET',
        authToken: await options.authTokenProvider(input.companyId),
      });
    },

    async checkReadiness(input) {
      return requestJson(fetchImpl, {
        url: `${baseUrl}/recon/schemes/${encodeURIComponent(input.schemeCode)}/readiness`,
        method: 'POST',
        authToken: await options.authTokenProvider(input.companyId),
        body: {
          date_range: toSnakeDateRange(input.dateRange),
        },
      });
    },

    async runScheme(input) {
      return requestJson(fetchImpl, {
        url: `${baseUrl}/recon/schemes/${encodeURIComponent(input.schemeCode)}/run`,
        method: 'POST',
        authToken: await options.authTokenProvider(input.companyId),
        body: {
          date_range: toSnakeDateRange(input.dateRange),
          trigger_mode: 'enterprise_ai',
          run_context: input.runContext,
        },
      });
    },

    async getRun(input) {
      return requestJson(fetchImpl, {
        url: `${baseUrl}/recon/runs/${encodeURIComponent(input.runId)}`,
        method: 'GET',
        authToken: await options.authTokenProvider(input.companyId),
      });
    },
  };
}

async function requestJson(
  fetchImpl: FetchLike,
  input: {
    url: string;
    method: string;
    authToken: string;
    body?: Record<string, unknown>;
  },
): Promise<Record<string, unknown>> {
  const response = await fetchImpl(input.url, {
    method: input.method,
    headers: {
      Authorization: `Bearer ${input.authToken}`,
      ...(input.body ? { 'Content-Type': 'application/json' } : {}),
    },
    ...(input.body ? { body: JSON.stringify(input.body) } : {}),
  });
  const data = await response.json().catch(() => ({}));
  const record = asRecord(data);
  if (!response.ok) {
    throw new Error(
      safeText(record.detail || record.error || record.message)
      || `对账服务请求失败: HTTP ${response.status}`,
    );
  }
  return record;
}

function toSnakeDateRange(dateRange: ReconDateRange): Record<string, string> {
  return {
    start: dateRange.start,
    end_exclusive: dateRange.endExclusive,
  };
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function safeText(value: unknown): string {
  return value === null || value === undefined ? '' : String(value).trim();
}
