export interface BrowserCollectionPolicyFormValue {
  enabled: boolean;
  lookbackDays: number;
  forceRecollect: boolean;
  readyAfter: string;
  windowMinutes: number;
  retryUntil: string;
  priority: number;
}

const DEFAULT_POLICY: BrowserCollectionPolicyFormValue = {
  enabled: false,
  lookbackDays: 1,
  forceRecollect: false,
  readyAfter: '10:30',
  windowMinutes: 180,
  retryUntil: '18:30',
  priority: 50,
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value));
}

function clampNumber(value: unknown, min: number, max: number, fallback: number): number {
  const parsed = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(parsed)) return fallback;
  return Math.min(max, Math.max(min, Math.trunc(parsed)));
}

function hhmm(value: unknown, fallback: string): string {
  if (typeof value !== 'string') return fallback;
  const trimmed = value.trim();
  const match = /^([01]?\d|2[0-3]):([0-5]\d)$/.exec(trimmed);
  if (!match) return fallback;
  return `${match[1].padStart(2, '0')}:${match[2]}`;
}

export function browserCollectionPolicyFromSyncStrategy(
  syncStrategy: unknown,
): BrowserCollectionPolicyFormValue {
  const strategy = isRecord(syncStrategy) ? syncStrategy : {};
  const schedulePolicy = isRecord(strategy.schedule_policy) ? strategy.schedule_policy : {};
  const readyAfter = hhmm(
    schedulePolicy.ready_after || schedulePolicy.schedule_expr || strategy.schedule_expr,
    DEFAULT_POLICY.readyAfter,
  );
  const hasLegacyDailySchedule =
    strategy.schedule_type === 'daily' &&
    hhmm(strategy.schedule_expr, '') !== '';

  return {
    enabled:
      typeof schedulePolicy.enabled === 'boolean'
        ? schedulePolicy.enabled
        : hasLegacyDailySchedule,
    lookbackDays: clampNumber(
      strategy.lookback_days,
      1,
      31,
      DEFAULT_POLICY.lookbackDays,
    ),
    forceRecollect:
      typeof strategy.force_recollect === 'boolean'
        ? strategy.force_recollect
        : DEFAULT_POLICY.forceRecollect,
    readyAfter,
    windowMinutes: clampNumber(
      schedulePolicy.window_minutes,
      0,
      1440,
      DEFAULT_POLICY.windowMinutes,
    ),
    retryUntil: hhmm(schedulePolicy.retry_until || strategy.retry_until, DEFAULT_POLICY.retryUntil),
    priority: clampNumber(schedulePolicy.priority, 0, 100, DEFAULT_POLICY.priority),
  };
}

export function buildBrowserCollectionSyncStrategy(value: BrowserCollectionPolicyFormValue) {
  const lookbackDays = clampNumber(value.lookbackDays, 1, 31, DEFAULT_POLICY.lookbackDays);
  const windowMinutes = clampNumber(value.windowMinutes, 0, 1440, DEFAULT_POLICY.windowMinutes);
  const priority = clampNumber(value.priority, 0, 100, DEFAULT_POLICY.priority);
  const readyAfter = hhmm(value.readyAfter, DEFAULT_POLICY.readyAfter);
  const retryUntil = hhmm(value.retryUntil, DEFAULT_POLICY.retryUntil);

  return {
    mode: 'browser_playbook',
    date_param: 'biz_date',
    lookback_days: lookbackDays,
    force_recollect: value.forceRecollect,
    schedule_policy: {
      enabled: value.enabled,
      schedule_type: 'daily',
      schedule_expr: readyAfter,
      ready_after: readyAfter,
      window_minutes: windowMinutes,
      retry_until: retryUntil,
      priority,
    },
  };
}
