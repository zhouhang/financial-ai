import type {
  CompanyDataContextColumn,
  CompanyDataContextDataset,
  CompanyDataContextPack,
} from '../context/companyDataContextTypes.js';

export interface SelectedAnchorField {
  dataset: CompanyDataContextDataset;
  amountColumn: CompanyDataContextColumn;
  dateColumn: CompanyDataContextColumn | null;
  shopColumn: CompanyDataContextColumn | null;
  statusColumn: CompanyDataContextColumn | null;
  businessCategoryColumn: CompanyDataContextColumn | null;
  billCategoryColumn: CompanyDataContextColumn | null;
}

type SourceKind = 'order' | 'bill';
type AmountMeaning = 'revenue' | 'refund';

export function selectRevenueField(input: {
  pack: CompanyDataContextPack;
  sourceKind: SourceKind;
  preferSettlementDate: boolean;
  shopName?: string | null;
}): SelectedAnchorField | null {
  return selectFieldByMeaning({
    pack: input.pack,
    sourceKind: input.sourceKind,
    amountMeaning: 'revenue',
    preferSettlementDate: input.preferSettlementDate,
    shopName: input.shopName,
  });
}

export function selectRefundField(input: {
  pack: CompanyDataContextPack;
  sourceKind: SourceKind;
  preferSettlementDate: boolean;
  shopName?: string | null;
}): SelectedAnchorField | null {
  return selectFieldByMeaning({
    pack: input.pack,
    sourceKind: input.sourceKind,
    amountMeaning: 'refund',
    preferSettlementDate: input.preferSettlementDate,
    shopName: input.shopName,
  });
}

export function hasMeaning(pack: CompanyDataContextPack | null, meaning: string): boolean {
  return Boolean(pack?.datasets.some((dataset) =>
    dataset.columns.some((column) => column.businessMeanings.includes(meaning)),
  ));
}

function selectFieldByMeaning(input: {
  pack: CompanyDataContextPack;
  sourceKind: SourceKind;
  amountMeaning: AmountMeaning;
  preferSettlementDate: boolean;
  shopName?: string | null;
}): SelectedAnchorField | null {
  const candidates = input.pack.datasets
    .filter((dataset) => sourceScore(dataset, input.sourceKind) > 0)
    .map((dataset) => ({
      dataset,
      score:
        sourceScore(dataset, input.sourceKind) +
        shopScore(dataset, input.shopName) +
        dataset.usage.usedByReconCount * 2,
    }))
    .sort((left, right) => right.score - left.score);

  for (const candidate of candidates) {
    const amountColumn = candidate.dataset.columns.find((column) =>
      columnHasMeaning(column, input.amountMeaning),
    );
    if (!amountColumn) continue;

    return {
      dataset: candidate.dataset,
      amountColumn,
      dateColumn: selectDateColumn(candidate.dataset, input.preferSettlementDate),
      shopColumn: selectShopColumn(candidate.dataset),
      statusColumn: selectStatusColumn(candidate.dataset),
      businessCategoryColumn: selectBusinessCategoryColumn(candidate.dataset),
      billCategoryColumn: selectBillCategoryColumn(candidate.dataset),
    };
  }

  return null;
}

function selectDateColumn(
  dataset: CompanyDataContextDataset,
  preferSettlementDate: boolean,
): CompanyDataContextColumn | null {
  const preferredMeaning = preferSettlementDate ? 'settlement_date' : 'order_date';
  return (
    dataset.columns.find((column) => columnHasMeaning(column, preferredMeaning)) ||
    dataset.columns.find((column) => columnHasMeaning(column, 'date')) ||
    null
  );
}

function selectShopColumn(dataset: CompanyDataContextDataset): CompanyDataContextColumn | null {
  return (
    dataset.columns.find((column) => columnHasMeaning(column, 'shop')) ||
    dataset.columns.find((column) => /店铺|门店|shop|store/i.test(`${column.name} ${column.displayName}`)) ||
    null
  );
}

function selectStatusColumn(dataset: CompanyDataContextDataset): CompanyDataContextColumn | null {
  return (
    dataset.columns.find((column) => columnHasMeaning(column, 'status')) ||
    dataset.columns.find((column) => /状态|status/i.test(`${column.name} ${column.displayName}`)) ||
    null
  );
}

function selectBusinessCategoryColumn(dataset: CompanyDataContextDataset): CompanyDataContextColumn | null {
  return (
    dataset.columns.find((column) => columnHasMeaning(column, 'business_category')) ||
    dataset.columns.find((column) => /业务大类|业务类别|业务类型|交易类型|business.*(category|type)/i.test(`${column.name} ${column.displayName}`)) ||
    null
  );
}

function selectBillCategoryColumn(dataset: CompanyDataContextDataset): CompanyDataContextColumn | null {
  return (
    dataset.columns.find((column) => columnHasMeaning(column, 'bill_category')) ||
    dataset.columns.find((column) => /账单大类|账单类别|账单类型|收支类型|bill.*(category|type)/i.test(`${column.name} ${column.displayName}`)) ||
    null
  );
}

function sourceScore(dataset: CompanyDataContextDataset, sourceKind: SourceKind): number {
  const text = [
    dataset.datasetCode,
    dataset.datasetName,
    dataset.businessName,
    dataset.businessObjectType,
    dataset.searchText,
  ].join(' ');

  if (sourceKind === 'order') {
    return /订单|sold|order|交易订单/i.test(text) ? 10 : 0;
  }
  return /收支|账单|bill|settlement|资金|入账|打款/i.test(text) ? 10 : 0;
}

function shopScore(dataset: CompanyDataContextDataset, shopName?: string | null): number {
  const normalizedShop = shopName?.trim().toLowerCase();
  if (!normalizedShop) return 0;

  const text = [
    dataset.datasetCode,
    dataset.datasetName,
    dataset.businessName,
    dataset.searchText,
  ].join(' ').toLowerCase();
  return text.includes(normalizedShop) ? 100 : 0;
}

function columnHasMeaning(column: CompanyDataContextColumn, meaning: string): boolean {
  return column.businessMeanings.some((candidate) => candidate.toLowerCase() === meaning);
}
