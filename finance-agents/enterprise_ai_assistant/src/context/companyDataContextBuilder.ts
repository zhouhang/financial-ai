import { createHash } from 'node:crypto';

import {
  COMPANY_DATA_CONTEXT_PACK_TYPE,
  type CompanyDataContextColumn,
  type CompanyDataContextDataset,
  type CompanyDataContextGap,
  type CompanyDataContextPack,
  type CompanyDataContextQueryExample,
} from './companyDataContextTypes.js';
import type {
  CollectionStatsRow,
  CompanyDataContextSnapshot,
  DatasetRow,
} from './companyDataContextDataRepository.js';
import { validateBinding, type MetricBinding } from '../answerTrust/metricBindings.js';

const HARD_HEALTH_GAPS = new Set(['error', 'auth_expired', 'disabled']);

export function buildCompanyDataContextPack(input: {
  companyId: string;
  snapshot: CompanyDataContextSnapshot;
  generatedAt?: string;
}): CompanyDataContextPack {
  const generatedAt = input.generatedAt || new Date().toISOString();
  const datasets = input.snapshot.datasets.map((row) => buildDataset(row, input.snapshot));

  return {
    packType: COMPANY_DATA_CONTEXT_PACK_TYPE,
    companyId: input.companyId,
    generatedAt,
    sourceHash: hashSource(input.snapshot),
    datasets: sortDatasets(datasets),
    availableAnalysis: inferAvailableAnalysis(datasets),
    dataGaps: inferDataGaps(datasets),
    coverageNotes: buildCoverageNotes(datasets),
    queryExamples: buildQueryExamples(datasets),
  };
}

function buildDataset(row: DatasetRow, snapshot: CompanyDataContextSnapshot): CompanyDataContextDataset {
  const semanticProfile = asRecord(row.meta?.semantic_profile);
  const fieldLabelMap = asRecord(semanticProfile.field_label_map);
  const semanticFields = Array.isArray(semanticProfile.fields)
    ? semanticProfile.fields.filter(isRecord)
    : [];
  const stats = snapshot.browserStatsByDatasetId.get(row.id) || snapshot.datasetStatsByDatasetId.get(row.id);
  const columns = extractColumns(row, fieldLabelMap, semanticFields);

  return {
    datasetId: row.id,
    datasetCode: safeText(row.dataset_code),
    datasetName: safeText(row.dataset_name || row.dataset_code),
    businessName: safeText(semanticProfile.business_name || row.dataset_name || row.dataset_code),
    businessDescription: safeText(semanticProfile.business_description),
    businessDomain: safeText(row.business_domain),
    businessObjectType: safeText(row.business_object_type),
    grain: safeText(row.grain),
    publishStatus: safeText(row.publish_status),
    healthStatus: safeText(row.health_status || 'unknown'),
    searchText: safeText(row.search_text),
    columns,
    keyFields: asStringArray(semanticProfile.key_fields),
    lowConfidenceFields: asStringArray(semanticProfile.low_confidence_fields),
    stats: normalizeStats(stats),
    usage: {
      usedByReconCount: usageCount(row, snapshot, 'used_by_recon_count'),
      usedByProcCount: usageCount(row, snapshot, 'used_by_proc_count'),
      usedByGenericCount: usageCount(row, snapshot, 'used_by_generic_count'),
      usedByExecutionCount: usageCount(row, snapshot, 'used_by_execution_count'),
    },
    metrics: extractMetrics(semanticProfile, columns),
    dateSemantics: extractDateSemantics(semanticProfile),
    statusFilter: extractStatusFilter(semanticProfile),
  };
}

function extractMetrics(
  semanticProfile: Record<string, unknown>,
  columns: { name: string }[],
): MetricBinding[] {
  const raw = semanticProfile.metrics;
  if (!Array.isArray(raw)) return [];
  const colNames = columns.map((c) => c.name);
  const out: MetricBinding[] = [];
  for (const item of raw) {
    const result = validateBinding(item, colNames);
    if (result.ok) out.push(result.binding);
  }
  return out;
}

function extractDateSemantics(
  semanticProfile: Record<string, unknown>,
): { boundaryField: string | null; settlementLag: string | null; note: string } | undefined {
  const raw = semanticProfile.date_semantics;
  if (!isRecord(raw)) return undefined;
  return {
    boundaryField: raw.boundary_field == null ? null : safeText(raw.boundary_field),
    settlementLag: raw.settlement_lag == null ? null : safeText(raw.settlement_lag),
    note: safeText(raw.note),
  };
}

