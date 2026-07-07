import type { CompanyDataContextDataset, CompanyDataContextPack } from '../context/companyDataContextTypes.js';
import { buildRefundAnchor } from './anchors/refundAnchors.js';
import { buildRevenueAnchor } from './anchors/revenueAnchors.js';
import { buildMetricAnchorSql } from './anchors/metricAnchor.js';
import { selectRefundField, selectRevenueField, type SelectedAnchorField } from './fieldSelectors.js';
import type { AnchorQueryPlan, AnswerRiskPlan, AnalysisScope } from './types.js';

export function planTrustAnchors(input: {
  riskPlan: AnswerRiskPlan;
  companyDataContext: CompanyDataContextPack | null;
  question: string;
}): AnchorQueryPlan[] {
  if (!input.companyDataContext || input.riskPlan.riskLevel === 'low') {
    return [];
  }

  const baseScope = input.riskPlan.analysisScope;
  const preferSettlementDate = baseScope.dateBasis !== 'order';
  const shopName = baseScope.shopFilter?.shopName ?? null;
  const anchors: AnchorQueryPlan[] = [];

  const orderRevenue = input.riskPlan.requiredChecks.includes('order_revenue_anchor')
    ? selectRevenueField({ pack: input.companyDataContext, sourceKind: 'order', preferSettlementDate, shopName })
    : null;
  const billRevenue = input.riskPlan.requiredChecks.includes('bill_revenue_anchor')
    ? selectRevenueField({ pack: input.companyDataContext, sourceKind: 'bill', preferSettlementDate, shopName })
    : null;
  const safeBillRevenue = billRevenue && hasBillRevenueCategoryFilters(billRevenue)
    ? billRevenue
    : null;
  const orderRefund = input.riskPlan.requiredChecks.includes('order_refund_anchor')
    ? selectRefundField({ pack: input.companyDataContext, sourceKind: 'order', preferSettlementDate, shopName })
    : null;
  const billRefund = input.riskPlan.requiredChecks.includes('bill_refund_anchor')
    ? selectRefundField({ pack: input.companyDataContext, sourceKind: 'bill', preferSettlementDate, shopName })
    : null;
  const selectedFields = [orderRevenue, safeBillRevenue, orderRefund, billRefund].filter(
    (field): field is SelectedAnchorField => Boolean(field),
  );
  const scope = resolveAnchorScope(baseScope, selectedFields);

  if (orderRevenue) {
    anchors.push(buildRevenueAnchor({
      id: 'order_revenue_anchor',
      check: 'order_revenue_anchor',
      label: '订单侧收入',
      selected: orderRevenue,
      dateBasis: scope.dateBasis,
      scope,
    }));
  }

  if (safeBillRevenue) {
    anchors.push(buildRevenueAnchor({
      id: 'bill_revenue_anchor',
      check: 'bill_revenue_anchor',
      label: '收支明细入账收入',
      selected: safeBillRevenue,
      dateBasis: scope.dateBasis,
      scope,
    }));
  }

  if (orderRefund) {
    anchors.push(buildRefundAnchor({
      id: 'order_refund_anchor',
      check: 'order_refund_anchor',
      label: '订单侧退款',
      selected: orderRefund,
      dateBasis: scope.dateBasis,
      scope,
    }));
  }

  if (billRefund) {
    anchors.push(buildRefundAnchor({
      id: 'bill_refund_anchor',
      check: 'bill_refund_anchor',
      label: '收支明细退款',
      selected: billRefund,
      dateBasis: scope.dateBasis,
      scope,
    }));
  }

  if (input.riskPlan.requiredChecks.includes('metric_cost_anchor')) {
    const costDataset = selectCogsDataset(input.companyDataContext, shopName);
    const cogsBinding = costDataset?.metrics?.find((metric) => metric.metricCode === 'cogs') ?? null;
    if (costDataset && cogsBinding) {
      const { sql, params } = buildMetricAnchorSql({
        datasetId: costDataset.datasetId,
        binding: cogsBinding,
        dateRange: scope.dateRange,
      });
      anchors.push({
        id: 'metric_cost_anchor',
        check: 'metric_cost_anchor',
        label: '成本(口径绑定)',
        sql,
        params,
        amountField: 'amount',
        dateBasis: scope.dateBasis,
        scope,
      });
    }
  }

  return anchors;
}

