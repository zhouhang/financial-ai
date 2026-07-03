import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import ExcelJS from 'exceljs';
import { describe, expect, it } from 'vitest';

import { inspectUploadedFile, isAllowedUploadFilename } from '../src/file-workbench/fileInspector.js';

describe('file inspector', () => {
  it('allows only csv and xlsx filenames', () => {
    expect(isAllowedUploadFilename('orders.csv')).toBe(true);
    expect(isAllowedUploadFilename('模板.XLSX')).toBe(true);
    expect(isAllowedUploadFilename('legacy.xls')).toBe(false);
    expect(isAllowedUploadFilename('malware.exe')).toBe(false);
    expect(isAllowedUploadFilename('noext')).toBe(false);
  });

  it('inspects csv headers and samples', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-inspect-'));
    try {
      const file = join(root, 'orders.csv');
      await writeFile(file, '订单号,金额\nA1,10\nA2,20\n', 'utf-8');

      const result = await inspectUploadedFile({
        path: file,
        originalFilename: 'orders.csv',
        contentType: 'text/csv',
      });

      expect(result.roleHint).toBe('source');
      expect(result.sheets[0]).toMatchObject({
        name: 'orders.csv',
        rowCount: 3,
        columnCount: 2,
        headers: ['订单号', '金额'],
      });
      expect(result.sheets[0].sampleRows[0]).toEqual({ 订单号: 'A1', 金额: '10' });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('inspects xlsx sheets and headers and infers template role', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-inspect-xlsx-'));
    try {
      const file = join(root, 'template.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('明细');
      sheet.addRow(['订单号', '金额']);
      sheet.addRow(['A1', 10]);
      await workbook.xlsx.writeFile(file);

      const result = await inspectUploadedFile({
        path: file,
        originalFilename: 'template.xlsx',
        contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      });

      expect(result.roleHint).toBe('template');
      expect(result.sheets[0]).toMatchObject({
        name: '明细',
        rowCount: 2,
        columnCount: 2,
        headers: ['订单号', '金额'],
      });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('throws a parse error for a fake xlsx instead of returning garbage', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-inspect-bad-'));
    try {
      const file = join(root, 'fake.xlsx');
      await writeFile(file, 'not really xlsx', 'utf-8');

      await expect(
        inspectUploadedFile({
          path: file,
          originalFilename: 'fake.xlsx',
          contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        }),
      ).rejects.toThrow();
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
