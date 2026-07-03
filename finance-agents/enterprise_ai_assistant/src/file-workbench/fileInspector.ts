import { readFile } from 'node:fs/promises';
import path from 'node:path';

import ExcelJS from 'exceljs';

import type { FileSheetPreview, UploadedFileRoleHint } from './types.js';

export const ALLOWED_UPLOAD_EXTENSIONS = new Set(['.csv', '.xlsx']);

export interface InspectUploadedFileInput {
  path: string;
  originalFilename: string;
  contentType: string;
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
): Promise<{ sheets: FileSheetPreview[]; roleHint: UploadedFileRoleHint }> {
  if (input.originalFilename.toLowerCase().endsWith('.xlsx')) {
    return {
      roleHint: inferRoleHint(input.originalFilename),
      sheets: await inspectXlsx(input.path),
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
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.readFile(filePath);
  return workbook.worksheets.map((sheet) => {
    const headerRow = sheet.getRow(1);
    const values = Array.isArray(headerRow.values) ? headerRow.values : [];
    const headers = values
      .slice(1)
      .map((value) => String(value ?? '').trim())
      .filter(Boolean);
    return {
      name: sheet.name,
      rowCount: sheet.rowCount,
      columnCount: sheet.columnCount,
      headers,
      sampleRows: [],
    };
  });
}

function splitCsvLine(line: string): string[] {
  return line.split(',').map((value) => value.trim());
}

function rowFromValues(headers: string[], values: string[]): Record<string, unknown> {
  return Object.fromEntries(headers.map((header, index) => [header, values[index] ?? '']));
}
