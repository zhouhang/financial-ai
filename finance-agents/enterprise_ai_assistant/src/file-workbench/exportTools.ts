import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';

import ExcelJS from 'exceljs';

import { resolveInputPath, resolveOutputPath } from './pathPolicy.js';
import type { TemplateFillOperation, TemplateFillPlan } from './templateTypes.js';
import { loadXlsxWorkbook } from './xlsxWorkbook.js';

export interface ExportRowsInput {
  workDir: string;
  filename: string;
  description: string;
  rows: Array<Record<string, unknown>>;
}

export async function exportRowsToCsv(input: ExportRowsInput): Promise<{ relativePath: string }> {
  const outputPath = resolveOutputPath(input.workDir, input.filename);
  await mkdir(path.dirname(outputPath), { recursive: true });
  const headers = Object.keys(input.rows[0] || {});
  const lines = [
    ['说明', escapeCsv(input.description)].join(','),
    '',
    headers.map(escapeCsv).join(','),
    ...input.rows.map((row) => headers.map((header) => escapeCsv(row[header])).join(',')),
  ];
  await writeFile(outputPath, `${lines.join('\n')}\n`, 'utf-8');
  return { relativePath: path.basename(outputPath) };
}

export async function exportRowsToXlsx(input: ExportRowsInput): Promise<{ relativePath: string }> {
  const outputPath = resolveOutputPath(input.workDir, input.filename);
  await mkdir(path.dirname(outputPath), { recursive: true });
  const workbook = new ExcelJS.Workbook();
  const summary = workbook.addWorksheet('摘要');
  summary.addRow(['说明']);
  summary.addRow([input.description]);
  const detail = workbook.addWorksheet('明细');
  const headers = Object.keys(input.rows[0] || {});
  detail.addRow(headers);
  input.rows.forEach((row) => detail.addRow(headers.map((header) => row[header] ?? '')));
  await workbook.xlsx.writeFile(outputPath);
  return { relativePath: path.basename(outputPath) };
}

export async function fillXlsxTemplateBasic(input: {
  workDir: string;
  templateRelativePath: string;
  filename: string;
  placeholders: Record<string, string | number>;
  description: string;
}): Promise<{ relativePath: string }> {
  // 模板路径来自 agent，必须限定在 inputs/ 下（resolveInputPath 抛错即 400）。
  const templatePath = resolveInputPath(input.workDir, input.templateRelativePath);
  const outputPath = resolveOutputPath(input.workDir, input.filename);
  await mkdir(path.dirname(outputPath), { recursive: true });
  const workbook = await loadXlsxWorkbook(templatePath);
  workbook.eachSheet((sheet) => {
    sheet.eachRow((row) => {
      row.eachCell((cell) => {
        if (typeof cell.value === 'string') {
          cell.value = cell.value.replace(/\{\{([^{}]+)\}\}/g, (_match, key: string) =>
            String(input.placeholders[key.trim()] ?? ''),
          );
        }
      });
    });
  });
  const summary = workbook.getWorksheet('摘要') || workbook.addWorksheet('摘要');
  summary.getCell('A1').value = '说明';
  summary.getCell('A2').value = input.description;
  await workbook.xlsx.writeFile(outputPath);
  return { relativePath: path.basename(outputPath) };
}

export interface FilledXlsxTemplatePlanOutput {
  relativePath: string;
  rowCount: number;
  warnings: string[];
}

export async function fillXlsxTemplatePlan(input: {
  workDir: string;
  plan: TemplateFillPlan;
}): Promise<FilledXlsxTemplatePlanOutput> {
  if (input.plan.requires_confirmation) {
    throw new Error('填充计划需要用户确认后才能执行');
  }
  const templatePath = resolveInputPath(input.workDir, input.plan.target.template_relative_path);
  const outputPath = resolveOutputPath(input.workDir, input.plan.target.output_filename);
  await mkdir(path.dirname(outputPath), { recursive: true });

  const workbook = await loadXlsxWorkbook(templatePath);
  const warnings: string[] = [];
  let rowCount = 0;

  for (const operation of input.plan.operations) {
    if (operation.type === 'append_rows') {
      rowCount += applyAppendRowsOperation(workbook, operation, warnings);
    } else {
      applyFillCellsOperation(workbook, operation);
    }
  }

  writeTemplateFillAuditSheet(workbook, input.plan, rowCount, warnings);
  await workbook.xlsx.writeFile(outputPath);
  return { relativePath: path.basename(outputPath), rowCount, warnings };
}

