import { extractAnalysisScope } from '../../src/answerTrust/scopeExtractor.js';

export interface ReconExecutionTask {
  id?: string;
  planCode: string;
  planName: string;
  schemeCode?: string;
  isEnabled?: boolean;
  raw?: Record<string, unknown>;
}

export interface ReconExecutionListInput {
  authToken: string;
  includeDisabled: boolean;
  limit: number;
  offset: number;
}

export interface ReconExecutionEnqueueInput {
  authToken: string;
  companyId: string;
  runPlanCode: string;
  bizDate: string;
  triggerMode: string;
  runContext: Record<string, unknown>;
}

export interface ReconExecutionEnqueueResult {
  queued: boolean;
  runPlanCode: string;
  jobId: string;
  message?: string;
  raw?: unknown;
}

export interface ReconExecutionFindRunInput {
  authToken: string;
  jobId: string;
  runPlanCode: string;
}

export interface ReconExecutionRun {
  id: string;
  executionStatus: string;
  failedStage: string;
  failedReason: string;
  anomalyCount: number;
  reconResultSummary: Record<string, unknown>;
  raw?: unknown;
}

export interface ReconExecutionClient {
  listRunPlans(input: ReconExecutionListInput): Promise<ReconExecutionTask[]>;
  enqueueRunPlan(input: ReconExecutionEnqueueInput): Promise<ReconExecutionEnqueueResult>;
  findRunByQueueJobId(input: ReconExecutionFindRunInput): Promise<ReconExecutionRun | null>;
}

export interface ChatReconciliationInput {
  companyId: string;
  authToken?: string;
  question: string;
  executionClient?: ReconExecutionClient | null;
  now?: Date;
  pollIntervalMs?: number;
  pollTimeoutMs?: number;
  onProgress?: (event: { text: string }) => void;
}

export type ChatReconciliationResult =
  | { handled: false }
  | { handled: true; answer: string };

const RECON_INTENT_PATTERN = /对账|核对|差异|是否一致|校验|验证/;
const RECON_CONTEXT_PATTERN = /订单|收支|账单|账面|资金|货款|退款|结算|支付宝|微信|银行|平台|回款|实收/;
const RECON_EXECUTION_INTENT_PATTERN =
  /^(帮我|请|麻烦|把|将|给我|替我|开始|执行|发起|跑|做|核对|查下|查一下|看下|看一下|对一下)|进行核对|开始核对|执行核对|发起核对|跑.*对账|做.*对账|订单.*账面.*核对|账面.*订单.*核对/;
const RECON_INFORMATIONAL_PATTERN =
  /怎么|如何|为什么|多少钱|收费|定价|区别|介绍|说明|功能|优势|缺点|是什么|能不能|是否支持|如何配置|怎么创建/;
const GENERIC_MATCH_TERMS = new Set([
  '对账',
  '核对',
  '差异',
  '数据',
  '订单',
  '账单',
  '账面',
  '资金',
  '收支',
  '明细',
  '店铺',
  '平台',
  '货款',
  '退款',
  '结算',
  '回款',
  '实收',
  '账面数据',
  '订单数据',
  '方案',
  '任务',
]);
const PLATFORM_MATCH_TERMS = [
  '淘宝',
  '天猫',
  '拼多多',
  '抖音',
  '京东',
  '快手',
  '小红书',
];
const BUSINESS_MATCH_TERMS = [
  '支付宝',
  '微信',
  '银行',
  '订单',
  '账面',
  '账单',
  '资金',
  '收支',
  '退款',
  '结算',
  '广告',
  '投放',
  '货款',
  '实收',
];
const DOMAIN_MATCH_TERMS = [
  '万游',
  ...PLATFORM_MATCH_TERMS,
  ...BUSINESS_MATCH_TERMS,
];
const QUESTION_ENTITY_STOP_WORDS = [
  '帮我',
  '请',
  '麻烦',
  '把',
  '将',
  '给我',
  '替我',
  '开始',
  '执行',
  '发起',
  '跑',
  '做',
  '查下',
  '查一下',
  '看下',
  '看一下',
  '进行',
  '核对',
  '对账',
  '订单数据',
  '账面数据',
  '收支明细',
  '订单',
  '账单',
  '账面',
  '资金',
  '收支',
  '明细',
  '差异',
  '数据',
  '店铺',
  '平台',
  '业务日期',
  '日期',
  '是否一致',
  '校验',
  '验证',
  '和',
  '与',
  '的',
];
const GENERIC_ALIAS_TERMS = new Set(['一起', '这个', '那个', '当前', '全部', '所有']);

