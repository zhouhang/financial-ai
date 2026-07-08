import type {
  CompanyDataContextColumn,
  CompanyDataContextDataset,
  CompanyDataContextPack,
} from './companyDataContextTypes.js';

const DEFAULT_MAX_DATASETS = 20;
const DEFAULT_MAX_FIELDS_PER_DATASET = 12;
const HIGH_VALUE_BUSINESS_MEANINGS = new Set([
  'revenue',
  'refund',
  'fee',
  'cost',
  'shop',
  'order_id',
  'date',
  'settlement_date',
  'order_date',
  'status',
]);
const IMPORTANT_SEMANTIC_TYPES = new Set([
  'amount',
  'date',
  'datetime',
  'time',
  'identifier',
  'status',
  'dimension',
  'name',
]);

export function renderCompanyDataContextMarkdown(pack: CompanyDataContextPack): string {
  const lines: string[] = [
    '# Company Data Context',
    '',
    `生成时间: ${cleanText(pack.generatedAt || '未知')}`,
    '',
  ];

  if (pack.datasets.length === 0) {
    lines.push('当前没有已发布数据集。稳定问数需要先在数据连接中确认并发布数据集。', '');
  } else {
    lines.push('## 已发布数据集', '');
    if (pack.datasets.length > DEFAULT_MAX_DATASETS) {
      lines.push(
        `> 共 ${pack.datasets.length} 个已发布数据集，此处仅展示前 ${DEFAULT_MAX_DATASETS} 个高频数据集。` +
          `涉及排名/汇总/「有哪些」等穷举类问题时，必须先用 SQL 按数据集枚举，不能只依据下表作答。`,
        '',
      );
    }
    for (const dataset of pack.datasets.slice(0, DEFAULT_MAX_DATASETS)) {
      lines.push(...renderDataset(dataset), '');
    }
  }

  if (pack.availableAnalysis.length > 0) {
    lines.push('## 当前可优先回答的问题', '');
    for (const item of pack.availableAnalysis) {
      lines.push(`- ${cleanText(item)}`);
    }
    lines.push('');
  }

  if (pack.dataGaps.length > 0) {
    lines.push('## 已知数据缺口', '');
    for (const gap of pack.dataGaps) {
      lines.push(`- ${cleanText(gap.metric)}: ${cleanText(gap.message)}`);
    }
    lines.push('');
  }

  if (pack.coverageNotes && pack.coverageNotes.length > 0) {
    lines.push('## 覆盖说明', '');
    for (const note of pack.coverageNotes.slice(0, 8)) {
      lines.push(`- ${cleanText(note)}`);
    }
    lines.push('');
  }

  if (pack.queryExamples.length > 0) {
    lines.push('## 查询建议', '');
    for (const example of pack.queryExamples) {
      lines.push(`- ${cleanText(example.intent)}: ${cleanText(example.guidance)}`);
    }
    lines.push('');
  }

  return `${lines.join('\n').replace(/\n{3,}/g, '\n\n').trim()}\n`;
}

function renderDataset(dataset: CompanyDataContextDataset): string[] {
  const lines = [
    `### ${cleanText(dataset.datasetName || dataset.datasetCode)}`,
    // dataset_id 必须出现在 context：否则 agent 拿不到 id，只能用 payload::text
    // ILIKE 全表搜(3M 行 / 60s 超时)或 dataset_name JOIN 来定位数据集。
    `- 数据集ID(取数务必用 WHERE dataset_id = '此ID' 过滤，勿用 dataset_name JOIN 或 payload::text 搜索): ${cleanText(dataset.datasetId)}`,
    `- 业务含义: ${cleanText(dataset.businessName || dataset.businessDescription || '未确认')}`,
    `- 业务对象: ${cleanText(dataset.businessObjectType || '未知')}; 粒度: ${cleanText(dataset.grain || '未知')}`,
    `- 健康状态: ${cleanText(dataset.healthStatus || 'unknown')}`,
    `- 行数: ${dataset.stats.rowCount}; 日期范围: ${formatRange(dataset.stats.dateRange)}; 数据截止: ${cleanText(dataset.stats.dataCutoff || '未知')}`,
  ];

  if (dataset.keyFields.length > 0) {
    lines.push(`- 关键字段: ${dataset.keyFields.map(cleanText).filter(Boolean).join(', ')}`);
  }

  const importantColumns = selectImportantColumns(dataset, DEFAULT_MAX_FIELDS_PER_DATASET);
  if (importantColumns.length > 0) {
    lines.push('- 字段:');
    for (const column of importantColumns) {
      const confidenceNote = column.confirmedByUser ? '已确认' : `置信度 ${column.confidence}`;
      const meanings = column.businessMeanings.length > 0 ? column.businessMeanings.join(',') : 'unknown';
      lines.push(
        `  - ${cleanText(column.name)} -> ${cleanText(column.displayName || column.name)}; role=${cleanText(column.businessRole || 'unknown')}; meaning=${cleanText(meanings)}; ${confidenceNote}`,
      );
    }
  }

  if (dataset.lowConfidenceFields.length > 0) {
    lines.push(
      `- 低置信字段: ${dataset.lowConfidenceFields.map(cleanText).filter(Boolean).join(', ')}`,
    );
  }

  if (dataset.metrics && dataset.metrics.length > 0) {
    lines.push('- 可信口径:');
    for (const m of dataset.metrics) {
      const filter = m.rowFilter ? ` WHERE ${m.rowFilter}` : '';
      const expr = m.agg === 'COUNT' ? 'COUNT(*)' : `${m.agg}(${m.field})`;
      lines.push(`  - ${m.metricCode} = ${expr}${filter}（按 ${m.dateField} 归属，${sourceLabel(m.status)}）`);
    }
  } else {
    lines.push('- 可信口径: 无（该数据集未绑定任何指标口径，禁止据字段名猜测金额/成本）');
  }

  if (dataset.dateSemantics) {
    const ds = dataset.dateSemantics;
    const parts: string[] = [];
    if (ds.boundaryField) parts.push(`按 ${cleanText(ds.boundaryField)} 归属`);
    if (ds.settlementLag) parts.push(`结算约 ${cleanText(ds.settlementLag)}`);
    if (parts.length) {
      lines.push(`- 账期口径: ${parts.join('；')}`);
    } else if (ds.note) {
      // 没有结构化的归属字段/结算时差，但留了提示性知识（如"账期口径因商品类型而异"），
      // 不能因为字段留空就把这条口径知识丢掉不渲染。
      lines.push(`- 账期口径: ${cleanText(ds.note)}`);
    }
  }
  if (dataset.statusFilter) {
    const sf = dataset.statusFilter;
    if (sf.invalid.length > 0) {
      const invalid = sf.invalid.map(cleanText).filter(Boolean).join('、');
      lines.push(
        `- 有效行提示: ${cleanText(sf.field)} 剔除 ${invalid}（对账/有效单口径，收入指标默认全量行）`,
      );
    } else if (sf.note) {
      // invalid 列表为空但有提示知识（如"完结状态因商品类型而异，不能用统一状态值判断"），
      // 同样要渲染出来，否则这条已验证知识对 agent 不可见。
      lines.push(`- 有效行提示: ${cleanText(sf.field)}：${cleanText(sf.note)}`);
    }
  }

  return lines;
}

