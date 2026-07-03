import { mkdir, mkdtemp, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import ExcelJS from 'exceljs';
import { describe, expect, it } from 'vitest';

import {
  exportRowsToCsv,
  exportRowsToXlsx,
  fillXlsxTemplateBasic,
} from '../src/file-workbench/exportTools.js';

describe('file workbench export tools', () => {
  it('exports rows to csv with a description block and formula-injection guard', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-export-'));
    try {
      await mkdir(join(root, 'outputs'));
      const output = await exportRowsToCsv({
        workDir: root,
        filename: 'summary.csv',
        description: '统计口径：按订单日期',
        rows: [
          { 店铺: 'A', 金额: 100 },
          { 店铺: '=cmd|/c calc', 金额: -5 },
        ],
      });
      expect(output.relativePath).toBe('summary.csv');
      const raw = await readFile(join(root, 'outputs', 'summary.csv'), 'utf-8');
      expect(raw).toContain('统计口径：按订单日期');
      expect(raw).toContain("'=cmd|/c calc");
      expect(raw).toContain('-5');
      expect(raw).not.toContain("'-5");
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('exports rows to xlsx with summary and data sheets', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-export-xlsx-'));
    try {
      await mkdir(join(root, 'outputs'));
      const output = await exportRowsToXlsx({
        workDir: root,
        filename: 'summary.xlsx',
        description: '统计口径：按订单日期',
        rows: [{ 店铺: 'A', 金额: 100 }],
      });
      const workbook = new ExcelJS.Workbook();
      await workbook.xlsx.readFile(join(root, 'outputs', output.relativePath));
      expect(workbook.getWorksheet('摘要')?.getCell('A1').value).toBe('说明');
      expect(workbook.getWorksheet('明细')?.getCell('A1').value).toBe('店铺');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('fills an uploaded xlsx template by placeholder values', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-fill-xlsx-'));
    try {
      await mkdir(join(root, 'inputs'), { recursive: true });
      await mkdir(join(root, 'outputs'), { recursive: true });
      const template = join(root, 'inputs', 'template.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单');
      sheet.getCell('A1').value = '{{month}}';
      await workbook.xlsx.writeFile(template);

      const output = await fillXlsxTemplateBasic({
        workDir: root,
        templateRelativePath: 'inputs/template.xlsx',
        filename: 'filled.xlsx',
        placeholders: { month: '2026-06' },
        description: '基础填充',
      });

      const filled = new ExcelJS.Workbook();
      await filled.xlsx.readFile(join(root, 'outputs', output.relativePath));
      expect(filled.getWorksheet('账单')?.getCell('A1').value).toBe('2026-06');
      expect(filled.getWorksheet('摘要')?.getCell('A1').value).toBe('说明');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('rejects template paths outside inputs', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-fill-escape-'));
    try {
      await expect(
        fillXlsxTemplateBasic({
          workDir: root,
          templateRelativePath: '../outside.xlsx',
          filename: 'filled.xlsx',
          placeholders: {},
          description: '',
        }),
      ).rejects.toThrow('invalid template path');
      await expect(
        fillXlsxTemplateBasic({
          workDir: root,
          templateRelativePath: '/etc/passwd',
          filename: 'filled.xlsx',
          placeholders: {},
          description: '',
        }),
      ).rejects.toThrow('invalid template path');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
