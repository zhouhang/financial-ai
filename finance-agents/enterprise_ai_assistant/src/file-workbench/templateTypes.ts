import { z } from 'zod';

export type TemplateClassifiedRole = 'template' | 'source' | 'unknown';
export type TemplateRegionKind = 'title' | 'filter' | 'summary' | 'detail_table' | 'notes';
export type TemplateFillRiskLevel = 'low' | 'medium' | 'high';

export interface TemplateHeaderCell {
  label: string;
  row: number;
  column: number;
  address: string;
}

export interface TemplateRegion {
  id: string;
  kind: TemplateRegionKind;
  sheetName: string;
  headerRange?: string;
  bodyRange?: string;
  headers: TemplateHeaderCell[];
  writable: boolean;
  confidence: number;
}

export interface TemplateFormulaCell {
  address: string;
  formula: string;
}

export interface TemplateWritableArea {
  range: string;
  reason: string;
}

export interface TemplateSheetProfile {
  name: string;
  rowCount: number;
  columnCount: number;
  mergedCells: string[];
  formulas: TemplateFormulaCell[];
  regions: TemplateRegion[];
  writableAreas: TemplateWritableArea[];
  previewRows: string[][];
}

export interface TemplateProfile {
  profileVersion: 1;
  workbookFingerprint: string;
  classifiedRole: TemplateClassifiedRole;
  confidence: number;
  reasons: string[];
  sheets: TemplateSheetProfile[];
}

export const fillPlanMappingSchema = z.object({
  target_header: z.string().min(1),
  source_key: z.string().min(1).optional(),
  value: z.union([z.string(), z.number(), z.boolean(), z.null()]).optional(),
  expression: z.string().min(1).optional(),
});

export const appendRowsOperationSchema = z.object({
  type: z.literal('append_rows'),
  sheet_name: z.string().min(1),
  region_id: z.string().min(1).optional(),
  start_row: z.number().int().positive(),
  style_source_row: z.number().int().positive().optional(),
  mappings: z.array(fillPlanMappingSchema).min(1),
  rows: z.array(z.record(z.string(), z.unknown())).max(100_000),
});

export const fillCellsOperationSchema = z.object({
  type: z.literal('fill_cells'),
  sheet_name: z.string().min(1),
  cells: z.array(z.object({
    address: z.string().min(1),
    value: z.union([z.string(), z.number(), z.boolean(), z.null()]),
  })).min(1),
});

export const templateFillPlanSchema = z.object({
  plan_version: z.literal(1),
  risk_level: z.enum(['low', 'medium', 'high']),
  requires_confirmation: z.boolean(),
  target: z.object({
    template_relative_path: z.string().min(1),
    output_filename: z.string().min(1),
  }),
  operations: z.array(z.discriminatedUnion('type', [
    appendRowsOperationSchema,
    fillCellsOperationSchema,
  ])).min(1),
  audit: z.object({
    source_summary: z.string().min(1),
    date_range: z.string().min(1),
    shop_scope: z.string().min(1),
    basis: z.string().min(1),
    missing_inputs: z.array(z.string()),
  }),
});

export type TemplateFillPlan = z.infer<typeof templateFillPlanSchema>;
export type TemplateFillOperation = TemplateFillPlan['operations'][number];

export function isTemplateProfile(value: unknown): value is TemplateProfile {
  const candidate = value as TemplateProfile;
  return Boolean(
    candidate &&
    candidate.profileVersion === 1 &&
    typeof candidate.workbookFingerprint === 'string' &&
    ['template', 'source', 'unknown'].includes(candidate.classifiedRole) &&
    Array.isArray(candidate.sheets),
  );
}
