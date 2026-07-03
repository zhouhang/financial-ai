import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';

import ExcelJS from 'exceljs';

import { resolveInputPath, resolveOutputPath } from './pathPolicy.js';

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
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.readFile(templatePath);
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
