import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import ExcelJS from 'exceljs';
import JSZip from 'jszip';
import { describe, expect, it } from 'vitest';

import {
  exportRowsToCsv,
  exportRowsToXlsx,
  fillXlsxTemplateBasic,
  fillXlsxTemplatePlan,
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

  it('fills an xlsx template even when optional comments parts are missing', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-fill-xlsx-comments-'));
    try {
      await mkdir(join(root, 'inputs'), { recursive: true });
      await mkdir(join(root, 'outputs'), { recursive: true });
      const template = join(root, 'inputs', 'template.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单');
      sheet.getCell('A1').value = '{{shop}}';
      await workbook.xlsx.writeFile(template);

      const zip = await JSZip.loadAsync(await readFile(template));
      zip.file(
        'xl/worksheets/_rels/sheet1.xml.rels',
        [
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
          '<Relationship Id="rIdBrokenComment" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="../comments1.xml"/>',
          '</Relationships>',
        ].join(''),
      );
      await writeFile(template, await zip.generateAsync({ type: 'nodebuffer' }));

      const output = await fillXlsxTemplateBasic({
        workDir: root,
        templateRelativePath: 'inputs/template.xlsx',
        filename: 'filled.xlsx',
        placeholders: { shop: '万游' },
        description: '基础填充',
      });

      const filled = new ExcelJS.Workbook();
      await filled.xlsx.readFile(join(root, 'outputs', output.relativePath));
      expect(filled.getWorksheet('账单')?.getCell('A1').value).toBe('万游');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('fills a structured xlsx template by appending rows under matched headers', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-fill-plan-'));
    try {
      await mkdir(join(root, 'inputs'), { recursive: true });
      await mkdir(join(root, 'outputs'), { recursive: true });
      const template = join(root, 'inputs', 'template.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单');
      sheet.mergeCells('A1:D1');
      sheet.getCell('A1').value = '店铺经营账单';
      sheet.getRow(3).values = ['店铺', '账单日期', '订单数', '金额'];
      sheet.getRow(4).height = 22;
      sheet.getRow(5).height = 22;
      sheet.getCell('D7').value = { formula: 'SUM(D4:D6)' };
      await workbook.xlsx.writeFile(template);

      const output = await fillXlsxTemplatePlan({
        workDir: root,
        plan: {
          plan_version: 1,
          risk_level: 'low',
          requires_confirmation: false,
          target: {
            template_relative_path: 'inputs/template.xlsx',
            output_filename: 'filled.xlsx',
          },
          operations: [{
            type: 'append_rows',
            sheet_name: '账单',
            start_row: 4,
            style_source_row: 4,
            mappings: [
              { target_header: '店铺', source_key: 'shop_name' },
              { target_header: '账单日期', source_key: 'biz_date' },
              { target_header: '订单数', source_key: 'order_count' },
              { target_header: '金额', source_key: 'amount' },
            ],
            rows: [
              { shop_name: '万游', biz_date: '2026-07-01', order_count: 3, amount: 100 },
              { shop_name: '万游', biz_date: '2026-07-02', order_count: 2, amount: 80 },
            ],
          }],
          audit: {
            source_summary: '万游店铺经营数据',
            date_range: '2026-07-01 至 2026-07-02',
            shop_scope: '万游',
            basis: '按模板字段整理',
            missing_inputs: [],
          },
        },
      });

      expect(output).toMatchObject({ relativePath: 'filled.xlsx', rowCount: 2, warnings: [] });
      const filled = new ExcelJS.Workbook();
      await filled.xlsx.readFile(join(root, 'outputs', 'filled.xlsx'));
      expect(filled.getWorksheet('账单')?.getCell('A4').value).toBe('万游');
      expect(filled.getWorksheet('账单')?.getCell('D5').value).toBe(80);
      expect(filled.getWorksheet('账单')?.getCell('D7').value).toMatchObject({
        formula: 'SUM(D4:D6)',
      });
      expect(filled.getWorksheet('AI填充说明')?.getCell('B2').value).toBe('万游店铺经营数据');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('rejects template fill plans that would overwrite footer rows', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-fill-plan-footer-'));
    try {
      await mkdir(join(root, 'inputs'), { recursive: true });
      await mkdir(join(root, 'outputs'), { recursive: true });
      const template = join(root, 'inputs', 'template.xlsx');
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单');
      sheet.getRow(1).values = ['店铺', '金额'];
      sheet.getCell('A3').value = '合计';
      await workbook.xlsx.writeFile(template);

      await expect(
        fillXlsxTemplatePlan({
          workDir: root,
          plan: {
            plan_version: 1,
            risk_level: 'low',
            requires_confirmation: false,
            target: {
              template_relative_path: 'inputs/template.xlsx',
              output_filename: 'filled.xlsx',
            },
            operations: [{
              type: 'append_rows',
              sheet_name: '账单',
              start_row: 2,
              mappings: [
                { target_header: '店铺', source_key: 'shop_name' },
                { target_header: '金额', source_key: 'amount' },
              ],
              rows: [
                { shop_name: 'A', amount: 1 },
                { shop_name: 'B', amount: 2 },
              ],
            }],
            audit: {
              source_summary: 'source',
              date_range: 'unknown',
              shop_scope: 'unknown',
              basis: 'test',
              missing_inputs: [],
            },
          },
        }),
      ).rejects.toThrow('模板可写区域不足');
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
