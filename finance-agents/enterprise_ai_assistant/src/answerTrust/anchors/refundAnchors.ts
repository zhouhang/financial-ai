import { buildRevenueAnchor } from './revenueAnchors.js';
import type { AnchorQueryPlan, AnalysisScope } from '../types.js';
import type { SelectedAnchorField } from '../fieldSelectors.js';

export function buildRefundAnchor(input: {
  id: string;
  check: 'order_refund_anchor' | 'bill_refund_anchor';
  label: string;
  selected: SelectedAnchorField;
  dateBasis: 'settlement' | 'order' | 'record_biz_date';
  scope: AnalysisScope;
}): AnchorQueryPlan {
  return buildRevenueAnchor({
    id: input.id,
    check: input.check,
    label: input.label,
    selected: input.selected,
    dateBasis: input.dateBasis,
    scope: input.scope,
  });
}
