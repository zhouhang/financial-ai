import { describe, expect, it } from 'vitest';

import {
  isTemplateProfile,
  templateFillPlanSchema,
  type TemplateProfile,
} from '../src/file-workbench/templateTypes.js';

describe('template fill workflow types', () => {
  const baseAppendRowsPlan = {
    plan_version: 1,
    risk_level: 'low',
    requires_confirmation: false,
    target: {
      template_relative_path: 'inputs/template.xlsx',
      output_filename: '万游店铺经营账单.xlsx',
    },
    operations: [{
      type: 'append_rows',
      sheet_name: '账单',
      region_id: '账单:detail:3',
      start_row: 4,
      style_source_row: 4,
      mappings: [
        { target_header: '店铺', source_key: 'shop_name' },
        { target_header: '金额', source_key: 'amount' },
      ],
      rows: [{ shop_name: '万游', amount: 100 }],
    }],
    audit: {
      source_summary: '万游店铺经营账单',
      date_range: '2026-07-01 至 2026-07-31',
      shop_scope: '万游',
      basis: '按账单模板字段整理',
      missing_inputs: [],
    },
  };

  it('accepts a serializable template profile', () => {
    const profile: TemplateProfile = {
      profileVersion: 1,
      workbookFingerprint: 'sha256:abc',
      classifiedRole: 'template',
      confidence: 0.87,
      reasons: ['filename includes 模板', 'sheet has blank writable detail rows'],
      sheets: [{
        name: '账单',
        rowCount: 8,
        columnCount: 4,
        mergedCells: ['A1:D1'],
        formulas: [{ address: 'D8', formula: 'SUM(D4:D7)' }],
        regions: [{
          id: '账单:detail:3',
          kind: 'detail_table',
          sheetName: '账单',
          headerRange: 'A3:D3',
          bodyRange: 'A4:D7',
          headers: [
            { label: '店铺', row: 3, column: 1, address: 'A3' },
            { label: '金额', row: 3, column: 4, address: 'D3' },
          ],
          writable: true,
          confidence: 0.8,
        }],
        writableAreas: [{ range: 'A4:D7', reason: 'blank rows below header' }],
        previewRows: [['店铺', '日期', '订单数', '金额']],
      }],
    };

    expect(isTemplateProfile(profile)).toBe(true);
  });

  it('rejects malformed template profiles', () => {
    const malformedProfile = {
      profileVersion: 1,
      workbookFingerprint: 'sha256:abc',
      classifiedRole: 'template',
      sheets: [{
        name: '账单',
        rowCount: 8,
        columnCount: 4,
        mergedCells: ['A1:D1'],
        formulas: [{ address: 'D8' }],
        regions: [],
        writableAreas: [{ range: 'A4:D7' }],
        previewRows: [['店铺', '日期', '订单数', '金额']],
      }],
    };

    expect(isTemplateProfile(malformedProfile)).toBe(false);
  });

  it('validates fill plans before execution', () => {
    const parsed = templateFillPlanSchema.safeParse(baseAppendRowsPlan);

    expect(parsed.success).toBe(true);
  });

  it('rejects fill plan mappings without a value source', () => {
    const parsed = templateFillPlanSchema.safeParse({
      ...baseAppendRowsPlan,
      operations: [{
        ...baseAppendRowsPlan.operations[0],
        mappings: [{ target_header: '店铺' }],
      }],
    });

    expect(parsed.success).toBe(false);
  });

  it('rejects append row operations without rows', () => {
    const parsed = templateFillPlanSchema.safeParse({
      ...baseAppendRowsPlan,
      operations: [{
        ...baseAppendRowsPlan.operations[0],
        rows: [],
      }],
    });

    expect(parsed.success).toBe(false);
  });

  it('accepts fill cells plans', () => {
    const parsed = templateFillPlanSchema.safeParse({
      ...baseAppendRowsPlan,
      operations: [{
        type: 'fill_cells',
        sheet_name: '账单',
        cells: [
          { address: 'B2', value: '万游' },
          { address: 'D8', value: 100 },
        ],
      }],
    });

    expect(parsed.success).toBe(true);
  });
});
