const METRIC_LABELS: Record<string, string> = {
  revenue: '收入',
  cogs: '成本',
  order_count: '订单数',
};

const AGG_LABELS: Record<string, string> = {
  SUM: '求和',
  COUNT: '计数',
  COUNT_DISTINCT: '去重计数',
};

interface CaliberMetric {
  metric_code?: string;
  field?: string;
  agg?: string;
  row_filter?: string | null;
  status?: string;
  template_version?: number;
}

interface CaliberProfile {
  metrics?: CaliberMetric[];
  date_semantics?: { boundary_field?: string | null; settlement_lag?: string | null; note?: string } | null;
  status_filter?: { field?: string; invalid?: string[]; valid?: string[]; note?: string } | null;
}

function sourceBadge(metric: CaliberMetric): { text: string; className: string } {
  if (metric.status === 'manual_confirmed') {
    return { text: '已人工确认', className: 'bg-green-50 text-green-700 border-green-200' };
  }
  if (metric.status === 'manual_updated') {
    return { text: '已人工修改', className: 'bg-green-50 text-green-700 border-green-200' };
  }
  if (metric.status === 'platform_template') {
    return {
      text: `内置模板 v${metric.template_version ?? 1}`,
      className: 'bg-gray-50 text-gray-600 border-gray-200',
    };
  }
  return { text: metric.status || '未知来源', className: 'bg-yellow-50 text-yellow-700 border-yellow-200' };
}

function metricLine(metric: CaliberMetric): string {
  const label = METRIC_LABELS[metric.metric_code || ''] || metric.metric_code || '';
  const agg = AGG_LABELS[(metric.agg || 'SUM').toUpperCase()] || metric.agg || '';
  const base = metric.agg === 'COUNT' ? `${label} = 行${agg}` : `${label} = ${metric.field} ${agg}`;
  return metric.row_filter ? `${base}（仅 ${metric.row_filter} 行）` : base;
}

export default function DatasetCaliberSection({ semanticProfile }: { semanticProfile: CaliberProfile }) {
  const metrics = (semanticProfile.metrics || []).filter((m) => m && m.metric_code);
  const dateSemantics = semanticProfile.date_semantics;
  const statusFilter = semanticProfile.status_filter;
  const empty = metrics.length === 0 && !dateSemantics && !statusFilter;

  return (
    <div className="mt-3 rounded-lg border border-border bg-surface p-3 text-sm">
      <div className="font-medium text-text-primary mb-2">口径</div>
      {empty ? (
        <div className="text-text-muted">
          暂无可信口径——AI 不会用此数据集计算金额。
          <span className="ml-1">如需配置请联系我们。</span>
        </div>
      ) : (
        <ul className="space-y-1.5">
          {metrics.map((metric) => {
            const badge = sourceBadge(metric);
            return (
              <li key={metric.metric_code} className="flex items-center gap-2">
                <span className="text-text-primary">{metricLine(metric)}</span>
                <span className={`px-1.5 py-0.5 rounded border text-xs shrink-0 ${badge.className}`}>{badge.text}</span>
              </li>
            );
          })}
          {dateSemantics && (dateSemantics.boundary_field || dateSemantics.settlement_lag) && (
            <li className="text-text-secondary">
              账期口径:
              {dateSemantics.boundary_field ? ` 按 ${dateSemantics.boundary_field} 归属` : ''}
              {dateSemantics.settlement_lag ? `；结算约 ${dateSemantics.settlement_lag}` : ''}
            </li>
          )}
          {dateSemantics &&
            !dateSemantics.boundary_field &&
            !dateSemantics.settlement_lag &&
            dateSemantics.note && (
              <li className="text-text-secondary">账期口径: {dateSemantics.note}</li>
            )}
          {statusFilter && (statusFilter.invalid || []).length > 0 && (
            <li className="text-text-secondary">
              有效行提示: {statusFilter.field} 剔除 {(statusFilter.invalid || []).join('、')}
            </li>
          )}
          {statusFilter && (statusFilter.invalid || []).length === 0 && statusFilter.note && (
            <li className="text-text-secondary">
              有效行提示: {statusFilter.field}：{statusFilter.note}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
