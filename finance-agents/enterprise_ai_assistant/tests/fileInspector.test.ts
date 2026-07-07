import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import ExcelJS from 'exceljs';
import JSZip from 'jszip';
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
      expect(result.templateProfile).toMatchObject({
        profileVersion: 1,
        classifiedRole: 'template',
      });
      expect(result.sheets[0]).toMatchObject({
        name: '明细',
        rowCount: 2,
        columnCount: 2,
        headers: ['订单号', '金额'],
        previewRows: [
          ['订单号', '金额'],
          ['A1', '10'],
        ],
      });
      expect(result.sheets[0].sampleRows[0]).toEqual({ 订单号: 'A1', 金额: '10' });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('inspects xlsx templates even when optional comments parts are missing', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-inspect-xlsx-comments-'));
    try {
      const file = join(root, '店铺经营账单_空白模板.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单模板');
      sheet.addRow(['店铺', '账单日期', '订单金额']);
      sheet.addRow(['万游', '2026-07-01', 100]);
      await workbook.xlsx.writeFile(file);

      const zip = await JSZip.loadAsync(await readFile(file));
      zip.file(
        'xl/worksheets/_rels/sheet1.xml.rels',
        [
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
          '<Relationship Id="rIdBrokenComment" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="../comments1.xml"/>',
          '</Relationships>',
        ].join(''),
      );
      await writeFile(file, await zip.generateAsync({ type: 'nodebuffer' }));

      const result = await inspectUploadedFile({
        path: file,
        originalFilename: '店铺经营账单_空白模板.xlsx',
        contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      });

      expect(result.roleHint).toBe('template');
      expect(result.sheets[0]).toMatchObject({
        name: '账单模板',
        rowCount: 2,
        columnCount: 3,
        headers: ['店铺', '账单日期', '订单金额'],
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