function extractStatusFilter(
  semanticProfile: Record<string, unknown>,
): { field: string; invalid: string[]; valid: string[]; note: string } | undefined {
  const raw = semanticProfile.status_filter;
  if (!isRecord(raw)) return undefined;
  const field = safeText(raw.field);
  if (!field) return undefined;
  return {
    field,
    invalid: asStringArray(raw.invalid),
    valid: asStringArray(raw.valid),
    note: safeText(raw.note),
  };
}

function extractColumns(
  row: DatasetRow,
  fieldLabelMap: Record<string, unknown>,
  semanticFields: Record<string, unknown>[],
): CompanyDataContextColumn[] {
  const schemaSummary = asRecord(row.schema_summary);
  const columns = Array.isArray(schemaSummary.columns) ? schemaSummary.columns.filter(isRecord) : [];
  const semanticByRawName = new Map(semanticFields.map((item) => [safeText(item.raw_name), item]));

  return columns
    .slice(0, 80)
    .map((column) => {
      const name = safeText(column.name || column.column_name);
      const semantic = semanticByRawName.get(name) || {};
      return {
        name,
        dataType: safeText(column.data_type || column.type || 'unknown'),
        displayName: safeText(fieldLabelMap[name] || semantic.display_name || name),
        semanticType: safeText(semantic.semantic_type || 'unknown'),
        businessRole: normalizeGenericBusinessRole(
          safeText(semantic.business_role || inferGenericBusinessRole(name)),
        ),
        businessMeanings: inferBusinessMeanings(row, name, fieldLabelMap[name], semantic),
        confidence: normalizeConfidence(semantic.confidence),
        confirmedByUser: Boolean(semantic.confirmed_by_user),
      };
    })
    .filter((column) => column.name);
}

function normalizeStats(stats?: CollectionStatsRow) {
  return {
    rowCount: toInt(stats?.row_count),
    activeCount: toInt(stats?.active_count),
    bizDateCount: toInt(stats?.biz_date_count),
    dateRange: [safeText(stats?.min_biz_date), safeText(stats?.max_biz_date)] as [string, string],
    dataCutoff: safeText(stats?.data_cutoff),
  };
}

function inferAvailableAnalysis(datasets: CompanyDataContextDataset[]): string[] {
  const meanings = meaningSet(datasets);
  const analysis = new Set<string>();
  if (meanings.has('revenue')) analysis.add('收入分析');
  if (meanings.has('refund')) analysis.add('退款分析');
  if (meanings.has('fee')) analysis.add('费用分析');
  if (meanings.has('cost')) analysis.add('成本分析');
  if (meanings.has('shop')) analysis.add('店铺维度分析');
  if (datasets.some((dataset) => dataset.businessObjectType.includes('recon'))) {
    analysis.add('对账汇总分析');
  }
  return Array.from(analysis);
}

function inferDataGaps(datasets: CompanyDataContextDataset[]): CompanyDataContextGap[] {
  const meanings = meaningSet(datasets);
  const gaps: CompanyDataContextGap[] = [];

  if (!meanings.has('cost') && !datasetTextIncludes(datasets, /成本|cost|采购|履约/i)) {
    gaps.push({
      type: 'missing_metric',
      metric: '完整成本',
      message: '未发现成本字段或成本数据集，不能回答完整净利润。',
    });
  }
  if (!meanings.has('fee') && !datasetTextIncludes(datasets, /平台费|手续费|费用|fee|推广/i)) {
    gaps.push({
      type: 'missing_metric',
      metric: '平台费/费用',
      message: '未发现明确的平台费或费用字段，费用分析可能不完整。',
    });
  }
  if (datasets.some((dataset) => HARD_HEALTH_GAPS.has(dataset.healthStatus))) {
    gaps.push({
      type: 'data_health',
      metric: '数据健康',
      message: '存在异常、禁用或授权失效的数据集，回答时需要说明数据覆盖风险。',
    });
  }
  if (datasets.some((dataset) => dataset.lowConfidenceFields.length > 0)) {
    gaps.push({
      type: 'low_confidence',
      metric: '字段语义',
      message: '存在低置信字段，需要在现有数据集发布流程中确认。',
    });
  }
  if (
    datasets.length > 0 &&
    !datasets.some((dataset) => dataset.columns.some((column) => column.businessMeanings.includes('date')))
  ) {
    gaps.push({
      type: 'missing_time_dimension',
      metric: '时间维度',
      message: '未发现明确日期字段，按日、月、账期分析可能需要先确认时间口径。',
    });
  }
  return gaps;
}

