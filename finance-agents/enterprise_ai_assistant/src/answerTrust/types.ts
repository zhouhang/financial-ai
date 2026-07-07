import type { CompanyDataContextPack } from '../context/companyDataContextTypes.js';

export type AnswerRiskLevel = 'low' | 'medium' | 'high' | 'blocked';
export type AnswerTrustStatus =
  | 'green'
  | 'yellow'
  | 'red'
  | 'blocked'
  | 'single_source'
  | 'unavailable';
export type VerificationStatus = 'not_required' | 'completed' | 'single_source' | 'unavailable';
export type AnswerTrustTopic =
  | 'detail_lookup'
  | 'revenue'
  | 'refund'
  | 'profit'
  | 'reconciliation'
  | 'decision'
  | 'general';

export type RequiredTrustCheck =
  | 'order_revenue_anchor'
  | 'bill_revenue_anchor'
  | 'order_refund_anchor'
  | 'bill_refund_anchor'
  | 'cost_fee_coverage_anchor'
  | 'metric_cost_anchor';

export type DateBasis = 'settlement' | 'order' | 'record_biz_date';
export type ScopeConfidence = 'explicit' | 'intersection' | 'partial' | 'unbounded';

export interface AnalysisDateRange {
  start: string;
  endExclusive: string;
}

export interface ShopFilter {
  shopName: string;
  confidence: 'explicit';
}

export interface AnalysisScope {
  dateRange: AnalysisDateRange | null;
  dateBasis: DateBasis;
  scopeConfidence: ScopeConfidence;
  shopFilter: ShopFilter | null;
  notes: string[];
}

export interface DiffPolicy {
  greenAbs: number;
  greenRate: number;
  redAbs: number;
  redRate: number;
}

export const DEFAULT_DIFF_POLICY: DiffPolicy = {
  greenAbs: 10,
  greenRate: 0.0005,
  redAbs: 500,
  redRate: 0.005,
};

export interface AnswerRiskPlan {
  riskLevel: AnswerRiskLevel;
  topic: AnswerTrustTopic;
  defaultDateBasis: DateBasis;
  analysisScope: AnalysisScope;
  requiredChecks: RequiredTrustCheck[];
  diffPolicy: DiffPolicy;
  reasons: string[];
  blockedReason?: string;
}

export interface DifferenceClassification {
  status: AnswerTrustStatus;
  diffAmount: number | null;
  diffRate: number | null;
}

export interface AnchorQueryPlan {
  id: string;
  check: RequiredTrustCheck;
  label: string;
  sql: string;
  params: unknown[];
  amountField: string;
  dateBasis: DateBasis;
  scope: AnalysisScope;
}

export interface AnchorRunResult {
  id: string;
  check: RequiredTrustCheck;
  label: string;
  status: 'completed' | 'unavailable';
  amount: number | null;
  rowCount: number;
  dateBasis: DateBasis;
  scope: AnalysisScope;
  raw?: {
    columns: string[];
    rows: Record<string, unknown>[];
    rowCount: number;
    truncated?: boolean;
  };
  errorMessage?: string;
}

export interface TrustCheckResult {
  name: string;
  leftLabel: string;
  rightLabel: string;
  leftAmount: number | null;
  rightAmount: number | null;
  diffAmount: number | null;
  diffRate: number | null;
  dateBasis: DateBasis;
  status: AnswerTrustStatus;
  likelyReason: string;
}

export type AnswerPolicyAction =
  | 'pass'
  | 'append_note'
  | 'downgrade_to_connected_scope'
  | 'block_definitive_answer'
  | 'single_source_note'
  | 'verification_unavailable';

export interface TrustReport {
  status: AnswerTrustStatus;
  verificationStatus: VerificationStatus;
  riskPlan: AnswerRiskPlan;
  checks: TrustCheckResult[];
  anchors: AnchorRunResult[];
  answerPolicy: AnswerPolicyAction;
  generatedAt: string;
}

export interface TrustGateInput {
  companyId: string;
  question: string;
  candidateAnswer: string;
  companyDataContext: CompanyDataContextPack | null;
  riskPlan: AnswerRiskPlan;
}

export interface EnumerationDatasetFact {
  datasetId: string;
  datasetName: string;
  rowCount: number;
  maxBizDate: string | null;
  revenueSum: number | null;
}

export interface EnumerationFacts {
  dateRange: AnalysisDateRange | null;
  datasets: EnumerationDatasetFact[];
  totalDatasetCount: number;
  staleDatasets: EnumerationDatasetFact[];
}
