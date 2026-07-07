import { readFile } from 'node:fs/promises';
import path from 'node:path';

import type ExcelJS from 'exceljs';

import { profileXlsxTemplate } from './templateProfiler.js';
import type { TemplateProfile } from './templateTypes.js';
import type { FileSheetPreview, UploadedFileRoleHint } from './types.js';
import { loadXlsxWorkbook } from './xlsxWorkbook.js';

export const ALLOWED_UPLOAD_EXTENSIONS = new Set(['.csv', '.xlsx']);
const XLSX_PREVIEW_ROW_LIMIT = 8;
const XLSX_PREVIEW_COLUMN_LIMIT = 20;

export interface InspectUploadedFileInput {
  path: string;
  originalFilename: string;
  contentType: string;
  checksum?: string;
}

export interface InspectedUploadedFile {
  sheets: FileSheetPreview[];
  roleHint: UploadedFileRoleHint;
  templateProfile?: TemplateProfile;
}

export function isAllowedUploadFilename(filename: string): boolean {
  return ALLOWED_UPLOAD_EXTENSIONS.has(path.extname(filename).toLowerCase());
}

export function inferRoleHint(filename: string): UploadedFileRoleHint {
  const lower = filename.toLowerCase();
  if (lower.includes('template') || filename.includes('模板')) return 'template';
  return 'source';
}

export async function inspectUploadedFile(
  input: InspectUploadedFileInput,
): Promise<InspectedUploadedFile> {
  if (input.originalFilename.toLowerCase().endsWith('.xlsx')) {
    const profile = await profileXlsxTemplate({
      filePath: input.path,
      originalFilename: input.originalFilename,
      checksum: input.checksum || '',
    });
    return {
      roleHint: profile.classifiedRole,
      sheets: await inspectXlsx(input.path),
      templateProfile: profile,
    };
  }
  return {
    roleHint: inferRoleHint(input.originalFilename),
    sheets: [await inspectCsv(input.path, input.originalFilename)],
  };
}

async function inspectCsv(filePath: string, filename: string): Promise<FileSheetPreview> {
  const raw = await readFile(filePath, 'utf-8');
  const lines = raw.split(/\r?\n/).filter(Boolean);
  const headers = splitCsvLine(lines[0] || '');
  return {
    name: path.basename(filename),
    rowCount: lines.length,
    columnCount: headers.length,
    headers,
    sampleRows: lines.slice(1, 6).map((line) => rowFromValues(headers, splitCsvLine(line))),
  };
}

async function inspectXlsx(filePath: string): Promise<FileSheetPreview[]> {
  const workbook = await loadXlsxWorkbook(filePath);
  return workbook.worksheets.map((sheet) => {
    const headerRow = sheet.getRow(1);
    const headerCells = Array.from({ length: sheet.columnCount }, (_, index) => {
      const columnIndex = index + 1;
      return {
        columnIndex,
        header: cellValueForPreview(headerRow.getCell(columnIndex).value).trim(),
      };
    }).filter((cell) => cell.header);
    const headers = headerCells.map((cell) => cell.header);
    return {
      name: sheet.name,
      rowCount: sheet.rowCount,
      columnCount: sheet.columnCount,
      headers,
      sampleRows: xlsxSampleRows(sheet, headerCells),
      previewRows: xlsxPreviewRows(sheet),
    };
  });
}

function xlsxSampleRows(
  sheet: ExcelJS.Worksheet,
  headerCells: Array<{ columnIndex: number; header: string }>,
): Record<string, unknown>[] {
  if (!headerCells.length) return [];
  const rows: Record<string, unknown>[] = [];
  const lastRow = Math.min(sheet.rowCount, 6);
  for (let rowIndex = 2; rowIndex <= lastRow; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    const values = headerCells.map(({ columnIndex }) =>
      cellValueForPreview(row.getCell(columnIndex).value),
    );
    if (values.some((value) => value.trim())) {
      rows.push(rowFromValues(headerCells.map((cell) => cell.header), values));
    }
  }
  return rows;
}

function xlsxPreviewRows(sheet: ExcelJS.Worksheet): string[][] {
  const rowLimit = Math.min(sheet.rowCount, XLSX_PREVIEW_ROW_LIMIT);
  const columnLimit = Math.min(sheet.columnCount, XLSX_PREVIEW_COLUMN_LIMIT);
  const rows: string[][] = [];
  for (let rowIndex = 1; rowIndex <= rowLimit; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    const values = Array.from({ length: columnLimit }, (_, index) =>
      cellValueForPreview(row.getCell(index + 1).value),
    );
    if (values.some((value) => value.trim())) {
      rows.push(values);
    }
  }
  return rows;
}

function cellValueForPreview(value: ExcelJS.CellValue): string {
  if (value === null || value === undefined) return '';
  if (value instanceof Date) return value.toISOString();
  if (typeof value !== 'object') return String(value);
  if ('richText' in value && Array.isArray(value.richText)) {
    return value.richText.map((part) => part.text).join('');
  }
  if ('text' in value && value.text !== undefined) {
    return String(value.text);
  }
  if ('result' in value) {
    return cellValueForPreview(value.result as ExcelJS.CellValue);
  }
  if ('formula' in value && value.formula !== undefined) {
    return String(value.formula);
  }
  return '';
}

function splitCsvLine(line: string): string[] {
  return line.split(',').map((value) => value.trim());
}

function rowFromValues(headers: string[], values: string[]): Record<string, unknown> {
  return Object.fromEntries(headers.map((header, index) => [header, values[index] ?? '']));
}
