import type express from 'express';
import { z } from 'zod';

import type { ReconDataAgentClient, ReconDateRange } from './dataAgentClient.js';
import {
  formatReadinessFailure,
  formatRunSummary,
} from './presentation.js';

export interface ReconciliationInternalRouteDeps {
  client: ReconDataAgentClient;
  verifySessionToken(input: {
    sessionId: string;
    token: string;
  }): Promise<{ id: string; companyId: string; workDir: string } | null>;
  logger?: {
    error(message: string, meta?: Record<string, unknown>): void;
  };
}

const sessionQuerySchema = z.object({
  session_id: z.string().min(1),
});

const dateRangeSchema = z.object({
  start: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  end_exclusive: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
}).superRefine((value, context) => {
  if (!isValidCalendarDate(value.start)) {
    context.addIssue({
      code: 'custom',
      path: ['start'],
      message: 'start must be a valid calendar date',
    });
  }
  if (!isValidCalendarDate(value.end_exclusive)) {
    context.addIssue({
      code: 'custom',
      path: ['end_exclusive'],
      message: 'end_exclusive must be a valid calendar date',
    });
  }
  if (
    isValidCalendarDate(value.start)
    && isValidCalendarDate(value.end_exclusive)
    && value.end_exclusive <= value.start
  ) {
    context.addIssue({
      code: 'custom',
      path: ['end_exclusive'],
      message: 'end_exclusive must be after start',
    });
  }
});

const checkReadinessSchema = z.object({
  session_id: z.string().min(1),
  scheme_code: z.string().min(1),
  date_range: dateRangeSchema,
});

const runSchemeSchema = checkReadinessSchema.extend({
  run_id: z.string().min(1),
  question: z.string().optional(),
});

export function mountReconciliationInternalRoutes(
  app: express.Express,
  deps: ReconciliationInternalRouteDeps,
): void {
  app.get('/internal/capabilities/recon/schemes', async (req, res) => {
    const parsed = sessionQuerySchema.safeParse(req.query);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '对账方案请求格式不正确' });
      return;
    }
    const session = await authorize(req, deps, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    await respondWithClientResult(res, deps, 'list reconciliation schemes failed', () =>
      deps.client.listSchemes({ companyId: session.companyId }),
    );
  });

  app.post('/internal/capabilities/recon/check-readiness', async (req, res) => {
    const parsed = checkReadinessSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '对账就绪检查请求格式不正确' });
      return;
    }
    const session = await authorize(req, deps, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    await respondWithClientResult(res, deps, 'check reconciliation readiness failed', () =>
      deps.client.checkReadiness({
        companyId: session.companyId,
        schemeCode: parsed.data.scheme_code,
        dateRange: {
          start: parsed.data.date_range.start,
          endExclusive: parsed.data.date_range.end_exclusive,
        },
      }).then((result) => withBusinessMessage('readiness', result, {
        start: parsed.data.date_range.start,
        endExclusive: parsed.data.date_range.end_exclusive,
      })),
    );
  });

  app.post('/internal/capabilities/recon/run-scheme', async (req, res) => {
    const parsed = runSchemeSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '对账执行请求格式不正确' });
      return;
    }
    const session = await authorize(req, deps, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    await respondWithClientResult(res, deps, 'run reconciliation scheme failed', () =>
      deps.client.runScheme({
        companyId: session.companyId,
        schemeCode: parsed.data.scheme_code,
        dateRange: {
          start: parsed.data.date_range.start,
          endExclusive: parsed.data.date_range.end_exclusive,
        },
        runContext: {
          source: 'enterprise_ai_chat',
          skip_collection: true,
          collection_policy: 'skip',
          question: parsed.data.question,
          enterprise_ai_session_id: parsed.data.session_id,
          enterprise_ai_run_id: parsed.data.run_id,
        },
      }).then((result) => withBusinessMessage('run', result, {
        start: parsed.data.date_range.start,
        endExclusive: parsed.data.date_range.end_exclusive,
      })),
    );
  });

  app.get('/internal/capabilities/recon/runs/:run_id', async (req, res) => {
    const parsed = sessionQuerySchema.safeParse(req.query);
    if (!parsed.success || !req.params.run_id) {
      res.status(400).json({ success: false, error: '对账运行请求格式不正确' });
      return;
    }
    const session = await authorize(req, deps, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    await respondWithClientResult(res, deps, 'get reconciliation run failed', () =>
      deps.client.getRun({
        companyId: session.companyId,
        runId: req.params.run_id,
      }),
    );
  });
}

async function authorize(
  req: express.Request,
  deps: ReconciliationInternalRouteDeps,
  sessionId: string,
): Promise<{ id: string; companyId: string; workDir: string } | null> {
  const token = extractBearerToken(req.header('authorization'));
  if (!token) {
    return null;
  }
  return deps.verifySessionToken({ sessionId, token });
}

async function respondWithClientResult(
  res: express.Response,
  deps: ReconciliationInternalRouteDeps,
  context: string,
  run: () => Promise<Record<string, unknown>>,
): Promise<void> {
  try {
    const result = await run();
    res.json({ success: true, result });
  } catch (error) {
    deps.logger?.error(context, {
      message: error instanceof Error ? error.message : String(error),
    });
    res.status(502).json({
      success: false,
      error: '对账服务暂时不可用，请稍后重试',
    });
  }
}

function extractBearerToken(header: string | undefined): string {
  const normalized = (header || '').trim();
  if (!normalized) {
    return '';
  }
  const [scheme, token] = normalized.split(/\s+/, 2);
  if (scheme?.toLowerCase() !== 'bearer') {
    return '';
  }
  return token || '';
}

