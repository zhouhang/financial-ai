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
});