// 成本类问题需要一个绑定了 cogs 口径的数据集；有明确店铺时优先选名称含店铺名的数据集,
// 否则取 pack 中第一个带 cogs 绑定的数据集。找不到就不产出 anchor（不猜测口径）。
function selectCogsDataset(
  pack: CompanyDataContextPack,
  shopName: string | null,
): CompanyDataContextDataset | null {
  const withCogs = pack.datasets.filter((dataset) =>
    (dataset.metrics ?? []).some((metric) => metric.metricCode === 'cogs'),
  );
  if (withCogs.length === 0) return null;
  if (shopName) {
    const matched = withCogs.find((dataset) => dataset.datasetName.includes(shopName));
    if (matched) return matched;
  }
  return withCogs[0];
}

export const planAnswerTrustAnchors = planTrustAnchors;

function resolveAnchorScope(baseScope: AnalysisScope, selectedFields: SelectedAnchorField[]): AnalysisScope {
  if (baseScope.dateRange && selectedFields.length > 0) {
    const coverage = resolveSelectedDateCoverage(selectedFields);
    if (coverage && coversRequestedWindow(coverage.ranges, baseScope.dateRange)) {
      return baseScope;
    }
    return {
      ...baseScope,
      scopeConfidence: 'partial',
      notes: [
        ...baseScope.notes,
        `已接入数据实际覆盖 ${coverage?.intersectionStart || '未知'} 至 ${coverage?.intersectionEnd || '未知'}，不足以覆盖请求窗口 ${baseScope.dateRange.start} 至 ${addDays(baseScope.dateRange.endExclusive, -1)}。`,
      ],
    };
  }

  if (baseScope.dateRange || selectedFields.length === 0) {
    return baseScope;
  }
  const coverage = resolveSelectedDateCoverage(selectedFields);
  if (!coverage) {
    return baseScope;
  }
  const start = coverage.intersectionStart;
  const end = coverage.intersectionEnd;
  if (!start || !end || start > end) {
    return baseScope;
  }
  return {
    ...baseScope,
    dateRange: { start, endExclusive: addDays(end, 1) },
    scopeConfidence: 'intersection',
    notes: [...baseScope.notes, '问题未给出明确时间范围，自动校验使用已选锚点数据集日期交集。'],
  };
}

function hasBillRevenueCategoryFilters(selected: SelectedAnchorField): boolean {
  return Boolean(selected.businessCategoryColumn && selected.billCategoryColumn);
}

function resolveSelectedDateCoverage(selectedFields: SelectedAnchorField[]): {
  ranges: [string, string][];
  intersectionStart: string;
  intersectionEnd: string;
} | null {
  const ranges = selectedFields
    .map((field) => field.dataset.stats.dateRange)
    .filter((range): range is [string, string] => Boolean(range[0] && range[1]));
  if (ranges.length !== selectedFields.length || ranges.length === 0) {
    return null;
  }
  return {
    ranges,
    intersectionStart: ranges.map((range) => range[0]).sort().at(-1) || '',
    intersectionEnd: ranges.map((range) => range[1]).sort()[0] || '',
  };
}

function coversRequestedWindow(ranges: [string, string][], requested: NonNullable<AnalysisScope['dateRange']>): boolean {
  const requestedEndInclusive = addDays(requested.endExclusive, -1);
  return ranges.every((range) => range[0] <= requested.start && range[1] >= requestedEndInclusive);
}

function addDays(date: string, days: number): string {
  const value = new Date(`${date}T00:00:00.000Z`);
  value.setUTCDate(value.getUTCDate() + days);
  return value.toISOString().slice(0, 10);
}