function sourceLabel(status: string): string {
  if (status === 'manual_confirmed') return '已人工确认';
  if (status === 'manual_updated') return '已人工修改';
  if (status === 'platform_template') return '平台默认口径';
  return status;
}

function selectImportantColumns(
  dataset: CompanyDataContextDataset,
  limit: number,
): CompanyDataContextColumn[] {
  const keyFields = new Set(dataset.keyFields.map(normalizeFieldName));
  const lowConfidenceFields = new Set(dataset.lowConfidenceFields.map(normalizeFieldName));

  return dataset.columns
    .map((column, index) => ({
      column,
      index,
      score: scoreColumnImportance(column, keyFields, lowConfidenceFields),
    }))
    .sort((left, right) => {
      if (right.score !== left.score) return right.score - left.score;
      if (Number(right.column.confirmedByUser) !== Number(left.column.confirmedByUser)) {
        return Number(right.column.confirmedByUser) - Number(left.column.confirmedByUser);
      }
      if (right.column.confidence !== left.column.confidence) {
        return right.column.confidence - left.column.confidence;
      }
      return left.index - right.index;
    })
    .slice(0, limit)
    .sort((left, right) => left.index - right.index)
    .map((item) => item.column);
}

function scoreColumnImportance(
  column: CompanyDataContextColumn,
  keyFields: Set<string>,
  lowConfidenceFields: Set<string>,
): number {
  const meanings = column.businessMeanings.map((meaning) => meaning.toLowerCase()).filter(Boolean);
  const semanticType = column.semanticType.toLowerCase();
  const normalizedName = normalizeFieldName(column.name);
  let score = 0;

  if (meanings.length > 0) {
    score += 80;
    score += meanings.some((meaning) => HIGH_VALUE_BUSINESS_MEANINGS.has(meaning)) ? 60 : 20;
  }
  if (IMPORTANT_SEMANTIC_TYPES.has(semanticType)) {
    score += 30;
  }
  if (keyFields.has(normalizedName)) {
    score += 70;
  }
  if (lowConfidenceFields.has(normalizedName)) {
    score += 10;
  }
  if (column.confirmedByUser) {
    score += 5;
  }
  score += Math.max(0, Math.min(1, Number(column.confidence) || 0));
  return score;
}

function formatRange(range: [string, string]): string {
  const [start, end] = range;
  if (!start && !end) return '未知';
  if (start && end) return `${cleanText(start)} 至 ${cleanText(end)}`;
  return cleanText(start || end);
}

function normalizeFieldName(value: string): string {
  return cleanText(value).toLowerCase();
}

function cleanText(value: string): string {
  return String(value || '')
    .replace(/\benterprise_ai\.[A-Za-z0-9_]+\b/g, '已授权数据视图')
    .replace(/\bpublic\.[A-Za-z0-9_]+\b/g, '已授权数据')
    .replace(/\bDATABASE_URL\b|\bJWT_SECRET\b|\bTOKEN\b|\bSECRET\b/gi, '')
    .replace(/\s+/g, ' ')
    .trim();
}