function buildCoverageNotes(datasets: CompanyDataContextDataset[]): string[] {
  const notes: string[] = [];
  if (datasets.some((dataset) => dataset.healthStatus === 'unknown')) {
    notes.push('存在健康状态未检查的数据集；这不是硬性数据缺口，但最终回答应优先说明数据截止与覆盖范围。');
  }
  if (datasets.some((dataset) => dataset.stats.rowCount === 0)) {
    notes.push('部分已发布数据集尚未加载统计信息；首次对话会先使用轻量目录，后台刷新后补充行数与截止时间。');
  }
  return notes;
}

function buildQueryExamples(datasets: CompanyDataContextDataset[]): CompanyDataContextQueryExample[] {
  const meanings = meaningSet(datasets);
  const examples: CompanyDataContextQueryExample[] = [];
  if (meanings.has('revenue')) {
    examples.push({
      intent: '按日期或店铺统计收入',
      guidance: '优先使用已发布订单或收支明细数据集，按日期/店铺维度聚合收入字段。',
    });
  }
  if (meanings.has('refund')) {
    examples.push({
      intent: '统计退款',
      guidance: '优先使用退款字段或退款状态字段，按问题要求选择付款时间、退款时间或账期。',
    });
  }
  if (meanings.has('fee')) {
    examples.push({
      intent: '统计费用',
      guidance: '优先使用费用账单或收支明细数据集，按业务大类/费用类型聚合费用字段。',
    });
  }
  if (meanings.has('cost')) {
    examples.push({
      intent: '统计成本',
      guidance: '优先使用成本字段或成本数据集，避免把收入字段误当成本。',
    });
  }
  return examples;
}

function hashSource(snapshot: CompanyDataContextSnapshot): string {
  const payload = {
    datasets: snapshot.datasets.map((row) => ({
      id: row.id,
      resource_key: row.resource_key,
      publish_status: row.publish_status,
      health_status: row.health_status,
      updated_at: row.updated_at,
      schema_summary: row.schema_summary,
      semantic_profile: asRecord(row.meta?.semantic_profile),
    })),
    datasetStats: Array.from(snapshot.datasetStatsByDatasetId.entries()),
    browserStats: Array.from(snapshot.browserStatsByDatasetId.entries()),
    bindingUsage: snapshot.bindingUsage,
    rollupUpdatedAt: snapshot.rollupUpdatedAt,
  };
  return createHash('sha256').update(JSON.stringify(payload)).digest('hex');
}

function usageCount(
  row: DatasetRow,
  snapshot: CompanyDataContextSnapshot,
  key:
    | 'used_by_recon_count'
    | 'used_by_proc_count'
    | 'used_by_generic_count'
    | 'used_by_execution_count',
): number {
  const usage = snapshot.bindingUsage.find(
    (item) => item.data_source_id === row.data_source_id && item.resource_key === row.resource_key,
  );
  return toInt(usage?.[key]);
}

function inferGenericBusinessRole(name: string): string {
  if (/订单|order|编号|id|no|code/i.test(name)) return 'identifier';
  if (/金额|收入|实收|支付|货款|费用|成本|退款|amount|fee|cost|refund/i.test(name)) {
    return 'amount';
  }
  if (/时间|日期|账期|date|time/i.test(name)) return 'time';
  if (/状态|status/i.test(name)) return 'status';
  if (/数量|件数|quantity|qty/i.test(name)) return 'quantity';
  if (/类目|分类|category/i.test(name)) return 'category';
  if (/类型|type/i.test(name)) return 'type';
  if (/店铺|商品|客户|供应商|名称|shop|store|name/i.test(name)) return 'name';
  return 'unknown';
}

function normalizeGenericBusinessRole(role: string): string {
  const normalized = role.trim().toLowerCase();
  return [
    'identifier',
    'amount',
    'time',
    'status',
    'name',
    'quantity',
    'category',
    'type',
    'unknown',
  ].includes(normalized)
    ? normalized
    : 'unknown';
}

