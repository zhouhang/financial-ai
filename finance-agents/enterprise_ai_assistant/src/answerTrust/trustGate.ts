import type { InternalQueryGateway } from '../internalServer.js';
import { planTrustAnchors } from './anchorPlanner.js';
import { classifyDifference } from './diffPolicy.js';
import type { AnchorRunResult, TrustGateInput, TrustReport } from './types.js';

export class AnswerTrustService {
  constructor(private readonly deps: {
    queryGateway: InternalQueryGateway;
    timeoutMs: number;
  }) {}

  async evaluate(input: TrustGateInput): Promise<TrustReport> {
    if (input.riskPlan.riskLevel === 'low') {
      return {
        status: 'green',
        verificationStatus: 'not_required',
        riskPlan: input.riskPlan,
        checks: [],
        anchors: [],
        answerPolicy: 'pass',
        generatedAt: new Date().toISOString(),
      };
    }

    if (input.riskPlan.riskLevel === 'blocked') {
      return {
        status: 'blocked',
        verificationStatus: 'completed',
        riskPlan: input.riskPlan,
        checks: [],
        anchors: [],
        answerPolicy: 'downgrade_to_connected_scope',
        generatedAt: new Date().toISOString(),
      };
    }

    const anchors = planTrustAnchors({
      riskPlan: input.riskPlan,
      companyDataContext: input.companyDataContext,
      question: input.question,
    });

    if (anchors.length === 0) {
      return {
        status: 'unavailable',
        verificationStatus: 'unavailable',
        riskPlan: input.riskPlan,
        checks: [],
        anchors: [],
        answerPolicy: 'verification_unavailable',
        generatedAt: new Date().toISOString(),
      };
    }

    const anchorResults = await Promise.all(
      anchors.map(async (anchor): Promise<AnchorRunResult> => {
        try {
          const raw = await withTimeout(
            this.deps.queryGateway.runReadonlyQuery({
              companyId: input.companyId,
              sql: anchor.sql,
              params: anchor.params,
              // Kill the anchor query server-side at the same bound as the JS
              // race, so an over-budget anchor releases its pool connection
              // instead of holding it for the global statement_timeout.
              statementTimeoutMs: this.deps.timeoutMs,
            }),
            this.deps.timeoutMs,
          );
          const row = raw.rows[0] || {};
          const anchorRowCount = toNumber(row.row_count);
          return {
            id: anchor.id,
            check: anchor.check,
            label: anchor.label,
            status: 'completed',
            amount: toNumber(row.amount),
            rowCount: anchorRowCount ?? raw.rowCount,
            dateBasis: anchor.dateBasis,
            scope: anchor.scope,
            raw,
          };
        } catch (error) {
          return {
            id: anchor.id,
            check: anchor.check,
            label: anchor.label,
            status: 'unavailable',
            amount: null,
            rowCount: 0,
            dateBasis: anchor.dateBasis,
            scope: anchor.scope,
            errorMessage: error instanceof Error ? error.message : String(error),
          };
        }
      }),
    );

    const pair = selectComparisonPair(anchorResults, input.riskPlan);
    const leftAnchor = pair.left;
    const rightAnchor = pair.right;
    const completedPair = Boolean(
      leftAnchor?.status === 'completed' && rightAnchor?.status === 'completed',
    );
    const checks = completedPair
      ? [buildAmountCheck(pair.name, leftAnchor!, rightAnchor!, input.riskPlan)]
      : [];

    if (!completedPair) {
      const status = anchorResults.some((anchor) => anchor.status === 'completed')
        ? 'single_source'
        : 'unavailable';
      return {
        status,
        verificationStatus: status === 'single_source' ? 'single_source' : 'unavailable',
        riskPlan: input.riskPlan,
        checks,
        anchors: anchorResults,
        answerPolicy: policyForStatus(status),
        generatedAt: new Date().toISOString(),
      };
    }

    if (leftAnchor!.rowCount === 0 && rightAnchor!.rowCount === 0) {
      return {
        status: 'unavailable',
        verificationStatus: 'unavailable',
        riskPlan: input.riskPlan,
        checks: [],
        anchors: anchorResults,
        answerPolicy: policyForStatus('unavailable'),
        generatedAt: new Date().toISOString(),
      };
    }

    let status = checks[0]?.status || 'green';
    const verificationScope = leftAnchor!.scope;
    if (status === 'green' && verificationScope.scopeConfidence === 'unbounded') {
      status = 'yellow';
      checks[0].status = 'yellow';
      checks[0].likelyReason = '未能限定时间范围，本次为全量累计口径校验，不代表精确期间一致';
    }
    if (status === 'green' && verificationScope.scopeConfidence === 'partial') {
      status = 'yellow';
      checks[0].status = 'yellow';
      checks[0].likelyReason = '已接入数据覆盖不足，本次交叉校验仅代表当前已接入数据范围';
    }

    return {
      status,
      verificationStatus: 'completed',
      riskPlan: input.riskPlan,
      checks,
      anchors: anchorResults,
      answerPolicy: policyForStatus(status),
      generatedAt: new Date().toISOString(),
    };
  }
}

function selectComparisonPair(
  anchorResults: AnchorRunResult[],
  riskPlan: Pick<TrustGateInput['riskPlan'], 'requiredChecks'>,
): {
  name: string;
  left: AnchorRunResult | undefined;
  right: AnchorRunResult | undefined;
} {
  if (
    riskPlan.requiredChecks.includes('order_refund_anchor') ||
    riskPlan.requiredChecks.includes('bill_refund_anchor')
  ) {
    return {
      name: '订单退款 vs 收支明细退款',
      left: anchorResults.find((anchor) => anchor.check === 'order_refund_anchor'),
      right: anchorResults.find((anchor) => anchor.check === 'bill_refund_anchor'),
    };
  }
  return {
    name: '订单收入 vs 收支明细入账收入',
    left: anchorResults.find((anchor) => anchor.check === 'order_revenue_anchor'),
    right: anchorResults.find((anchor) => anchor.check === 'bill_revenue_anchor'),
  };
}

function buildAmountCheck(
  name: string,
  left: AnchorRunResult,
  right: AnchorRunResult,
  input: Pick<TrustGateInput['riskPlan'], 'diffPolicy'>,
) {
  const diff = classifyDifference({
    leftAmount: left.amount,
    rightAmount: right.amount,
    policy: input.diffPolicy,
  });
  return {
    name,
    leftLabel: left.label,
    rightLabel: right.label,
    leftAmount: left.amount,
    rightAmount: right.amount,
    diffAmount: diff.diffAmount,
    diffRate: diff.diffRate,
    dateBasis: right.dateBasis,
    status: diff.status,
    likelyReason: diff.status === 'green'
      ? '少量跨日入账或时间归属差异'
      : '需要确认收支明细完整性和时间口径',
  };
}

function policyForStatus(status: TrustReport['status']): TrustReport['answerPolicy'] {
  if (status === 'green') return 'append_note';
  if (status === 'yellow') return 'append_note';
  if (status === 'red') return 'block_definitive_answer';
  if (status === 'blocked') return 'downgrade_to_connected_scope';
  if (status === 'single_source') return 'single_source_note';
  return 'verification_unavailable';
}

async function withTimeout<T>(promise: Promise<T>, timeoutMs: number): Promise<T> {
  let timer: NodeJS.Timeout | undefined;
  try {
    return await Promise.race([
      promise,
      new Promise<T>((_, reject) => {
        timer = setTimeout(() => reject(new Error('trust gate anchor timed out')), timeoutMs);
      }),
    ]);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

function toNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}
