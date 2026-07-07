import type { CompanyDataContextPack } from '../context/companyDataContextTypes.js';
import {
  DEFAULT_DIFF_POLICY,
  type AnswerRiskPlan,
  type RequiredTrustCheck,
} from './types.js';
import { extractAnalysisScope } from './scopeExtractor.js';

const RECON_WORDS = /核对|对账|差异|是否一致|为什么不一致|校验|验证/;
const PROFIT_WORDS = /利润|毛利|净利润|亏损|成本|费用率|毛利率/;
// 成本类问题需要额外规划 metric_cost_anchor（指标口径绑定校验），与更宽泛的 PROFIT_WORDS 分开判定。
const COST_WORDS = /成本|COGS|毛利|利润/i;
const DECISION_WORDS = /哪个.*(关|停|投)|不赚钱|投不投|异常|下降原因|增长原因/;
const REFUND_WORDS = /退款|退货|refund/i;
const REVENUE_WORDS = /收入|销售额|实收|实付|货款|GMV|成交额|revenue|income|sales/i;
const DETAIL_WORDS = /明细|订单|列表|最高|最低|top|前\d+/i;

export function classifyQuestionRisk(input: {
  question: string;
  companyDataContext: CompanyDataContextPack | null;
  now?: Date;
}): AnswerRiskPlan {
  const question = input.question.trim();
  const reasons: string[] = [];
  const analysisScope = extractAnalysisScope({
    question,
    companyDataContext: input.companyDataContext,
    now: input.now,
  });

  if (PROFIT_WORDS.test(question) && hasBlockingProfitGap(input.companyDataContext)) {
    return {
      riskLevel: 'blocked',
      topic: 'profit',
      defaultDateBasis: analysisScope.dateBasis,
      analysisScope,
      requiredChecks: ['cost_fee_coverage_anchor'],
      diffPolicy: DEFAULT_DIFF_POLICY,
      reasons: ['问题要求完整利润，但当前公司数据上下文存在成本或费用缺口'],
      blockedReason: '完整利润所需的成本、费用或分摊数据未完整接入',
    };
  }

  if (REFUND_WORDS.test(question) && RECON_WORDS.test(question)) {
    reasons.push('问题包含退款对账或退款差异校验意图');
    return plan('high', 'refund', ['order_refund_anchor', 'bill_refund_anchor'], reasons, analysisScope);
  }

  if (RECON_WORDS.test(question)) {
    reasons.push('问题包含对账或差异校验意图');
    return plan('high', 'reconciliation', ['order_revenue_anchor', 'bill_revenue_anchor'], reasons, analysisScope);
  }

  if (PROFIT_WORDS.test(question)) {
    reasons.push('问题涉及利润、成本、费用或毛利率');
    const requiredChecks: RequiredTrustCheck[] = [
      'order_revenue_anchor',
      'bill_revenue_anchor',
      'cost_fee_coverage_anchor',
    ];
    if (COST_WORDS.test(question)) {
      reasons.push('问题涉及成本口径，追加指标绑定 anchor 校验');
      requiredChecks.push('metric_cost_anchor');
    }
    return plan('high', 'profit', requiredChecks, reasons, analysisScope);
  }

  if (DECISION_WORDS.test(question)) {
    reasons.push('问题会影响经营决策');
    return plan('high', 'decision', ['order_revenue_anchor', 'bill_revenue_anchor'], reasons, analysisScope);
  }

  if (DETAIL_WORDS.test(question)) {
    reasons.push('问题偏明细查询或排行，不做金额交叉校验背书');
    return plan('low', 'detail_lookup', [], reasons, analysisScope);
  }

  if (REFUND_WORDS.test(question)) {
    reasons.push('问题涉及退款金额');
    return plan('medium', 'refund', ['order_refund_anchor', 'bill_refund_anchor'], reasons, analysisScope);
  }

  if (REVENUE_WORDS.test(question)) {
    reasons.push('问题涉及收入金额');
    return plan('medium', 'revenue', ['order_revenue_anchor', 'bill_revenue_anchor'], reasons, analysisScope);
  }

  return plan('low', 'general', [], ['未命中高风险财务口径词'], analysisScope);
}

function plan(
  riskLevel: AnswerRiskPlan['riskLevel'],
  topic: AnswerRiskPlan['topic'],
  requiredChecks: RequiredTrustCheck[],
  reasons: string[],
  analysisScope: AnswerRiskPlan['analysisScope'],
): AnswerRiskPlan {
  return {
    riskLevel,
    topic,
    defaultDateBasis: analysisScope.dateBasis,
    analysisScope,
    requiredChecks,
    diffPolicy: DEFAULT_DIFF_POLICY,
    reasons,
  };
}

function hasBlockingProfitGap(pack: CompanyDataContextPack | null): boolean {
  if (!pack) return false;
  return pack.dataGaps.some((gap) =>
    gap.type === 'missing_metric' &&
    /完整成本|成本|平台费|费用|净利润/.test(`${gap.metric} ${gap.message}`),
  );
}
