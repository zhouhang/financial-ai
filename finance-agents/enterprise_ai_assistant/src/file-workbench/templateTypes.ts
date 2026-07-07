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

export const templateHeaderCellSchema = z.object({
  label: z.string(),
  row: z.number(),
  column: z.number(),
  address: z.string(),
});

export const templateRegionSchema = z.object({
  id: z.string(),
  kind: z.enum(['title', 'filter', 'summary', 'detail_table', 'notes']),
  sheetName: z.string(),
  headerRange: z.string().optional(),
  bodyRange: z.string().optional(),
  headers: z.array(templateHeaderCellSchema),
  writable: z.boolean(),
  confidence: z.number(),
});

export const templateFormulaCellSchema = z.object({
  address: z.string(),
  formula: z.string(),
});

export const templateWritableAreaSchema = z.object({
  range: z.string(),
  reason: z.string(),
});

export const templateSheetProfileSchema = z.object({
  name: z.string(),
  rowCount: z.number(),
  columnCount: z.number(),
  mergedCells: z.array(z.string()),
  formulas: z.array(templateFormulaCellSchema),
  regions: z.array(templateRegionSchema),
  writableAreas: z.array(templateWritableAreaSchema),
  previewRows: z.array(z.array(z.string())),
});

export const templateProfileSchema = z.object({
  profileVersion: z.literal(1),
  workbookFingerprint: z.string(),
  classifiedRole: z.enum(['template', 'source', 'unknown']),
  confidence: z.number(),
  reasons: z.array(z.string()),
  sheets: z.array(templateSheetProfileSchema),
});

export const fillPlanMappingSchema = z.object({
  target_header: z.string().min(1),
  source_key: z.string().min(1).optional(),
  value: z.union([z.string(), z.number(), z.boolean(), z.null()]).optional(),
  expression: z.string().min(1).optional(),
}).refine(
  (mapping) => (
    mapping.source_key !== undefined ||
    mapping.value !== undefined ||
    mapping.expression !== undefined
  ),
  {
    message: 'mapping must include source_key, value, or expression',
    path: ['source_key'],
  },
);

export const appendRowsOperationRowsSchema = z.array(
  z.record(z.string(), z.unknown()),
).min(1).max(100_000);

export const appendRowsOperationSchema = z.object({
  type: z.literal('append_rows'),
  sheet_name: z.string().min(1),
  region_id: z.string().min(1).optional(),
  start_row: z.number().int().positive(),
  style_source_row: z.number().int().positive().optional(),
  mappings: z.array(fillPlanMappingSchema).min(1),
  rows: appendRowsOperationRowsSchema,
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
  return templateProfileSchema.safeParse(value).success;
}
