import type ExcelJS from 'exceljs';

import {
  type TemplateClassifiedRole,
  type TemplateFormulaCell,
  type TemplateHeaderCell,
  type TemplateProfile,
  type TemplateRegion,
  type TemplateSheetProfile,
  type TemplateWritableArea,
} from './templateTypes.js';
import { loadXlsxWorkbook } from './xlsxWorkbook.js';

const HEADER_SCAN_ROW_LIMIT = 12;
const PREVIEW_ROW_LIMIT = 8;
const PREVIEW_COLUMN_LIMIT = 20;

export interface ProfileXlsxTemplateInput {
  filePath: string;
  originalFilename: string;
  checksum: string;
}

interface HeaderRowCandidate {
  row: number;
  firstColumn: number;
  lastColumn: number;
  score: number;
}

interface WorkbookClassification {
  role: TemplateClassifiedRole;
  confidence: number;
  reasons: string[];
}

interface ProfiledSheet {
  profile: TemplateSheetProfile;
  formattingSignals: number;
}

export async function profileXlsxTemplate(
  input: ProfileXlsxTemplateInput,
): Promise<TemplateProfile> {
  const workbook = await loadXlsxWorkbook(input.filePath);
  const profiledSheets = workbook.worksheets.map(profileSheet);
  const classification = classifyWorkbook(input.originalFilename, profiledSheets);
  return {
    profileVersion: 1,
    workbookFingerprint: input.checksum || `${input.originalFilename}:${profiledSheets.length}`,
    classifiedRole: classification.role,
    confidence: classification.confidence,
    reasons: classification.reasons,
    sheets: profiledSheets.map((sheet) => sheet.profile),
  };
}

function profileSheet(sheet: ExcelJS.Worksheet): ProfiledSheet {
  const header = findHeaderRow(sheet);
  const region = header ? detailRegion(sheet, header) : undefined;
  const writableAreas: TemplateWritableArea[] = region?.bodyRange
    ? [{ range: region.bodyRange, reason: 'detail table body below detected headers' }]
    : [];

  return {
    profile: {
      name: sheet.name,
      rowCount: Math.max(sheet.rowCount, 1),
      columnCount: Math.max(sheet.columnCount, 1),
      mergedCells: extractMergedCells(sheet),
      formulas: extractFormulas(sheet),
      regions: region ? [region] : [],
      writableAreas,
      previewRows: previewSheetRows(sheet),
    },
    formattingSignals: countFormattingSignals(sheet),
  };
}

function classifyWorkbook(
  originalFilename: string,
  sheets: ProfiledSheet[],
): WorkbookClassification {
  const reasons: string[] = [];
  const lowerName = originalFilename.toLowerCase();
  let templateScore = 0;
  let hasFilenameTemplateHint = false;

  if (
    lowerName.includes('template') ||
    lowerName.includes('blank') ||
    originalFilename.includes('模板') ||
    originalFilename.includes('空白')
  ) {
    hasFilenameTemplateHint = true;
    templateScore += 0.35;
    reasons.push('filename suggests a template');
  }

  const mergedCount = sheets.reduce((count, sheet) => count + sheet.profile.mergedCells.length, 0);
  if (mergedCount > 0) {
    templateScore += 0.15;
    reasons.push('workbook contains merged cells');
  }

  const formulaCount = sheets.reduce((count, sheet) => count + sheet.profile.formulas.length, 0);
  if (formulaCount > 0) {
    templateScore += 0.2;
    reasons.push('workbook contains formulas');
  }

  const formattingSignalCount = sheets.reduce(
    (count, sheet) => count + sheet.formattingSignals,
    0,
  );
  if (formattingSignalCount > 0) {
    templateScore += 0.35;
    reasons.push('workbook contains formatting signals');
  }

  const writableDetailCount = sheets.reduce(
    (count, sheet) => count + sheet.profile.regions.filter((region) => region.writable).length,
    0,
  );
  if (writableDetailCount > 0) {
    templateScore += 0.2;
    reasons.push('workbook has a writable detail table region');
  }

  const hasSparseSkeleton = sheets.some(
    (sheet) => sheet.profile.rowCount <= 12 && sheet.profile.regions.length > 0,
  );
  if (hasSparseSkeleton) {
    templateScore += 0.1;
    reasons.push('workbook is sparse with a detected table skeleton');
  }

  const denseSource = sheets.some((sheet) => {
    const firstRegion = sheet.profile.regions[0];
    if (!firstRegion || !firstRegion.headerRange) return false;
    const previewDataRows = sheet.profile.previewRows.slice(1).filter((row) =>
      row.some((value) => value.trim()),
    ).length;
    return sheet.profile.rowCount >= 15 && firstRegion.headers.length >= 2 && previewDataRows >= 5;
  });

  const confidence = clamp(templateScore);
  const hasStrongTemplateIndicator =
    hasFilenameTemplateHint || mergedCount > 0 || formulaCount > 0 || hasSparseSkeleton;
  if (denseSource && !hasStrongTemplateIndicator) {
    return {
      role: 'source',
      confidence: clamp(0.85 - Math.min(templateScore, 0.4)),
      reasons: ['worksheet rows look like dense source data'],
    };
  }
  if (templateScore >= 0.65) {
    return { role: 'template', confidence, reasons };
  }
  if (denseSource && templateScore < 0.45) {
    return {
      role: 'source',
      confidence: clamp(0.85 - templateScore),
      reasons: ['worksheet rows look like dense source data'],
    };
  }
  return {
    role: 'unknown',
    confidence: clamp(Math.max(0.35, 1 - Math.abs(0.5 - templateScore))),
    reasons: reasons.length ? reasons : ['workbook does not strongly match template or source'],
  };
}