function withBusinessMessage(
  mode: 'readiness' | 'run',
  result: Record<string, unknown>,
  fallbackDateRange: ReconDateRange,
): Record<string, unknown> {
  const businessMessage = buildBusinessMessage(mode, result, fallbackDateRange);
  return businessMessage ? { ...result, business_message: businessMessage } : result;
}

function buildBusinessMessage(
  mode: 'readiness' | 'run',
  result: Record<string, unknown>,
  fallbackDateRange: ReconDateRange,
): string {
  const readiness = asRecord(result.readiness);
  const dateRange = readDateRange(result.date_range)
    || readDateRange(result.dateRange)
    || readDateRange(readiness.date_range)
    || readDateRange(readiness.dateRange)
    || fallbackDateRange;
  const status = safeText(result.status).toLowerCase();
  const ready = readiness.ready;
  if (status === 'data_incomplete' || ready === false) {
    return formatReadinessFailure({
      missingSides: missingSideNames(readiness),
      missingDateRange: dateRange,
      reason: safeText(result.error || result.failed_reason || result.failedReason),
    });
  }

  if (result.success === false) {
    const reason = safeText(result.error || result.failed_reason || result.failedReason);
    return formatReadinessFailure({
      missingDateRange: dateRange,
      reason,
    });
  }

  if (mode === 'readiness') {
    return '';
  }

  if (result.success === true && (status === 'completed' || status === 'success' || status === '')) {
    return formatRunSummary({
      schemeName: safeText(result.scheme_name || result.schemeName)
        || safeText(readiness.scheme_name || readiness.schemeName)
        || safeText(result.scheme_code || result.schemeCode)
        || '已配置对账方案',
      dateRange,
      dataCutoff: safeText(result.as_of_ts || result.asOfTs || readiness.as_of_ts || readiness.asOfTs),
      diffAmount: extractDiffAmount(result),
      anomalyCount: extractAnomalyCount(result),
      nextAction: extractAnomalyCount(result) > 0 ? '请复核差异明细' : '无需处理差异，建议归档本次对账结果',
    });
  }

  return '';
}

function missingSideNames(readiness: Record<string, unknown>): string[] {
  return asArray(readiness.sides)
    .map(asRecord)
    .filter((side) => asArray(side.missing_dates || side.missingDates).length > 0)
    .map((side) => safeText(side.display_name || side.displayName || side.side))
    .filter(Boolean);
}

function readDateRange(value: unknown): ReconDateRange | null {
  const record = asRecord(value);
  const start = safeText(record.start);
  const endExclusive = safeText(record.end_exclusive || record.endExclusive);
  return start && endExclusive ? { start, endExclusive } : null;
}

function extractDiffAmount(result: Record<string, unknown>): string {
  const direct = safeText(result.diff_amount || result.diffAmount || result.difference_amount);
  if (direct) {
    return direct;
  }
  for (const run of asArray(result.runs).map(asRecord)) {
    const summary = asRecord(run.summary || run.recon_result_summary || run.reconResultSummary);
    const diff = safeText(
      summary.diff_amount
        || summary.diffAmount
        || summary.difference_amount
        || summary.differenceAmount
        || summary.diff,
    );
    if (diff) {
      return diff;
    }
  }
  return '未提供';
}

function extractAnomalyCount(result: Record<string, unknown>): number {
  const direct = toNonNegativeInteger(firstDefined(result.anomaly_count, result.anomalyCount));
  if (direct !== null) {
    return direct;
  }
  let total = 0;
  let found = false;
  for (const run of asArray(result.runs).map(asRecord)) {
    const persistedRun = asRecord(run.run);
    const runCount = toNonNegativeInteger(firstDefined(
      run.anomaly_count,
      run.anomalyCount,
      persistedRun.anomaly_count,
      persistedRun.anomalyCount,
    ));
    const summary = asRecord(run.summary || run.recon_result_summary || run.reconResultSummary);
    const summaryCount = toNonNegativeInteger(firstDefined(
      summary.anomaly_count,
      summary.anomalyCount,
      summary.anomaly_item_count,
      summary.anomalyItemCount,
    ));
    const standardSummaryCount = sumStandardSummaryAnomalies(summary);
    const value = runCount ?? summaryCount;
    const derivedValue = value ?? standardSummaryCount;
    if (derivedValue !== null) {
      total += derivedValue;
      found = true;
    }
  }
  return found ? total : 0;
}

function sumStandardSummaryAnomalies(summary: Record<string, unknown>): number | null {
  const fields = ['matched_with_diff', 'matchedWithDiff', 'source_only', 'sourceOnly', 'target_only', 'targetOnly'];
  let total = 0;
  let found = false;
  for (const field of fields) {
    const value = toNonNegativeInteger(summary[field]);
    if (value !== null) {
      total += value;
      found = true;
    }
  }
  return found ? total : null;
}

function firstDefined(...values: unknown[]): unknown {
  return values.find((value) => value !== undefined && value !== null);
}

function toNonNegativeInteger(value: unknown): number | null {
  const number = Number(value);
  return Number.isInteger(number) && number >= 0 ? number : null;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function safeText(value: unknown): string {
  return value === undefined || value === null ? '' : String(value).trim();
}

function isValidCalendarDate(value: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) {
    return false;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  return date.getUTCFullYear() === year
    && date.getUTCMonth() === month - 1
    && date.getUTCDate() === day;
}