type AppendRowsOperation = Extract<TemplateFillOperation, { type: 'append_rows' }>;
type FillCellsOperation = Extract<TemplateFillOperation, { type: 'fill_cells' }>;

function applyAppendRowsOperation(
  workbook: ExcelJS.Workbook,
  operation: AppendRowsOperation,
  warnings: string[],
): number {
  const sheet = workbook.getWorksheet(operation.sheet_name);
  if (!sheet) {
    throw new Error(`模板中找不到工作表：${operation.sheet_name}`);
  }

  const headerColumns = findHeaderColumns(sheet, operation);
  const targetColumns = operation.mappings.map((mapping) => {
    const column = headerColumns.get(normalizeHeader(mapping.target_header));
    if (!column) {
      throw new Error(`模板中没有匹配字段：${operation.sheet_name}/${mapping.target_header}`);
    }
    return { mapping, column };
  });
  const minColumn = Math.min(...targetColumns.map((item) => item.column));
  const maxColumn = Math.max(...targetColumns.map((item) => item.column));
  ensureWritableCapacity(sheet, operation, minColumn, maxColumn);

  const styleSourceRowIndex = operation.style_source_row || operation.start_row;
  const styleSourceRow = sheet.getRow(styleSourceRowIndex);
  for (let rowOffset = 0; rowOffset < operation.rows.length; rowOffset += 1) {
    const sourceRow = operation.rows[rowOffset] ?? {};
    const targetRow = sheet.getRow(operation.start_row + rowOffset);
    copyRowPresentation(styleSourceRow, targetRow, minColumn, maxColumn);
    for (const { mapping, column } of targetColumns) {
      const cell = targetRow.getCell(column);
      if (cellHasFormula(cell.value)) {
        throw new Error(`模板填充会覆盖公式单元格：${cell.address}`);
      }
      setCellValue(cell, resolveMappingValue(mapping, sourceRow, operation.start_row + rowOffset));
    }
    targetRow.commit();
  }

  if (operation.rows.length === 0) {
    warnings.push(`未向 ${operation.sheet_name} 写入明细行`);
  }
  return operation.rows.length;
}

function applyFillCellsOperation(workbook: ExcelJS.Workbook, operation: FillCellsOperation): void {
  const sheet = workbook.getWorksheet(operation.sheet_name);
  if (!sheet) {
    throw new Error(`模板中找不到工作表：${operation.sheet_name}`);
  }
  for (const item of operation.cells) {
    setCellValue(sheet.getCell(item.address), item.value);
  }
}

function findHeaderColumns(
  sheet: ExcelJS.Worksheet,
  operation: AppendRowsOperation,
): Map<string, number> {
  const wanted = new Set(operation.mappings.map((mapping) => normalizeHeader(mapping.target_header)));
  let best = new Map<string, number>();
  let bestScore = 0;
  const firstCandidateRow = Math.max(1, operation.start_row - 12);
  const lastCandidateRow = Math.max(1, operation.start_row - 1);

  for (let rowIndex = lastCandidateRow; rowIndex >= firstCandidateRow; rowIndex -= 1) {
    const row = sheet.getRow(rowIndex);
    const found = new Map<string, number>();
    row.eachCell({ includeEmpty: false }, (cell, column) => {
      const normalized = normalizeHeader(cellText(cell.value));
      if (wanted.has(normalized) && !found.has(normalized)) {
        found.set(normalized, column);
      }
    });
    if (found.size > bestScore) {
      best = found;
      bestScore = found.size;
    }
    if (bestScore === wanted.size) {
      break;
    }
  }

  return best;
}

function ensureWritableCapacity(
  sheet: ExcelJS.Worksheet,
  operation: AppendRowsOperation,
  minColumn: number,
  maxColumn: number,
): void {
  const blockingRow = findFirstBlockingRow(sheet, operation.start_row, minColumn, maxColumn);
  if (!blockingRow) {
    return;
  }
  const blankCapacity = blockingRow - operation.start_row;
  if (operation.rows.length > blankCapacity) {
    throw new Error(
      `模板可写区域不足：${operation.sheet_name} 从第 ${operation.start_row} 行起只有 ${blankCapacity} 行空白可写，计划写入 ${operation.rows.length} 行`,
    );
  }
}

function findFirstBlockingRow(
  sheet: ExcelJS.Worksheet,
  startRow: number,
  minColumn: number,
  maxColumn: number,
): number | null {
  for (let rowIndex = startRow; rowIndex <= sheet.rowCount; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    for (let column = minColumn; column <= maxColumn; column += 1) {
      if (cellHasContent(row.getCell(column).value)) {
        return rowIndex;
      }
    }
  }
  return null;
}