function findHeaderRow(sheet: ExcelJS.Worksheet): HeaderRowCandidate | undefined {
  const rowLimit = Math.min(sheet.rowCount, HEADER_SCAN_ROW_LIMIT);
  let best: HeaderRowCandidate | undefined;

  for (let rowIndex = 1; rowIndex <= rowLimit; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    const occupiedColumns: number[] = [];
    const uniqueTexts = new Set<string>();
    let textCells = 0;

    row.eachCell({ includeEmpty: false }, (cell, columnIndex) => {
      const text = cellText(cell.value).trim();
      if (!text) return;
      occupiedColumns.push(columnIndex);
      uniqueTexts.add(text);
      if (!looksNumeric(text)) textCells += 1;
    });

    if (occupiedColumns.length < 2 || textCells < 2 || uniqueTexts.size < 2) continue;
    const firstColumn = Math.min(...occupiedColumns);
    const lastColumn = Math.max(...occupiedColumns);
    const contiguousWidth = lastColumn - firstColumn + 1;
    const density = occupiedColumns.length / contiguousWidth;
    const score = textCells * 2 + occupiedColumns.length + density - rowIndex * 0.05;
    const candidate = { row: rowIndex, firstColumn, lastColumn, score };
    if (!best || candidate.score > best.score) best = candidate;
  }

  return best;
}

function extractHeaders(
  sheet: ExcelJS.Worksheet,
  header: HeaderRowCandidate,
): TemplateHeaderCell[] {
  const row = sheet.getRow(header.row);
  const headers: TemplateHeaderCell[] = [];
  for (let column = header.firstColumn; column <= header.lastColumn; column += 1) {
    const label = cellText(row.getCell(column).value).trim();
    if (!label) continue;
    headers.push({
      label,
      row: header.row,
      column,
      address: `${columnName(column)}${header.row}`,
    });
  }
  return headers;
}

function detailRegion(
  sheet: ExcelJS.Worksheet,
  header: HeaderRowCandidate,
): TemplateRegion | undefined {
  const headers = extractHeaders(sheet, header);
  if (headers.length < 2) return undefined;

  const bodyStartRow = header.row + 1;
  const bodyEndRow = Math.max(bodyStartRow, sheet.rowCount);
  const headerRange = `${columnName(header.firstColumn)}${header.row}:${
    columnName(header.lastColumn)
  }${header.row}`;
  const bodyRange = `${columnName(header.firstColumn)}${bodyStartRow}:${
    columnName(header.lastColumn)
  }${bodyEndRow}`;

  return {
    id: `${sheet.name}:detail:${header.row}`,
    kind: 'detail_table',
    sheetName: sheet.name,
    headerRange,
    bodyRange,
    headers,
    writable: true,
    confidence: clamp(0.55 + Math.min(headers.length, 6) * 0.05),
  };
}

