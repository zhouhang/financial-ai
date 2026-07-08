import { readFile } from 'node:fs/promises';
import path from 'node:path';

import type ExcelJS from 'exceljs';

import { resolveInputPath } from './pathPolicy.js';
import { loadXlsxWorkbook } from './xlsxWorkbook.js';

export interface ReadUploadedTableRowsInput {
  workDir: string;
  relativePath: string;
  sheetName?: string;
  headerRow?: number;
  maxRows: number;
}

export interface ReadUploadedTableRowsOutput {
  sheetName: string;
  columns: string[];
  rows: Record<string, unknown>[];
  rowCount: number;
  truncated: boolean;
}

export async function readUploadedTableRows(
  input: ReadUploadedTableRowsInput,
): Promise<ReadUploadedTableRowsOutput> {
  const filePath = resolveInputPath(input.workDir, input.relativePath);
  const extension = path.extname(filePath).toLowerCase();
  if (extension === '.csv') {
    return readCsvRows(filePath, input.maxRows);
  }
  if (extension === '.xlsx') {
    return readXlsxRows(filePath, input);
  }
  throw new Error('仅支持读取 .csv 或 .xlsx 上传文件');
}

async function readCsvRows(
  filePath: string,
  maxRows: number,
): Promise<ReadUploadedTableRowsOutput> {
  const raw = await readFile(filePath, 'utf-8');
  const parsedRows = parseCsv(raw).filter((row) => row.some((value) => value.trim()));
  const columns = uniqueColumns(parsedRows[0] || []);
  const dataRows = parsedRows.slice(1);
  const rows = dataRows.slice(0, maxRows).map((values) => rowObject(columns, values));
  return {
    sheetName: path.basename(filePath),
    columns,
    rows,
    rowCount: dataRows.length,
    truncated: dataRows.length > rows.length,
  };
}

async function readXlsxRows(
  filePath: string,
  input: ReadUploadedTableRowsInput,
): Promise<ReadUploadedTableRowsOutput> {
  const workbook = await loadXlsxWorkbook(filePath);
  const sheet = input.sheetName
    ? workbook.getWorksheet(input.sheetName)
    : workbook.worksheets[0];
  if (!sheet) {
    throw new Error(`上传文件中找不到工作表：${input.sheetName || '首个工作表'}`);
  }

  const headerRowIndex = input.headerRow || detectHeaderRow(sheet);
  const headerRow = sheet.getRow(headerRowIndex);
  const columnIndexes: number[] = [];
  const rawHeaders: string[] = [];
  headerRow.eachCell({ includeEmpty: false }, (cell, columnIndex) => {
    const text = cellText(cell.value).trim();
    if (!text) return;
    columnIndexes.push(columnIndex);
    rawHeaders.push(text);
  });
  const columns = uniqueColumns(rawHeaders);
  if (columns.length === 0) {
    throw new Error(`上传文件中找不到表头：${sheet.name}`);
  }

  const rows: Record<string, unknown>[] = [];
  let rowCount = 0;
  for (let rowIndex = headerRowIndex + 1; rowIndex <= sheet.rowCount; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    const values = columnIndexes.map((columnIndex) => cellToJsonValue(row.getCell(columnIndex).value));
    if (values.every((value) => String(value ?? '').trim() === '')) {
      continue;
    }
    rowCount += 1;
    if (rows.length < input.maxRows) {
      rows.push(Object.fromEntries(columns.map((column, index) => [column, values[index] ?? ''])));
    }
  }

  return {
    sheetName: sheet.name,
    columns,
    rows,
    rowCount,
    truncated: rowCount > rows.length,
  };
}

function detectHeaderRow(sheet: ExcelJS.Worksheet): number {
  const rowLimit = Math.min(sheet.rowCount, 20);
  let best = 1;
  let bestScore = 0;
  for (let rowIndex = 1; rowIndex <= rowLimit; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    const texts: string[] = [];
    row.eachCell({ includeEmpty: false }, (cell) => {
      const text = cellText(cell.value).trim();
      if (text) texts.push(text);
    });
    const nonNumericTexts = texts.filter((value) => !/^-?\d+(?:\.\d+)?$/.test(value));
    const score = nonNumericTexts.length * 2 + new Set(texts).size - rowIndex * 0.05;
    if (texts.length >= 2 && nonNumericTexts.length >= 2 && score > bestScore) {
      best = rowIndex;
      bestScore = score;
    }
  }
  return best;
}

function uniqueColumns(headers: string[]): string[] {
  const counts = new Map<string, number>();
  return headers.map((header, index) => {
    const base = header.trim() || `列${index + 1}`;
    const count = counts.get(base) || 0;
    counts.set(base, count + 1);
    return count === 0 ? base : `${base}_${count + 1}`;
  });
}

function rowObject(columns: string[], values: string[]): Record<string, unknown> {
  return Object.fromEntries(columns.map((column, index) => [column, values[index] ?? '']));
}

function parseCsv(raw: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let inQuotes = false;

  for (let index = 0; index < raw.length; index += 1) {
    const char = raw[index];
    const next = raw[index + 1];
    if (inQuotes) {
      if (char === '"' && next === '"') {
        cell += '"';
        index += 1;
      } else if (char === '"') {
        inQuotes = false;
      } else {
        cell += char;
      }
      continue;
    }
    if (char === '"') {
      inQuotes = true;
    } else if (char === ',') {
      row.push(cell);
      cell = '';
    } else if (char === '\n') {
      row.push(cell.replace(/\r$/, ''));
      rows.push(row);
      row = [];
      cell = '';
    } else {
      cell += char;
    }
  }

  if (cell || row.length > 0) {
    row.push(cell.replace(/\r$/, ''));
    rows.push(row);
  }
  return rows;
}

function cellToJsonValue(value: ExcelJS.CellValue): unknown {
  if (value === null || value === undefined) return '';
  if (value instanceof Date) return value.toISOString();
  if (typeof value !== 'object') return value;
  if ('result' in value && value.result !== undefined) {
    return cellToJsonValue(value.result as ExcelJS.CellValue);
  }
  return cellText(value);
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
