import type { MetricBinding } from '../answerTrust/metricBindings.js';

export const COMPANY_DATA_CONTEXT_PACK_TYPE = 'company_data_context' as const;

export type CompanyDataContextPackType = typeof COMPANY_DATA_CONTEXT_PACK_TYPE;

export interface CompanyDataContextColumn {
  name: string;
  dataType: string;
  displayName: string;
  semanticType: string;
  businessRole: string;
  businessMeanings: string[];
  confidence: number;
  confirmedByUser: boolean;
}

export interface CompanyDataContextDatasetStats {
  rowCount: number;
  activeCount: number;
  bizDateCount: number;
  dateRange: [string, string];
  dataCutoff: string;
}

export interface CompanyDataContextDatasetUsage {
  usedByReconCount: number;
  usedByProcCount: number;
  usedByGenericCount: number;
  usedByExecutionCount: number;
}

export interface CompanyDataContextDataset {
  datasetId: string;
  datasetCode: string;
  datasetName: string;
  businessName: string;
  businessDescription: string;
  businessDomain: string;
  businessObjectType: string;
  grain: string;
  publishStatus: string;
  healthStatus: string;
  searchText: string;
  columns: CompanyDataContextColumn[];
  keyFields: string[];
  lowConfidenceFields: string[];
  stats: CompanyDataContextDatasetStats;
  usage: CompanyDataContextDatasetUsage;
  metrics: MetricBinding[];
  dateSemantics?: {
    boundaryField: string | null;
    settlementLag: string | null;
    note: string;
  };
  statusFilter?: {
    field: string;
    invalid: string[];
    valid: string[];
    note: string;
  };
}

export interface CompanyDataContextGap {
  type: 'missing_metric' | 'low_confidence' | 'data_health' | 'missing_time_dimension';
  metric: string;
  message: string;
}

export interface CompanyDataContextQueryExample {
  intent: string;
  guidance: string;
}

export interface CompanyDataContextPack {
  packType: CompanyDataContextPackType;
  companyId: string;
  generatedAt: string;
  sourceHash: string;
  datasets: CompanyDataContextDataset[];
  availableAnalysis: string[];
  dataGaps: CompanyDataContextGap[];
  coverageNotes?: string[];
  queryExamples: CompanyDataContextQueryExample[];
}

export interface CompanyDataContextResolved {
  pack: CompanyDataContextPack | null;
  markdown: string;
  source: 'cache' | 'generated' | 'fallback';
  stale: boolean;
  errorMessage?: string;
}