const MAX_CHAT_TRIGGER_DAYS = 31;
const DEFAULT_POLL_INTERVAL_MS = 2000;
const DEFAULT_POLL_TIMEOUT_MS = 120_000;

export async function answerChatReconciliation(
  input: ChatReconciliationInput,
): Promise<ChatReconciliationResult> {
  if (!isChatReconciliationQuestion(input.question)) {
    return { handled: false };
  }

  const scope = extractAnalysisScope({
    question: input.question,
    companyDataContext: null,
    now: input.now,
  });

  if (!scope.dateRange) {
    return {
      handled: true,
      answer: [
        '请补充明确的对账时间范围，例如“核对 2026年6月订单和收支差异”。',
        '我会用识别出的时间范围调用匹配的对账方案，不会直接读取旧结果来冒充本次对账。',
      ].join('\n'),
    };
  }
  const dateRange = scope.dateRange;

  if (!input.executionClient) {
    return {
      handled: true,
      answer: '当前企业 AI 未配置对账执行通道，暂时无法从聊天里发起对账方案。',
    };
  }

  if (!input.authToken) {
    return {
      handled: true,
      answer: '当前请求缺少可转发给对账服务的登录凭证，请刷新登录后再发起对账。',
    };
  }

  const bizDates = enumerateBizDates(dateRange.start, dateRange.endExclusive);
  if (bizDates.length === 0) {
    return {
      handled: true,
      answer: '识别到的对账时间范围无效，请重新说明要核对的日期。',
    };
  }
  if (bizDates.length > MAX_CHAT_TRIGGER_DAYS) {
    return {
      handled: true,
      answer: [
        `本次识别到的时间范围是 ${dateRange.start} 至 ${formatInclusiveEnd(dateRange.endExclusive)}，共 ${bizDates.length} 天。`,
        `为了避免一次聊天误触发过多对账任务，请把范围缩小到 ${MAX_CHAT_TRIGGER_DAYS} 天以内后再发起。`,
      ].join('\n'),
    };
  }

  const tasks = (await input.executionClient.listRunPlans({
    authToken: input.authToken,
    includeDisabled: false,
    limit: 100,
    offset: 0,
  })).filter(isCallableTask);

  if (tasks.length === 0) {
    return {
      handled: true,
      answer: [
        '没有找到可执行的核对任务。',
        '请先确认对应店铺/平台的核对任务已启用；聊天入口只负责按识别出的时间范围触发核对。',
      ].join('\n'),
    };
  }

  const selected = selectRunPlan(input.question, tasks);
  if (selected.status === 'ambiguous') {
    return {
      handled: true,
      answer: renderAmbiguousPlanAnswer({
        start: dateRange.start,
        endExclusive: dateRange.endExclusive,
        tasks: selected.tasks,
      }),
    };
  }
  if (selected.status === 'missing') {
    return {
      handled: true,
      answer: renderNoMatchingPlanAnswer({
        start: dateRange.start,
        endExclusive: dateRange.endExclusive,
        tasks,
      }),
    };
  }

  const enqueued = await Promise.all(bizDates.map((bizDate) =>
    input.executionClient!.enqueueRunPlan({
      authToken: input.authToken!,
      companyId: input.companyId,
      runPlanCode: selected.task.planCode,
      bizDate,
      triggerMode: 'chat',
      runContext: buildChatReconRunContext({
        question: input.question,
        start: dateRange.start,
        endExclusive: dateRange.endExclusive,
        dateBasis: scope.dateBasis,
        now: input.now,
      }),
    }),
  ));

  input.onProgress?.({ text: '已开始核对，正在等待执行结果' });
  const runResults = await waitForRunResults({
    authToken: input.authToken,
    executionClient: input.executionClient,
    enqueueResults: enqueued,
    pollIntervalMs: input.pollIntervalMs ?? DEFAULT_POLL_INTERVAL_MS,
    pollTimeoutMs: input.pollTimeoutMs ?? DEFAULT_POLL_TIMEOUT_MS,
    onProgress: input.onProgress,
  });
  const terminalRuns = runResults.filter((run): run is ReconExecutionRun => Boolean(run));
  if (terminalRuns.length === enqueued.length && terminalRuns.every(isSuccessfulRun)) {
    return {
      handled: true,
      answer: renderCompletedAnswer({
        task: selected.task,
        start: dateRange.start,
        endExclusive: dateRange.endExclusive,
        runs: terminalRuns,
      }),
    };
  }
  if (terminalRuns.some(isWaitingDataRun)) {
    return {
      handled: true,
      answer: renderWaitingDataAnswer({
        task: selected.task,
        start: dateRange.start,
        endExclusive: dateRange.endExclusive,
      }),
    };
  }
  const failedRun = terminalRuns.find(isFailedRun);
  if (failedRun) {
    return {
      handled: true,
      answer: renderFailedAnswer({
        task: selected.task,
        start: dateRange.start,
        endExclusive: dateRange.endExclusive,
        run: failedRun,
      }),
    };
  }

  return {
    handled: true,
    answer: renderStillRunningAnswer({
      task: selected.task,
      start: dateRange.start,
      endExclusive: dateRange.endExclusive,
    }),
  };
}