function extractMergedCells(sheet: ExcelJS.Worksheet): string[] {
  const model = sheet.model as ExcelJS.WorksheetModel & { merges?: string[] };
  return [...(model.merges ?? [])].sort();
}

function extractFormulas(sheet: ExcelJS.Worksheet): TemplateFormulaCell[] {
  const formulas: TemplateFormulaCell[] = [];
  sheet.eachRow({ includeEmpty: false }, (row) => {
    row.eachCell({ includeEmpty: false }, (cell) => {
      const formula = formulaText(cell.value);
      if (formula) {
        formulas.push({ address: cell.address, formula });
      }
    });
  });
  return formulas.sort((left, right) => left.address.localeCompare(right.address));
}

function countFormattingSignals(sheet: ExcelJS.Worksheet): number {
  let count = 0;

  for (let rowIndex = 1; rowIndex <= sheet.rowCount; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    if (row.height !== undefined) count += 1;
  }

  for (let columnIndex = 1; columnIndex <= sheet.columnCount; columnIndex += 1) {
    const column = sheet.getColumn(columnIndex);
    if (column.width !== undefined) count += 1;
  }

  sheet.eachRow({ includeEmpty: false }, (row) => {
    row.eachCell({ includeEmpty: false }, (cell) => {
      if (hasCellStyle(cell)) count += 1;
    });
  });

  return count;
}

function hasCellStyle(cell: ExcelJS.Cell): boolean {
  return (
    hasObjectKeys(cell.font) ||
    hasObjectKeys(cell.fill) ||
    hasObjectKeys(cell.border) ||
    hasObjectKeys(cell.alignment) ||
    Boolean(cell.numFmt)
  );
}

function hasObjectKeys(value: unknown): boolean {
  return typeof value === 'object' && value !== null && Object.keys(value).length > 0;
}

function previewSheetRows(sheet: ExcelJS.Worksheet): string[][] {
  const rowLimit = Math.min(sheet.rowCount, PREVIEW_ROW_LIMIT);
  const columnLimit = Math.min(sheet.columnCount, PREVIEW_COLUMN_LIMIT);
  const rows: string[][] = [];
  for (let rowIndex = 1; rowIndex <= rowLimit; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    const values = Array.from({ length: columnLimit }, (_, index) =>
      cellText(row.getCell(index + 1).value),
    );
    if (values.some((value) => value.trim())) {
      rows.push(values);
    }
  }
  return rows;
}

function cellText(value: ExcelJS.CellValue): string {
  if (value === null || value === undefined) return '';
  if (value instanceof Date) return value.toISOString();
  if (typeof value !== 'object') return String(value);
  if ('richText' in value && Array.isArray(value.richText)) {
    return value.richText.map((part) => part.text).join('');
  }
  if ('text' in value && value.text !== undefined) {
    return String(value.text);
  }
  if ('result' in value && value.result !== undefined) {
    return cellText(value.result as ExcelJS.CellValue);
  }
  if ('formula' in value && value.formula !== undefined) {
    return String(value.formula);
  }
  if ('error' in value && value.error !== undefined) {
    return String(value.error);
  }
  return '';
}

function formulaText(value: ExcelJS.CellValue): string | undefined {
  if (value === null || value === undefined || typeof value !== 'object') return undefined;
  if ('formula' in value && value.formula !== undefined) return String(value.formula);
  if ('sharedFormula' in value && value.sharedFormula !== undefined) {
    return String(value.sharedFormula);
  }
  return undefined;
}

function columnName(column: number): string {
  let current = column;
  let name = '';
  while (current > 0) {
    const remainder = (current - 1) % 26;
    name = String.fromCharCode(65 + remainder) + name;
    current = Math.floor((current - 1) / 26);
  }
  return name;
}

function looksNumeric(value: string): boolean {
  return /^-?\d+(?:\.\d+)?$/.test(value);
}

function clamp(value: number): number {
  return Math.max(0, Math.min(1, Number(value.toFixed(2))));
}