function inferBusinessMeanings(
  row: DatasetRow,
  fieldName: string,
  displayName: unknown,
  semantic: Record<string, unknown>,
): string[] {
  const fieldText = [
    fieldName,
    displayName,
    semantic.display_name,
    semantic.description,
    semantic.semantic_type,
  ]
    .map(safeText)
    .join(' ');
  const datasetText = [
    row.dataset_name,
    row.dataset_code,
    row.business_object_type,
    row.business_domain,
    row.grain,
    row.search_text,
  ]
    .map(safeText)
    .join(' ');
  const allText = `${fieldText} ${datasetText}`;
  const meanings = new Set<string>();

  if (/收入|实收|实付|买家实付|应收|货款|销售额|订单实际金额|revenue|income|sales/i.test(fieldText)) {
    meanings.add('revenue');
  }
  if (/退款|退货|refund/i.test(fieldText)) meanings.add('refund');
  if (/费用|扣费|手续费|平台费|推广|佣金|fee|expense|commission|marketing/i.test(fieldText)) {
    meanings.add('fee');
  }
  if (/成本|采购|履约|cost/i.test(fieldText)) meanings.add('cost');
  if (/店铺|门店|shop|store/i.test(fieldText)) meanings.add('shop');
  if (/订单号|订单编号|订单ID|order.?id|\btid\b|\boid\b/i.test(fieldText)) meanings.add('order_id');
  if (/日期|时间|账期|date|time/i.test(fieldText)) meanings.add('date');
  if (/账期|打款时间|打款更新时间|确认收货时间|结算时间|入账时间/i.test(fieldText)) {
    meanings.add('settlement_date');
  }
  if (/下单时间|订单创建时间|创建日期|order.?time|created/i.test(fieldText)) {
    meanings.add('order_date');
  }
  if (/状态|status/i.test(fieldText)) meanings.add('status');
  if (/数量|件数|quantity|qty/i.test(fieldText)) meanings.add('quantity');
  if (/客户|买家|customer|buyer/i.test(fieldText)) meanings.add('customer');
  if (/供应商|supplier|vendor/i.test(fieldText)) meanings.add('supplier');
  if (/商品|货品|sku|product/i.test(fieldText)) meanings.add('product');

  const genericRole = normalizeGenericBusinessRole(safeText(semantic.business_role));
  if (genericRole === 'amount') {
    if (meanings.size === 0 && /收入|销售|订单|sold_orders|revenue|sales/i.test(allText)) {
      meanings.add('revenue');
    }
    if (/退款|refund/i.test(allText)) meanings.add('refund');
    if (/费用|手续费|平台费|推广|fee|commission|marketing/i.test(allText)) meanings.add('fee');
    if (/成本|采购|履约|cost/i.test(allText)) meanings.add('cost');
  }

  return Array.from(meanings);
}

function sortDatasets(datasets: CompanyDataContextDataset[]): CompanyDataContextDataset[] {
  return [...datasets].sort((left, right) => datasetScore(right) - datasetScore(left));
}

function datasetScore(dataset: CompanyDataContextDataset): number {
  return (
    dataset.usage.usedByExecutionCount * 5 +
    dataset.usage.usedByReconCount * 4 +
    dataset.usage.usedByProcCount * 3 +
    dataset.usage.usedByGenericCount * 2 +
    dataset.columns.filter((column) => column.businessMeanings.length > 0).length
  );
}

function meaningSet(datasets: CompanyDataContextDataset[]): Set<string> {
  return new Set(
    datasets.flatMap((dataset) => dataset.columns.flatMap((column) => column.businessMeanings)),
  );
}

function datasetTextIncludes(datasets: CompanyDataContextDataset[], pattern: RegExp): boolean {
  return datasets.some((dataset) =>
    pattern.test(
      [
        dataset.datasetName,
        dataset.businessName,
        dataset.businessDescription,
        dataset.businessObjectType,
        dataset.searchText,
      ].join(' '),
    ),
  );
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.map(safeText).filter(Boolean) : [];
}

function normalizeConfidence(value: unknown): number {
  const numberValue = Number(value);
  return Number.isFinite(numberValue) ? Math.max(0, Math.min(1, numberValue)) : 0;
}

function toInt(value: unknown): number {
  const numberValue = Number(value);
  return Number.isFinite(numberValue) ? Math.max(0, Math.floor(numberValue)) : 0;
}

function safeText(value: unknown): string {
  return String(value ?? '').trim();
}