function isChatReconciliationQuestion(question: string): boolean {
  const normalized = question.trim().replace(/\s+/g, '');
  if (/^请问/.test(normalized) && /(怎么|如何)/.test(normalized)) {
    return false;
  }
  if (!RECON_INTENT_PATTERN.test(question) || !RECON_CONTEXT_PATTERN.test(question)) {
    return false;
  }
  if (RECON_INFORMATIONAL_PATTERN.test(question) && !RECON_EXECUTION_INTENT_PATTERN.test(question)) {
    return false;
  }
  return RECON_EXECUTION_INTENT_PATTERN.test(question);
}

function isCallableTask(task: ReconExecutionTask): boolean {
  if (!task.planCode.trim()) return false;
  if (task.isEnabled === false) return false;
  const raw = asRecord(task.raw);
  const meta = firstRecord(raw.plan_meta_json, raw.plan_meta, raw.meta);
  return !toBoolean(meta.is_deleted) && !toBoolean(meta.deleted) && !safeText(meta.deleted_at);
}

type SelectionResult =
  | { status: 'matched'; task: ReconExecutionTask }
  | { status: 'ambiguous'; tasks: ReconExecutionTask[] }
  | { status: 'missing' };

function selectRunPlan(question: string, tasks: ReconExecutionTask[]): SelectionResult {
  const hasSpecificScope = hasQuestionSpecificScope(question);

  const ranked = tasks
    .map((task) => ({ task, ...scoreTaskMatch(question, task) }))
    .filter((item) => item.score > 0 && (!hasSpecificScope || item.strongScore > 0))
    .sort((left, right) => right.score - left.score);
  const [top, second] = ranked;
  if (!top) {
    return { status: 'missing' };
  }
  if (second && top.score === second.score) {
    return {
      status: 'ambiguous',
      tasks: ranked.filter((item) => item.score === top.score).map((item) => item.task),
    };
  }
  return { status: 'matched', task: top.task };
}

function scoreTaskMatch(question: string, task: ReconExecutionTask): {
  score: number;
  strongScore: number;
} {
  const questionNorm = normalizeText(question);
  const planCodeNorm = normalizeText(task.planCode);
  const planNameNorm = normalizeText(task.planName);
  const schemeCodeNorm = normalizeText(task.schemeCode || '');
  const target = buildTaskSearchText(task);
  let strongScore = 0;
  let weakScore = 0;

  if (planCodeNorm && questionNorm.includes(planCodeNorm)) strongScore += 100;
  if (planNameNorm && questionNorm.includes(planNameNorm)) strongScore += 100;
  if (schemeCodeNorm && questionNorm.includes(schemeCodeNorm)) strongScore += 60;

  for (const term of PLATFORM_MATCH_TERMS) {
    const normalized = normalizeText(term);
    if (questionNorm.includes(normalized) && target.includes(normalized)) {
      strongScore += 12;
    }
  }

  for (const alias of extractTaskAliases(task)) {
    const normalized = normalizeText(alias);
    if (normalized && questionNorm.includes(normalized)) {
      strongScore += alias.length >= 4 ? 24 : 16;
    }
  }

  for (const hint of extractQuestionEntityHints(question)) {
    const normalized = normalizeText(hint);
    if (normalized && target.includes(normalized)) {
      strongScore += hint.length >= 4 ? 24 : 16;
    }
  }

  const taskKind = inferTaskBusinessKind(task);
  const questionKinds = inferQuestionBusinessKinds(question);
  if (taskKind === 'fund' && questionKinds.has('fund')) weakScore += 10;
  if (taskKind === 'order' && questionKinds.has('order')) weakScore += 6;
  if (taskKind === 'ad' && questionKinds.has('ad')) weakScore += 6;

  for (const term of extractMatchTerms(question)) {
    const normalized = normalizeText(term);
    if (target.includes(normalized)) {
      weakScore += term.length >= 3 ? 2 : 1;
    }
  }

  return {
    score: strongScore * 10 + weakScore,
    strongScore,
  };
}

