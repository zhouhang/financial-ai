import { describe, expect, it } from 'vitest';

import { answerChatReconciliation } from './legacy/chatReconciliation.js';
import type {
  ReconExecutionClient,
  ReconExecutionEnqueueInput,
  ReconExecutionFindRunInput,
  ReconExecutionListInput,
  ReconExecutionRun,
  ReconExecutionTask,
} from './legacy/chatReconciliation.js';

class FakeReconExecutionClient implements ReconExecutionClient {
  public listCalls: ReconExecutionListInput[] = [];
  public enqueueCalls: ReconExecutionEnqueueInput[] = [];
  public findRunCalls: ReconExecutionFindRunInput[] = [];

  constructor(
    private readonly tasks: ReconExecutionTask[],
    private readonly runs: Array<ReconExecutionRun | null> = [],
  ) {}

  async listRunPlans(input: ReconExecutionListInput): Promise<ReconExecutionTask[]> {
    this.listCalls.push(input);
    return this.tasks;
  }

  async enqueueRunPlan(input: ReconExecutionEnqueueInput) {
    this.enqueueCalls.push(input);
    return {
      queued: true,
      runPlanCode: input.runPlanCode,
      jobId: `job-${this.enqueueCalls.length}`,
      message: '对账任务已进入执行队列，请稍后查询运行结果',
    };
  }

  async findRunByQueueJobId(input: ReconExecutionFindRunInput): Promise<ReconExecutionRun | null> {
    this.findRunCalls.push(input);
    return this.runs.shift() ?? null;
  }
}

const task = (overrides: Partial<ReconExecutionTask>): ReconExecutionTask => ({
  planCode: 'WAN_YOU_ORDER_LEDGER',
  planName: '万游订单-账面对账',
  schemeCode: 'WAN_YOU',
  isEnabled: true,
  raw: {},
  ...overrides,
});

