import { mkdtemp, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import ExcelJS from 'exceljs';
import { describe, expect, it } from 'vitest';

import { profileXlsxTemplate } from '../src/file-workbench/templateProfiler.js';

describe('template profiler', () => {
  it('classifies sparse formatted workbook as a template', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-template-profile-'));
    try {
      const file = join(root, '店铺经营账单_空白模板.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单');
      sheet.mergeCells('A1:D1');
      sheet.getCell('A1').value = '店铺经营账单';
      sheet.getRow(3).values = ['店铺', '账单日期', '订单数', '金额'];
      sheet.getCell('D8').value = { formula: 'SUM(D4:D7)' };
      sheet.getRow(4).height = 22;
      await workbook.xlsx.writeFile(file);

      const profile = await profileXlsxTemplate({
        filePath: file,
        originalFilename: '店铺经营账单_空白模板.xlsx',
        checksum: 'sha256:test',
      });

      expect(profile.classifiedRole).toBe('template');
      expect(profile.confidence).toBeGreaterThanOrEqual(0.7);
      expect(profile.sheets[0].mergedCells).toContain('A1:D1');
      expect(profile.sheets[0].formulas).toEqual([{ address: 'D8', formula: 'SUM(D4:D7)' }]);
      expect(profile.sheets[0].regions[0]).toMatchObject({
        kind: 'detail_table',
        sheetName: '账单',
        headerRange: 'A3:D3',
        writable: true,
      });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('classifies dense raw data workbook as a source', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-source-profile-'));
    try {
      const file = join(root, 'orders.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('订单明细');
      sheet.addRow(['订单号', '店铺', '金额']);
      for (let index = 0; index < 20; index += 1) {
        sheet.addRow([`A${index}`, '万游', index + 1]);
      }
      await workbook.xlsx.writeFile(file);

      const profile = await profileXlsxTemplate({
        filePath: file,
        originalFilename: 'orders.xlsx',
        checksum: 'sha256:test',
      });

      expect(profile.classifiedRole).toBe('source');
      expect(profile.sheets[0].regions[0].headers.map((h) => h.label)).toEqual([
        '订单号',
        '店铺',
        '金额',
      ]);
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('classifies dense formatted source workbook as a source', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-formatted-source-profile-'));
    try {
      const file = join(root, 'orders-export.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('Orders');
      sheet.addRow(['Order ID', 'Shop', 'Amount']);
      sheet.getRow(1).font = { bold: true };
      sheet.getRow(1).fill = {
        type: 'pattern',
        pattern: 'solid',
        fgColor: { argb: 'FFEFEFEF' },
      };
      sheet.getColumn(1).width = 18;
      sheet.getColumn(3).width = 12;
      for (let index = 0; index < 20; index += 1) {
        sheet.addRow([`A${index}`, 'Wanyou', index + 1]);
      }
      await workbook.xlsx.writeFile(file);

      const profile = await profileXlsxTemplate({
        filePath: file,
        originalFilename: 'orders-export.xlsx',
        checksum: 'sha256:test',
      });

      expect(profile.classifiedRole).toBe('source');
      expect(profile.reasons).toEqual(['worksheet rows look like dense source data']);
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('uses formatting signals to classify sparse workbook templates', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-formatted-profile-'));
    try {
      const file = join(root, 'business-report.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('Report');
      sheet.getRow(3).values = ['Shop', 'Report Date', 'Order Count', 'Amount'];
      sheet.getRow(4).height = 24;
      sheet.getColumn(4).width = 16;
      sheet.getCell('A3').font = { bold: true };
      sheet.getCell('B3').fill = {
        type: 'pattern',
        pattern: 'solid',
        fgColor: { argb: 'FFEFEFEF' },
      };
      sheet.getCell('C3').alignment = { horizontal: 'center' };
      sheet.getCell('D4').numFmt = '#,##0.00';
      await workbook.xlsx.writeFile(file);

      const profile = await profileXlsxTemplate({
        filePath: file,
        originalFilename: 'business-report.xlsx',
        checksum: 'sha256:test',
      });

      expect(profile.classifiedRole).toBe('template');
      expect(profile.confidence).toBeGreaterThanOrEqual(0.65);
      expect(profile.reasons).toContain('workbook contains formatting signals');
      expect(profile.sheets[0]).not.toHaveProperty('formattingSignals');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('profiles shared formula cells', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-shared-formula-profile-'));
    try {
      const file = join(root, 'formula-template.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('Summary');
      sheet.getRow(1).values = ['Name', 'Value', 'Tax', 'Total'];
      sheet.getRow(2).values = ['A', 10, 1];
      sheet.getRow(3).values = ['B', 20, 2];
      sheet.getCell('D2').value = { formula: 'B2+C2', result: 11 };
      sheet.getCell('D3').value = { sharedFormula: 'D2', result: 22 };
      await workbook.xlsx.writeFile(file);

      const profile = await profileXlsxTemplate({
        filePath: file,
        originalFilename: 'formula-template.xlsx',
        checksum: 'sha256:test',
      });

      expect(profile.sheets[0].formulas).toEqual([
        { address: 'D2', formula: 'B2+C2' },
        { address: 'D3', formula: 'D2' },
      ]);
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