function extractMatchTerms(text: string): string[] {
  const terms = new Set<string>();
  const normalized = normalizeText(text);
  for (const term of DOMAIN_MATCH_TERMS) {
    if (normalized.includes(normalizeText(term)) && !GENERIC_MATCH_TERMS.has(term)) {
      terms.add(term);
    }
  }
  for (const token of text.split(/[^A-Za-z0-9_\u4e00-\u9fa5]+/u)) {
    const trimmed = token.trim();
    if (trimmed.length >= 2 && !GENERIC_MATCH_TERMS.has(trimmed)) {
      terms.add(trimmed);
    }
  }
  return [...terms];
}

function buildTaskSearchText(task: ReconExecutionTask): string {
  return normalizeText([
    task.planCode,
    task.planName,
    task.schemeCode || '',
    safeJson(task.raw),
  ].join(' '));
}

function extractTaskAliases(task: ReconExecutionTask): string[] {
  const aliases = new Set<string>();
  const subject = extractTaskSubject(task.planName || task.planCode);
  addAlias(aliases, subject);
  for (const length of [2, 3, 4, 6]) {
    if (subject.length >= length) {
      addAlias(aliases, subject.slice(0, length));
    }
  }
  for (const term of DOMAIN_MATCH_TERMS) {
    const normalized = normalizeText(term);
    if (!GENERIC_MATCH_TERMS.has(term) && buildTaskSearchText(task).includes(normalized)) {
      addAlias(aliases, term);
    }
  }
  return [...aliases];
}

function addAlias(aliases: Set<string>, value: string): void {
  const alias = value.trim();
  if (alias.length < 2 || GENERIC_ALIAS_TERMS.has(alias) || GENERIC_MATCH_TERMS.has(alias)) {
    return;
  }
  aliases.add(alias);
}

function extractTaskSubject(name: string): string {
  return name
    .replace(/(?:订单|资金|广告|投放|收支|账单|账面)?对账.*$/u, '')
    .replace(/[-_]*(?:店铺订单|订单|收支明细|收支账单|账单|账面|资金|广告|投放)$/u, '')
    .trim();
}

function hasQuestionSpecificScope(question: string): boolean {
  return extractQuestionEntityHints(question).length > 0
    || PLATFORM_MATCH_TERMS.some((term) => normalizeText(question).includes(normalizeText(term)));
}

function extractQuestionEntityHints(question: string): string[] {
  let text = question
    .replace(/\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}日?/g, ' ')
    .replace(/\d{1,2}[-/.]\d{1,2}/g, ' ')
    .replace(/\d{1,2}月\d{1,2}日?/g, ' ')
    .replace(/\d{1,2}月/g, ' ');
  for (const word of [...QUESTION_ENTITY_STOP_WORDS, ...PLATFORM_MATCH_TERMS]) {
    text = text.replace(new RegExp(escapeRegExp(word), 'g'), ' ');
  }
  return Array.from(text.matchAll(/[A-Za-z0-9_\u4e00-\u9fa5]{2,}/gu))
    .map((match) => match[0].trim())
    .filter((value) => value.length >= 2 && !GENERIC_ALIAS_TERMS.has(value));
}

type BusinessKind = 'fund' | 'order' | 'ad' | 'unknown';

function inferTaskBusinessKind(task: ReconExecutionTask): BusinessKind {
  const target = buildTaskSearchText(task);
  if (/资金|账单|账面|收支|货款|回款|实收|打款|结算/u.test(target)) return 'fund';
  if (/广告|投放/u.test(target)) return 'ad';
  if (/订单/u.test(target)) return 'order';
  return 'unknown';
}