describe('legacy deterministic chat reconciliation helper', () => {
  it('returns not handled for non-reconciliation questions', async () => {
    const executionClient = new FakeReconExecutionClient([]);

    const response = await answerChatReconciliation({
      companyId: 'company-1',
      authToken: 'token-1',
      question: '这个月收入多少',
      executionClient,
      now: new Date('2026-07-07T12:00:00+08:00'),
    });

    expect(response.handled).toBe(false);
    expect(executionClient.listCalls).toHaveLength(0);
    expect(executionClient.enqueueCalls).toHaveLength(0);
  });

  it('asks for an explicit date range before calling a reconciliation plan', async () => {
    const executionClient = new FakeReconExecutionClient([]);

    const response = await answerChatReconciliation({
      companyId: 'company-1',
      authToken: 'token-1',
      question: '帮我做订单和收支明细对账',
      executionClient,
      now: new Date('2026-07-07T12:00:00+08:00'),
    });

    expect(response.handled).toBe(true);
    expect(response.answer).toContain('请补充明确的对账时间范围');
    expect(executionClient.listCalls).toHaveLength(0);
    expect(executionClient.enqueueCalls).toHaveLength(0);
  });

  it('starts the matching reconciliation plan for ecommerce shorthand month-day input', async () => {
    const executionClient = new FakeReconExecutionClient([
      task({ planCode: 'WAN_YOU_ORDER_LEDGER', planName: '万游订单-账面对账' }),
      task({ planCode: 'OTHER_SHOP_LEDGER', planName: '其他店铺订单-账面对账' }),
    ], [
      {
        id: 'run-001',
        executionStatus: 'success',
        failedStage: '',
        failedReason: '',
        anomalyCount: 1,
        reconResultSummary: {
          diff_amount_total: '-10.00',
        },
      },
    ]);
    const progressEvents: string[] = [];

    const response = await answerChatReconciliation({
      companyId: 'company-1',
      authToken: 'token-1',
      question: '把万游6-8的订单数据和账面数据进行核对',
      executionClient,
      now: new Date('2026-07-07T12:00:00+08:00'),
      pollIntervalMs: 1,
      pollTimeoutMs: 5,
      onProgress: (event) => progressEvents.push(event.text),
    });

    expect(response).toMatchObject({ handled: true });
    expect(response.answer).toContain('核对完成');
    expect(response.answer).toContain('万游');
    expect(response.answer).toContain('2026-06-08');
    expect(response.answer).toContain('差异 -10.00');
    expect(response.answer).toContain('异常 1');
    expect(response.answer).not.toContain('对账方案');
    expect(response.answer).not.toContain('队列任务');
    expect(response.answer).not.toContain('对账中心');
    expect(response.answer).not.toContain('没有找到已完成的对账结果');
    expect(progressEvents).toContain('已开始核对，正在等待执行结果');
    expect(executionClient.listCalls).toEqual([
      {
        authToken: 'token-1',
        includeDisabled: false,
        limit: 100,
        offset: 0,
      },
    ]);
    expect(executionClient.enqueueCalls).toEqual([
      expect.objectContaining({
        authToken: 'token-1',
        companyId: 'company-1',
        runPlanCode: 'WAN_YOU_ORDER_LEDGER',
        bizDate: '2026-06-08',
        triggerMode: 'chat',
      }),
    ]);
    expect(executionClient.enqueueCalls[0]?.runContext).toMatchObject({
      trigger_type: 'chat',
      entry_mode: 'dataset',
      source: 'enterprise_ai_chat',
      skip_collection: true,
      collection_policy: 'skip',
      date_range: {
        start: '2026-06-08',
        end_exclusive: '2026-06-09',
      },
    });
    expect(executionClient.findRunCalls).toEqual([
      {
        authToken: 'token-1',
        jobId: 'job-1',
        runPlanCode: 'WAN_YOU_ORDER_LEDGER',
      },
    ]);
  });

  it('does not hijack non-execution questions that merely mention reconciliation', async () => {
    const executionClient = new FakeReconExecutionClient([
      task({ planCode: 'WAN_YOU_ORDER_LEDGER', planName: '万游订单-账面对账' }),
    ]);

    const response = await answerChatReconciliation({
      companyId: 'company-1',
      authToken: 'token-1',
      question: '订单对账功能怎么收费，和八爪鱼电商有什么区别',
      executionClient,
      now: new Date('2026-07-07T12:00:00+08:00'),
    });

    expect(response.handled).toBe(false);
    expect(executionClient.listCalls).toHaveLength(0);
    expect(executionClient.enqueueCalls).toHaveLength(0);
  });

  it('does not hijack 请问 informational reconciliation questions', async () => {
    const executionClient = new FakeReconExecutionClient([
      task({ planCode: 'WAN_YOU_ORDER_LEDGER', planName: '万游订单-账面对账' }),
    ]);

    const response = await answerChatReconciliation({
      companyId: 'company-1',
      authToken: 'token-1',
      question: '请问订单和账单怎么对账',
      executionClient,
      now: new Date('2026-07-07T12:00:00+08:00'),
    });

    expect(response.handled).toBe(false);
    expect(executionClient.listCalls).toHaveLength(0);
    expect(executionClient.enqueueCalls).toHaveLength(0);
  });

  it('does not start the only enabled plan when the question names another shop or platform', async () => {
    const executionClient = new FakeReconExecutionClient([
      task({ planCode: 'WAN_YOU_FUNDS', planName: '万游引力数娱资金对账' }),
    ]);

    const response = await answerChatReconciliation({
      companyId: 'company-1',
      authToken: 'token-1',
      question: '将博宽拼多多店铺6-10订单与账单进行对账',
      executionClient,
      now: new Date('2026-07-07T12:00:00+08:00'),
      pollIntervalMs: 1,
      pollTimeoutMs: 1,
    });

    expect(response.handled).toBe(true);
    expect(response.answer).toContain('没有匹配到明确的可执行核对任务');
    expect(response.answer).not.toContain('已开始核对');
    expect(response.answer).not.toContain('核对失败');
    expect(executionClient.enqueueCalls).toHaveLength(0);
  });

  it('renders data-not-ready runs as waiting for data instead of failed auto-collection guidance', async () => {
    const executionClient = new FakeReconExecutionClient([
      task({ planCode: 'WAN_YOU_FUNDS', planName: '万游引力数娱资金对账' }),
    ], [
      {
        id: 'run-waiting-data',
        executionStatus: 'failed',
        failedStage: 'check_dataset_ready',
        failedReason: '数据未就绪，无法执行对账：万游-店铺订单（暂无采集记录，请先采集数据）。请先在数据连接中完成业务日期 2026-06-10 的数据采集，或等待自动采集成功后重试。',
        anomalyCount: 0,
        reconResultSummary: {},
      },
    ]);

    const response = await answerChatReconciliation({
      companyId: 'company-1',
      authToken: 'token-1',
      question: '把万游6-10的订单数据和账面数据进行核对',
      executionClient,
      now: new Date('2026-07-07T12:00:00+08:00'),
      pollIntervalMs: 1,
      pollTimeoutMs: 5,
    });

    expect(response.handled).toBe(true);
    expect(response.answer).toContain('暂时无法完成核对');
    expect(response.answer).not.toContain('核对失败');
    expect(response.answer).not.toContain('自动采集');
  });

  it('asks the user to disambiguate when multiple reconciliation plans match', async () => {
    const executionClient = new FakeReconExecutionClient([
      task({ planCode: 'WAN_YOU_ORDER_LEDGER', planName: '万游订单-账面对账' }),
      task({ planCode: 'WAN_YOU_AD_LEDGER', planName: '万游广告账面对账' }),
    ]);

    const response = await answerChatReconciliation({
      companyId: 'company-1',
      authToken: 'token-1',
      question: '核对2026年6月万游账面数据',
      executionClient,
      now: new Date('2026-07-07T12:00:00+08:00'),
    });

    expect(response.handled).toBe(true);
    expect(response.answer).toContain('找到多个可执行的核对任务');
    expect(response.answer).toContain('WAN_YOU_ORDER_LEDGER');
    expect(response.answer).toContain('WAN_YOU_AD_LEDGER');
    expect(executionClient.enqueueCalls).toHaveLength(0);
  });

  it('reports missing callable plans instead of looking for completed results', async () => {
    const executionClient = new FakeReconExecutionClient([]);

    const response = await answerChatReconciliation({
      companyId: 'company-1',
      authToken: 'token-1',
      question: '核对2026年6月订单和收支差异',
      executionClient,
      now: new Date('2026-07-07T12:00:00+08:00'),
    });

    expect(response.handled).toBe(true);
    expect(response.answer).toContain('没有找到可执行的核对任务');
    expect(response.answer).not.toContain('没有找到已完成的对账结果');
    expect(executionClient.enqueueCalls).toHaveLength(0);
  });
});
