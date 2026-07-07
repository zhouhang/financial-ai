import type { EnumerationDatasetFact, TrustReport } from './types.js';

export function applyAnswerPolicy(candidateAnswer: string, report: TrustReport | null): string {
  const answer = applyAnswerPolicyBase(candidateAnswer, report);
  if (report && missingCostCaliber(report)) {
    return `${answer}\n\n该数据范围内无可信成本口径，本次未做成本校验。`;
  }
  return answer;
}

function applyAnswerPolicyBase(candidateAnswer: string, report: TrustReport | null): string {
  if (!report || report.answerPolicy === 'pass') {
    return candidateAnswer.trim();
  }
  if (report.answerPolicy === 'block_definitive_answer') {
    return buildRedAnswer(report);
  }
  if (report.answerPolicy === 'downgrade_to_connected_scope') {
    return buildBlockedProfitAnswer(report);
  }
  if (report.answerPolicy === 'verification_unavailable') {
    return `${candidateAnswer.trim()}\n\n可信度说明：本次自动交叉校验未完成，主结果来自当前已接入数据。用于经营趋势判断可以参考；用于结算或财务确认前，请再核对关键入账金额。`;
  }
  if (report.answerPolicy === 'single_source_note') {
    return `${candidateAnswer.trim()}\n\n可信度说明：本次结果仅基于单一数据源统计${scopeWindowText(report)}，未能与第二数据源交叉核对。用于经营参考可以；用于结算或财务确认前，建议接入或核对对应的入账/账单数据。`;
  }
  return `${candidateAnswer.trim()}\n\n${buildTrustNote(report)}`;
}

// 成本类问题（requiredChecks 含 metric_cost_anchor）但目标数据集无 cogs 绑定时，
// planner 不会产出该 anchor（不猜测口径）——此时必须显式声明未做成本校验，而不是沉默略过。
function missingCostCaliber(report: TrustReport): boolean {
  return (
    report.riskPlan.requiredChecks.includes('metric_cost_anchor') &&
    report.anchors.every((anchor) => anchor.check !== 'metric_cost_anchor')
  );
}

function buildBlockedProfitAnswer(report: TrustReport): string {
  const reason = report.riskPlan.blockedReason || '完整净利润所需数据尚未完整接入';
  return [
    '不能计算完整净利润。',
    '',
    `原因：${reason}。`,
    '',
    '当前可以回答已接入数据范围内的收入、退款、费用或毛利线索，但不能把这些结果包装成公司完整净利润。需要补齐成本、平台费、推广费、人工、税费或分摊成本后，再做完整利润判断。',
  ].join('\n');
}

function buildTrustNote(report: TrustReport): string {
  const check = report.checks[0];
  if (!check) {
    return '可信度说明：本次问题未发现需要展示的自动交叉校验差异。';
  }
  const diff = Math.abs(check.diffAmount ?? 0);
  const rate = Math.abs(check.diffRate ?? 0) * 100;
  const effectiveScope = report.anchors[0]?.scope ?? report.riskPlan.analysisScope;
  const levelText = check.status === 'green'
    ? '属于极小差异，不影响本期间判断'
    : effectiveScope.scopeConfidence === 'partial'
      ? '仅代表已接入数据范围，不能背书完整期间'
      : '存在一定差异，需要结合口径查看';
  return `可信度说明：已按入账口径做自动交叉校验${scopeWindowText(report)}，${check.leftLabel}与${check.rightLabel}差异 ${formatMoney(diff)} 元，差异率约 ${formatRate(rate)}%，${levelText}。`;
}

function scopeWindowText(report: TrustReport): string {
  const effectiveScope = report.anchors[0]?.scope ?? report.riskPlan.analysisScope;
  const range = effectiveScope.dateRange;
  if (!range) return '（全量累计口径）';
  const coverageNote = effectiveScope.scopeConfidence === 'partial' && effectiveScope.notes.length
    ? `；${effectiveScope.notes.at(-1)}`
    : '';
  return `（校验窗口 ${range.start} 至 ${range.endExclusive} 前一日${coverageNote}）`;
}

function buildRedAnswer(report: TrustReport): string {
  const check = report.checks[0];
  if (!check) {
    return '发现明显口径差异，暂不建议直接采用单一结论。请先确认数据覆盖范围和时间口径。';
  }
  return [
    '发现明显口径差异，暂不建议直接采用单一结论。',
    '',
    `按${check.leftLabel}，金额为 ${formatMoney(check.leftAmount)} 元；按${check.rightLabel}，金额为 ${formatMoney(check.rightAmount)} 元，两者差异 ${formatMoney(Math.abs(check.diffAmount ?? 0))} 元，差异率约 ${formatRate(Math.abs(check.diffRate ?? 0) * 100)}%。`,
    '',
    '当前可以确认的是两种口径下的结果不一致；用于结算、利润分析或经营决策前，需要先确认收支明细是否完整，以及本题应采用订单口径还是入账口径。',
  ].join('\n');
}

function formatMoney(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '不可用';
  return value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function formatRate(value: number): string {
  return value.toLocaleString('en-US', { minimumFractionDigits: 3, maximumFractionDigits: 3 });
}

export function appendEnumerationCorrection(
  answer: string,
  missing: EnumerationDatasetFact[],
): string {
  if (missing.length === 0) return answer;
  const lines = [
    '> ⚠️ 数据完整性更正：以下数据集在本时间窗内有数据，但上文未纳入，请一并考虑：',
    ...missing.map((d) => `> - ${d.datasetName}：${d.rowCount} 条记录（业务日期至 ${d.maxBizDate ?? '未知'}）`),
    '',
  ];
  return `${lines.join('\n')}\n${answer}`;
}