function inferQuestionBusinessKinds(question: string): Set<BusinessKind> {
  const normalized = normalizeText(question);
  const kinds = new Set<BusinessKind>();
  if (/账单|账面|资金|收支|货款|回款|实收|打款|结算|支付宝|微信|银行/u.test(normalized)) {
    kinds.add('fund');
  }
  if (/广告|投放/u.test(normalized)) kinds.add('ad');
  if (/订单/u.test(normalized) && !kinds.has('fund')) kinds.add('order');
  return kinds;
}

function safeJson(value: unknown): string {
  try {
    return JSON.stringify(value || {});
  } catch {
    return '';
  }
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function buildChatReconRunContext(input: {
  question: string;
  start: string;
  endExclusive: string;
  dateBasis: string;
  now?: Date;
}): Record<string, unknown> {
  return {
    trigger_type: 'chat',
    entry_mode: 'dataset',
    source: 'enterprise_ai_chat',
    skip_collection: true,
    collection_policy: 'skip',
    question: input.question,
    date_basis: input.dateBasis,
    date_range: {
      start: input.start,
      end_exclusive: input.endExclusive,
      end_inclusive: formatInclusiveEnd(input.endExclusive),
    },
    requested_at: (input.now || new Date()).toISOString(),
  };
}

async function waitForRunResults(input: {
  authToken: string;
  executionClient: ReconExecutionClient;
  enqueueResults: ReconExecutionEnqueueResult[];
  pollIntervalMs: number;
  pollTimeoutMs: number;
  onProgress?: (event: { text: string }) => void;
}): Promise<Array<ReconExecutionRun | null>> {
  const startedAt = Date.now();
  let nextProgressAt = startedAt + Math.max(input.pollIntervalMs, 1000);

  while (Date.now() - startedAt <= input.pollTimeoutMs) {
    const runs = await Promise.all(input.enqueueResults.map((result) =>
      input.executionClient.findRunByQueueJobId({
        authToken: input.authToken,
        jobId: result.jobId,
        runPlanCode: result.runPlanCode,
      }),
    ));
    if (runs.every((run) => run && isTerminalRun(run))) {
      return runs;
    }
    if (Date.now() >= nextProgressAt) {
      input.onProgress?.({ text: '核对仍在执行，继续等待结果' });
      nextProgressAt = Date.now() + Math.max(input.pollIntervalMs, 1000);
    }
    await delay(input.pollIntervalMs);
  }

  return Promise.all(input.enqueueResults.map((result) =>
    input.executionClient.findRunByQueueJobId({
      authToken: input.authToken,
      jobId: result.jobId,
      runPlanCode: result.runPlanCode,
    }),
  ));
}

function renderCompletedAnswer(input: {
  task: ReconExecutionTask;
  start: string;
  endExclusive: string;
  runs: ReconExecutionRun[];
}): string {
  const diffAmount = summarizeDiffAmount(input.runs);
  const anomalyCount = input.runs.reduce((total, run) => total + run.anomalyCount, 0);
  return [
    `核对完成：${displayTaskSubject(input.task)} ${input.start} 至 ${formatInclusiveEnd(input.endExclusive)} 的订单数据和账面数据已核对。`,
    `结果：差异 ${formatAmount(diffAmount)}，异常 ${anomalyCount} 笔。`,
    anomalyCount > 0 ? '建议继续查看异常明细，优先处理金额不一致或缺失的订单。' : '未发现异常差异。',
  ].join('\n');
}

function renderWaitingDataAnswer(input: {
  task: ReconExecutionTask;
  start: string;
  endExclusive: string;
}): string {
  return [
    `暂时无法完成核对：${displayTaskSubject(input.task)} ${input.start} 至 ${formatInclusiveEnd(input.endExclusive)} 的订单数据或账面数据还不完整。`,
    '本次只执行核对，不会自动发起采集；请等采集任务完成后再核对。',
  ].join('\n');
}

function renderFailedAnswer(input: {
  task: ReconExecutionTask;
  start: string;
  endExclusive: string;
  run: ReconExecutionRun;
}): string {
  return [
    `核对失败：${displayTaskSubject(input.task)} ${input.start} 至 ${formatInclusiveEnd(input.endExclusive)} 未能完成。`,
    `原因：${input.run.failedReason || input.run.failedStage || '执行失败'}。`,
  ].join('\n');
}

function renderStillRunningAnswer(input: {
  task: ReconExecutionTask;
  start: string;
  endExclusive: string;
}): string {
  return [
    `已开始核对：${displayTaskSubject(input.task)} ${input.start} 至 ${formatInclusiveEnd(input.endExclusive)} 的订单数据和账面数据正在执行中。`,
    '当前还没有产出最终结果，请稍后再问同一日期的核对结果。',
  ].join('\n');
}

function renderAmbiguousPlanAnswer(input: {
  start: string;
  endExclusive: string;
  tasks: ReconExecutionTask[];
}): string {
  const planLines = input.tasks
    .slice(0, 10)
    .map((task) => `- ${task.planName || task.planCode}（${task.planCode}）`);
  return [
    `${input.start} 至 ${formatInclusiveEnd(input.endExclusive)} 找到多个可执行的核对任务，请补充要核对的是订单、资金、广告还是其他口径。`,
    ...planLines,
  ].join('\n');
}

function renderNoMatchingPlanAnswer(input: {
  start: string;
  endExclusive: string;
  tasks: ReconExecutionTask[];
}): string {
  const planLines = input.tasks
    .slice(0, 10)
    .map((task) => `- ${task.planName || task.planCode}（${task.planCode}）`);
  return [
    `${input.start} 至 ${formatInclusiveEnd(input.endExclusive)} 没有匹配到明确的可执行核对任务。`,
    '请补充店铺、平台、渠道或核对口径，例如“核对万游 2026-06-08 的订单和账面数据”。',
    '当前可执行任务：',
    ...planLines,
  ].join('\n');
}

function isTerminalRun(run: ReconExecutionRun): boolean {
  return isSuccessfulRun(run) || isFailedRun(run) || isWaitingDataRun(run);
}

function isSuccessfulRun(run: ReconExecutionRun): boolean {
  return ['success', 'partial_success', 'skipped', 'completed', 'complete'].includes(
    normalizeText(run.executionStatus),
  );
}

function isFailedRun(run: ReconExecutionRun): boolean {
  return ['failed', 'failure', 'error'].includes(normalizeText(run.executionStatus));
}

function isWaitingDataRun(run: ReconExecutionRun): boolean {
  const status = normalizeText(run.executionStatus);
  const failedStage = normalizeText(run.failedStage);
  const failedReason = normalizeText(run.failedReason);
  return status === 'waiting_data'
    || status === 'data_waiting'
    || failedStage === 'data_waiting'
    || /数据未就绪|暂无采集记录|请先采集数据|数据采集/.test(failedReason);
}

function summarizeDiffAmount(runs: ReconExecutionRun[]): number {
  return runs.reduce((total, run) => {
    const summary = run.reconResultSummary;
    return total + toNumber(
      summary.diff_amount_total
      || summary.diffAmountTotal
      || summary.total_diff_amount
      || summary.totalDiffAmount
      || summary.diff_amount
      || summary.diffAmount
      || 0,
    );
  }, 0);
}

function displayTaskSubject(task: ReconExecutionTask): string {
  const name = task.planName || task.planCode;
  const match = name.match(/^[\u4e00-\u9fa5A-Za-z0-9]+/u);
  return match?.[0] || name;
}

function toNumber(value: unknown): number {
  if (typeof value === 'number') return Number.isFinite(value) ? value : 0;
  const parsed = Number(String(value ?? '').replace(/,/g, ''));
  return Number.isFinite(parsed) ? parsed : 0;
}

function formatAmount(value: number): string {
  return value.toFixed(2);
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, Math.max(0, ms));
  });
}

function enumerateBizDates(start: string, endExclusive: string): string[] {
  const dates: string[] = [];
  let cursor = start;
  while (cursor < endExclusive) {
    dates.push(cursor);
    cursor = addDays(cursor, 1);
    if (dates.length > 366) break;
  }
  return dates;
}

function formatInclusiveEnd(endExclusive: string): string {
  return addDays(endExclusive, -1);
}

function addDays(date: string, days: number): string {
  const value = new Date(`${date}T00:00:00.000Z`);
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function firstRecord(...values: unknown[]): Record<string, unknown> {
  for (const value of values) {
    const record = asRecord(value);
    if (Object.keys(record).length > 0) return record;
  }
  return {};
}

function safeText(value: unknown): string {
  return value === null || value === undefined ? '' : String(value).trim();
}

function toBoolean(value: unknown): boolean {
  if (typeof value === 'boolean') return value;
  const text = safeText(value).toLowerCase();
  return text === 'true' || text === '1' || text === 'yes';
}

function normalizeText(value: string): string {
  return value.replace(/\s+/g, '').toLowerCase();
}
