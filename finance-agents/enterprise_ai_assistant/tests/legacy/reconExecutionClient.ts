import type {
  ReconExecutionClient,
  ReconExecutionEnqueueInput,
  ReconExecutionEnqueueResult,
  ReconExecutionFindRunInput,
  ReconExecutionListInput,
  ReconExecutionRun,
  ReconExecutionTask,
} from './chatReconciliation.js';

type FetchLike = (url: string, init?: RequestInit) => Promise<Response>;

export interface HttpReconExecutionClientOptions {
  baseUrl: string;
  fetchImpl?: FetchLike;
}

export function createHttpReconExecutionClient(
  options: HttpReconExecutionClientOptions,
): ReconExecutionClient {
  const baseUrl = options.baseUrl.replace(/\/+$/, '');
  const fetchImpl = options.fetchImpl || globalThis.fetch.bind(globalThis);

  return {
    async listRunPlans(input: ReconExecutionListInput): Promise<ReconExecutionTask[]> {
      const params = new URLSearchParams({
        include_disabled: String(input.includeDisabled),
        limit: String(input.limit),
        offset: String(input.offset),
      });
      const data = await requestJson(fetchImpl, `${baseUrl}/recon/tasks?${params.toString()}`, {
        method: 'GET',
        headers: {
          Authorization: `Bearer ${input.authToken}`,
        },
      });
      const rows = asArray(data.tasks || data.run_plans);
      return rows.map(mapRunPlan).filter((task) => task.planCode);
    },

    async enqueueRunPlan(
      input: ReconExecutionEnqueueInput,
    ): Promise<ReconExecutionEnqueueResult> {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/recon/run-plans/${encodeURIComponent(input.runPlanCode)}/run`,
        {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${input.authToken}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            biz_date: input.bizDate,
            trigger_mode: input.triggerMode,
            run_context: input.runContext,
          }),
        },
      );

      return {
        queued: toBoolean(data.queued) || toBoolean(data.success),
        runPlanCode: safeText(data.run_plan_code || data.runPlanCode) || input.runPlanCode,
        jobId: safeText(data.job_id || data.jobId || asRecord(data.job).id),
        message: safeText(data.message),
        raw: data,
      };
    },

    async findRunByQueueJobId(input: ReconExecutionFindRunInput): Promise<ReconExecutionRun | null> {
      const params = new URLSearchParams({
        plan_code: input.runPlanCode,
        limit: '20',
        offset: '0',
      });
      const data = await requestJson(fetchImpl, `${baseUrl}/recon/runs?${params.toString()}`, {
        method: 'GET',
        headers: {
          Authorization: `Bearer ${input.authToken}`,
        },
      });
      const run = asArray(data.runs).find((item) => {
        const raw = asRecord(item);
        const runContext = asRecord(raw.run_context_json || raw.runContext);
        const artifacts = asRecord(raw.artifacts_json || raw.artifacts);
        const runtimeSummary = asRecord(artifacts.runtime_summary || artifacts.runtimeSummary);
        const queue = asRecord(runtimeSummary.queue);
        return safeText(runContext.queue_job_id || runContext.queueJobId || queue.job_id || queue.jobId)
          === input.jobId;
      });
      return run ? mapExecutionRun(run) : null;
    },
  };
}

async function requestJson(
  fetchImpl: FetchLike,
  url: string,
  init: RequestInit,
): Promise<Record<string, unknown>> {
  const response = await fetchImpl(url, init);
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

function mapRunPlan(item: unknown): ReconExecutionTask {
  const raw = asRecord(item);
  return {
    id: safeText(raw.id),
    planCode: safeText(raw.plan_code || raw.planCode),
    planName: safeText(raw.plan_name || raw.planName) || safeText(raw.plan_code || raw.planCode),
    schemeCode: safeText(raw.scheme_code || raw.schemeCode),
    isEnabled: raw.is_enabled === undefined ? toBoolean(raw.isEnabled, true) : toBoolean(raw.is_enabled),
    raw,
  };
}

function mapExecutionRun(item: unknown): ReconExecutionRun {
  const raw = asRecord(item);
  return {
    id: safeText(raw.id),
    executionStatus: safeText(raw.execution_status || raw.executionStatus),
    failedStage: safeText(raw.failed_stage || raw.failedStage),
    failedReason: safeText(raw.failed_reason || raw.failedReason),
    anomalyCount: toNumber(raw.anomaly_count || raw.anomalyCount),
    reconResultSummary: asRecord(raw.recon_result_summary_json || raw.reconResultSummary),
    raw,
  };
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function safeText(value: unknown): string {
  return value === null || value === undefined ? '' : String(value).trim();
}

function toNumber(value: unknown): number {
  if (typeof value === 'number') return Number.isFinite(value) ? value : 0;
  const parsed = Number(String(value ?? '').replace(/,/g, ''));
  return Number.isFinite(parsed) ? parsed : 0;
}

function toBoolean(value: unknown, fallback = false): boolean {
  if (typeof value === 'boolean') return value;
  const text = safeText(value).toLowerCase();
  if (!text) return fallback;
  return text === 'true' || text === '1' || text === 'yes';
}