function copyRowPresentation(
  source: ExcelJS.Row,
  target: ExcelJS.Row,
  minColumn: number,
  maxColumn: number,
): void {
  if (source.height !== undefined) {
    target.height = source.height;
  }
  for (let column = minColumn; column <= maxColumn; column += 1) {
    const sourceCell = source.getCell(column);
    const targetCell = target.getCell(column);
    if (hasObjectKeys(sourceCell.style)) {
      targetCell.style = cloneJson(sourceCell.style);
    }
    if (sourceCell.numFmt) {
      targetCell.numFmt = sourceCell.numFmt;
    }
  }
}

function resolveMappingValue(
  mapping: AppendRowsOperation['mappings'][number],
  row: Record<string, unknown>,
  rowNumber: number,
): unknown {
  if (mapping.source_key !== undefined) {
    return row[mapping.source_key];
  }
  if (mapping.value !== undefined) {
    return mapping.value;
  }
  if (mapping.expression !== undefined) {
    return renderExpression(mapping.expression, row, rowNumber);
  }
  return null;
}

function renderExpression(expression: string, row: Record<string, unknown>, rowNumber: number): string {
  return expression.replace(/\{\{\s*([^{}]+?)\s*\}\}/g, (_match, key: string) => {
    if (key === 'row') {
      return String(rowNumber);
    }
    const value = row[key];
    if (value === null || value === undefined) {
      return '';
    }
    return String(value);
  });
}

function setCellValue(cell: ExcelJS.Cell, value: unknown): void {
  if (value === null || value === undefined) {
    cell.value = null;
    return;
  }
  if (value instanceof Date) {
    cell.value = value;
    return;
  }
  if (typeof value === 'number' || typeof value === 'string' || typeof value === 'boolean') {
    cell.value = value;
    return;
  }
  cell.value = JSON.stringify(value);
}

function writeTemplateFillAuditSheet(
  workbook: ExcelJS.Workbook,
  plan: TemplateFillPlan,
  rowCount: number,
  warnings: string[],
): void {
  const sheetName = 'AI填充说明';
  const existing = workbook.getWorksheet(sheetName);
  if (existing) {
    workbook.removeWorksheet(existing.id);
  }
  const sheet = workbook.addWorksheet(sheetName);
  sheet.columns = [
    { key: 'label', width: 18 },
    { key: 'value', width: 64 },
  ];
  sheet.addRow(['项目', '内容']);
  sheet.addRow(['数据来源', plan.audit.source_summary]);
  sheet.addRow(['时间范围', plan.audit.date_range]);
  sheet.addRow(['店铺范围', plan.audit.shop_scope]);
  sheet.addRow(['整理口径', plan.audit.basis]);
  sheet.addRow(['写入行数', rowCount]);
  sheet.addRow(['缺失输入', plan.audit.missing_inputs.length ? plan.audit.missing_inputs.join('；') : '无']);
  if (warnings.length > 0) {
    sheet.addRow(['提示', warnings.join('；')]);
  }
  sheet.getRow(1).font = { bold: true };
}

function cellHasContent(value: ExcelJS.CellValue): boolean {
  if (value === null || value === undefined) {
    return false;
  }
  if (cellHasFormula(value)) {
    return true;
  }
  return cellText(value).trim() !== '';
}

function cellHasFormula(value: ExcelJS.CellValue): boolean {
  return (
    typeof value === 'object' &&
    value !== null &&
    (('formula' in value && value.formula !== undefined) ||
      ('sharedFormula' in value && value.sharedFormula !== undefined))
  );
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

function normalizeHeader(value: string): string {
  return value.trim().replace(/\s+/g, '').replace(/[：:*]/g, '').toLowerCase();
}

function cloneJson<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function hasObjectKeys(value: unknown): boolean {
  return typeof value === 'object' && value !== null && Object.keys(value).length > 0;
}

function escapeCsv(value: unknown): string {
  let text = String(value ?? '');
  // 防 CSV 公式注入：字符串以 = + - @ 开头时前置单引号让 Excel 视为文本。
  // 只处理字符串——数字(-5)是合法负数，不能加前缀破坏数据。
  if (typeof value === 'string' && /^[=+\-@]/.test(text)) {
    text = `'${text}`;
  }
  if (/[",\n\r]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}
