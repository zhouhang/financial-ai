import type { AnchorQueryPlan, AnalysisScope } from '../types.js';
import type { SelectedAnchorField } from '../fieldSelectors.js';

export function buildRevenueAnchor(input: {
  id: string;
  check:
    | 'order_revenue_anchor'
    | 'bill_revenue_anchor'
    | 'order_refund_anchor'
    | 'bill_refund_anchor';
  label: string;
  selected: SelectedAnchorField;
  dateBasis: 'settlement' | 'order' | 'record_biz_date';
  scope: AnalysisScope;
}): AnchorQueryPlan {
  const hasShopFilter = Boolean(
    input.scope.shopFilter &&
    input.selected.shopColumn &&
    !datasetMatchesShop(input.selected.dataset, input.scope.shopFilter.shopName),
  );
  const hasSuccessStatusFilter = input.check === 'order_revenue_anchor' && Boolean(input.selected.statusColumn);
  const hasBillRevenueCategoryFilter = input.check === 'bill_revenue_anchor' &&
    Boolean(input.selected.businessCategoryColumn && input.selected.billCategoryColumn);
  const amountField = payloadKey(input.selected.amountColumn);
  const shopField = input.selected.shopColumn ? payloadKey(input.selected.shopColumn) : '';
  const statusField = input.selected.statusColumn ? payloadKey(input.selected.statusColumn) : '';
  const businessCategoryField = input.selected.businessCategoryColumn
    ? payloadKey(input.selected.businessCategoryColumn)
    : '';
  const billCategoryField = input.selected.billCategoryColumn
    ? payloadKey(input.selected.billCategoryColumn)
    : '';

  return {
    id: input.id,
    check: input.check,
    label: input.label,
    amountField,
    dateBasis: input.dateBasis,
    scope: input.scope,
    sql: buildAmountSql({
      amountField,
      shopField,
      statusField,
      businessCategoryField,
      billCategoryField,
    }),
    params: [
      input.selected.dataset.datasetId,
      input.scope.dateRange?.start || '0001-01-01',
      input.scope.dateRange?.endExclusive || '9999-12-31',
      hasShopFilter,
      input.scope.shopFilter?.shopName || '',
      hasSuccessStatusFilter,
      hasBillRevenueCategoryFilter,
    ],
  };
}

function buildAmountSql(input: {
  amountField: string;
  shopField: string;
  statusField: string;
  businessCategoryField: string;
  billCategoryField: string;
}): string {
  const amountField = sqlStringLiteral(input.amountField);
  const shopField = sqlStringLiteral(input.shopField);
  const statusField = sqlStringLiteral(input.statusField);
  const businessCategoryField = sqlStringLiteral(input.businessCategoryField);
  const billCategoryField = sqlStringLiteral(input.billCategoryField);
  // The date range ($2/$3) is pushed into each UNION branch on the raw biz_date
  // column so the range/index scan runs BEFORE the per-row regexp_replace, and
  // the expensive amount cleaning only touches the requested window instead of
  // the dataset's full history. biz_date is varchar(32) in
  // dataset_collection_records but a real date in browser_collection_records,
  // so each branch casts the bound to match its own column type (both remain
  // index-friendly; string bounds are ISO-sortable, same assumption the outer
  // left(biz_date,10) comparison already relied on).
  return `
    WITH records AS (
      SELECT biz_date::text, payload, record_status
      FROM enterprise_ai.dataset_collection_records
      WHERE dataset_id = $1
        AND biz_date >= $2::text
        AND biz_date < $3::text
      UNION ALL
      SELECT biz_date::text, payload, record_status
      FROM enterprise_ai.browser_collection_records
      WHERE dataset_id = $1
        AND biz_date >= $2::date
        AND biz_date < $3::date
    ),
    normalized AS (
      SELECT
        regexp_replace(payload ->> ${amountField}, '[^0-9.-]', '', 'g') AS cleaned_amount,
        left(biz_date::text, 10) AS anchor_date,
        payload
      FROM records
      WHERE record_status <> 'deleted'
    ),
    typed AS (
      SELECT
        CASE
          WHEN cleaned_amount ~ '^-?\\d+(\\.\\d+)?$' THEN cleaned_amount::numeric
          ELSE NULL
        END AS amount,
        anchor_date,
        payload
      FROM normalized
    )
    SELECT
      COALESCE(sum(amount), 0)::numeric AS amount,
      COUNT(*)::int AS row_count,
      MIN(anchor_date)::text AS min_anchor_date,
      MAX(anchor_date)::text AS max_anchor_date
    FROM typed
    WHERE amount IS NOT NULL
      AND (NOT $4::boolean OR COALESCE(payload ->> ${shopField}, '') ILIKE '%' || $5 || '%')
      AND (NOT $6::boolean OR COALESCE(payload ->> ${statusField}, '') ILIKE '%交易成功%')
      AND (
        NOT $7::boolean OR (
          COALESCE(payload ->> ${businessCategoryField}, '') ILIKE '%交易货款%'
          AND COALESCE(payload ->> ${billCategoryField}, '') ILIKE '%货款收入%'
        )
      )
  `;
}

function payloadKey(column: { displayName: string; name: string }): string {
  return column.displayName || column.name;
}

function sqlStringLiteral(value: string): string {
  return `'${value.replace(/'/g, "''")}'`;
}

function datasetMatchesShop(dataset: SelectedAnchorField['dataset'], shopName: string): boolean {
  const normalizedShop = shopName.trim().toLowerCase();
  if (!normalizedShop) return false;
  return [
    dataset.datasetCode,
    dataset.datasetName,
    dataset.businessName,
    dataset.searchText,
  ].join(' ').toLowerCase().includes(normalizedShop);
}
