# Enterprise AI Template Fill Workflow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace placeholder-first Excel filling with a template understanding, fill-plan, confirmation, and deterministic workbook generation workflow.

**Architecture:** Add focused Enterprise AI file-workbench modules for template classification/profiling, fill plan validation, deterministic Excel mutation, pending confirmation, and reusable template profiles. Keep plain AI table export on the existing `exportRowsToXlsx` path. Keep `fillXlsxTemplateBasic` as a legacy helper but stop advertising it as the main template workflow.

**Tech Stack:** TypeScript, Node.js, Express, Zod, ExcelJS, JSZip, Vitest, Supertest, PostgreSQL migrations, React/TypeScript for Enterprise AI stream parsing and confirmation display.

---

## File Structure

- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/templateTypes.ts`
  - Owns serializable template profile, classifier, fill plan, confirmation, and fill result types.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/templateProfiler.ts`
  - Builds template/source classification and workbook profile from uploaded xlsx files.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/fillPlan.ts`
  - Zod schemas and validators for agent-produced fill plans.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/templateFillEngine.ts`
  - Executes validated fill plans against workbooks under `inputs/` and writes generated files under `outputs/`.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/pendingTemplateFill.ts`
  - Persists pending fill plans in the session workspace for confirmation-based execution.
- Create `finance-agents/enterprise_ai_assistant/src/file-workbench/templateProfileRepository.ts`
  - Saves and loads reusable company-level template profiles and confirmed mappings.
- Modify `finance-agents/enterprise_ai_assistant/src/file-workbench/types.ts`
  - Extend uploaded file manifest entries with optional template profiles and source data previews.
- Modify `finance-agents/enterprise_ai_assistant/src/file-workbench/fileInspector.ts`
  - Use the classifier/profiler during upload inspection.
- Modify `finance-agents/enterprise_ai_assistant/src/file-workbench/exportTools.ts`
  - Keep legacy placeholder helper but rename comments and add deterministic fill engine export.
- Modify `finance-agents/enterprise_ai_assistant/src/internalServer.ts`
  - Add internal endpoints for profiling, proposing pending plans, executing fill plans, and saving confirmed mappings.
- Modify `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`
  - Expose new file workbench helper functions to the agent and update instructions away from placeholder-first filling.
- Modify `finance-agents/enterprise_ai_assistant/src/types.ts`
  - Add stream event support for template fill confirmations.
- Modify `finance-agents/enterprise_ai_assistant/src/events/stream.ts`
  - Allow writing confirmation events without losing existing stage/artifact behavior.
- Modify `finance-web/src/enterprise-ai/types.ts`
  - Add frontend stream type for template fill confirmation payloads.
- Modify `finance-web/src/enterprise-ai/enterpriseAiApi.ts`
  - Parse the new stream event type.
- Modify `finance-web/src/App.tsx`
  - Turn confirmation events into transient assistant messages or cards.
- Modify `finance-web/src/components/MessageBubble.tsx`
  - Render a business-facing fill-plan confirmation block.
- Add migration `finance-mcp/auth/migrations/056_enterprise_ai_template_profiles.sql`
  - Store reusable company-level template profiles and mappings.

---

## Task 1: Template Types and Manifest Contract

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/templateTypes.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/file-workbench/types.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/templateTypes.test.ts`

- [ ] **Step 1: Write the failing type serialization tests**

Add `finance-agents/enterprise_ai_assistant/tests/templateTypes.test.ts`:

```ts
import { describe, expect, it } from 'vitest';

import {
  isTemplateProfile,
  templateFillPlanSchema,
  type TemplateProfile,
} from '../src/file-workbench/templateTypes.js';

describe('template fill workflow types', () => {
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

  it('validates fill plans before execution', () => {
    const parsed = templateFillPlanSchema.safeParse({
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
    });

    expect(parsed.success).toBe(true);
  });
});
```

- [ ] **Step 2: Run the test and verify it fails**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/templateTypes.test.ts
```

Expected: FAIL because `templateTypes.ts` does not exist.

- [ ] **Step 3: Create the shared type module**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/templateTypes.ts`:

```ts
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
```

- [ ] **Step 4: Extend uploaded file manifest types**

Modify `finance-agents/enterprise_ai_assistant/src/file-workbench/types.ts`:

```ts
import type { TemplateProfile } from './templateTypes.js';

export type UploadedFileRoleHint = 'source' | 'template' | 'unknown';
export type GeneratedOutputKind =
  | 'query_export'
  | 'file_transform'
  | 'template_fill'
  | 'diff_output'
  | 'summary_output';

export interface FileSheetPreview {
  name: string;
  rowCount: number;
  columnCount: number;
  headers: string[];
  sampleRows: Record<string, unknown>[];
  previewRows?: string[][];
}

export interface UploadedFileManifestEntry {
  fileId: string;
  originalFilename: string;
  safeFilename: string;
  relativePath: string;
  sourceLogicalPath?: string;
  contentType: string;
  sizeBytes: number;
  checksum: string;
  roleHint: UploadedFileRoleHint;
  sheets: FileSheetPreview[];
  templateProfile?: TemplateProfile;
}

export interface FileManifest {
  version: 1;
  files: UploadedFileManifestEntry[];
}
```

- [ ] **Step 5: Run the test and verify it passes**

Run:

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/templateTypes.test.ts
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/file-workbench/templateTypes.ts \
  finance-agents/enterprise_ai_assistant/src/file-workbench/types.ts \
  finance-agents/enterprise_ai_assistant/tests/templateTypes.test.ts
git commit -m "feat: add enterprise ai template fill types"
```

---

## Task 2: Template Classifier and Profiler

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/templateProfiler.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/file-workbench/fileInspector.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/templateProfiler.test.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/fileInspector.test.ts`

- [ ] **Step 1: Write failing profiler tests**

Add `finance-agents/enterprise_ai_assistant/tests/templateProfiler.test.ts`:

```ts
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
```

- [ ] **Step 2: Run profiler tests and verify they fail**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/templateProfiler.test.ts
```

Expected: FAIL because `templateProfiler.ts` does not exist.

- [ ] **Step 3: Implement profiler helpers**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/templateProfiler.ts`:

```ts
import ExcelJS from 'exceljs';

import {
  type TemplateClassifiedRole,
  type TemplateHeaderCell,
  type TemplateProfile,
  type TemplateRegion,
  type TemplateSheetProfile,
} from './templateTypes.js';
import { loadXlsxWorkbook } from './xlsxWorkbook.js';

export interface ProfileXlsxTemplateInput {
  filePath: string;
  originalFilename: string;
  checksum: string;
}

export async function profileXlsxTemplate(input: ProfileXlsxTemplateInput): Promise<TemplateProfile> {
  const workbook = await loadXlsxWorkbook(input.filePath);
  const sheets = workbook.worksheets.map(profileSheet);
  const classification = classifyWorkbook(input.originalFilename, sheets);
  return {
    profileVersion: 1,
    workbookFingerprint: input.checksum,
    classifiedRole: classification.role,
    confidence: classification.confidence,
    reasons: classification.reasons,
    sheets,
  };
}

function profileSheet(sheet: ExcelJS.Worksheet): TemplateSheetProfile {
  const previewRows = previewSheetRows(sheet);
  const headerRowIndex = findHeaderRow(sheet);
  const headers = headerRowIndex ? extractHeaders(sheet, headerRowIndex) : [];
  const mergedCells = extractMergedCells(sheet);
  const formulas = extractFormulas(sheet);
  const regions = headerRowIndex && headers.length
    ? [detailRegion(sheet, headerRowIndex, headers)]
    : [];
  return {
    name: sheet.name,
    rowCount: sheet.rowCount,
    columnCount: sheet.columnCount,
    mergedCells,
    formulas,
    regions,
    writableAreas: regions
      .filter((region) => region.bodyRange)
      .map((region) => ({ range: region.bodyRange as string, reason: 'blank rows below header' })),
    previewRows,
  };
}

function classifyWorkbook(
  filename: string,
  sheets: TemplateSheetProfile[],
): { role: TemplateClassifiedRole; confidence: number; reasons: string[] } {
  let score = 0;
  const reasons: string[] = [];
  if (filename.toLowerCase().includes('template') || filename.includes('模板')) {
    score += 0.35;
    reasons.push('filename indicates template');
  }
  if (sheets.some((sheet) => sheet.mergedCells.length > 0 || sheet.formulas.length > 0)) {
    score += 0.25;
    reasons.push('workbook has formatting, merges, or formulas');
  }
  if (sheets.some((sheet) => sheet.regions.some((region) => region.writable))) {
    score += 0.3;
    reasons.push('sheet has writable detail region');
  }
  const denseData = sheets.some((sheet) => sheet.rowCount >= 15 && sheet.formulas.length === 0);
  if (denseData && score < 0.5) {
    return { role: 'source', confidence: 0.75, reasons: ['dense worksheet rows look like source data'] };
  }
  if (score >= 0.65) return { role: 'template', confidence: Math.min(score, 0.95), reasons };
  return { role: 'unknown', confidence: 0.45, reasons: reasons.length ? reasons : ['insufficient template signals'] };
}

function findHeaderRow(sheet: ExcelJS.Worksheet): number | null {
  let best: { row: number; count: number } | null = null;
  const limit = Math.min(sheet.rowCount, 12);
  for (let rowIndex = 1; rowIndex <= limit; rowIndex += 1) {
    const count = nonBlankValues(sheet.getRow(rowIndex)).length;
    if (count >= 2 && (!best || count > best.count)) {
      best = { row: rowIndex, count };
    }
  }
  return best?.row ?? null;
}

function extractHeaders(sheet: ExcelJS.Worksheet, rowIndex: number): TemplateHeaderCell[] {
  const row = sheet.getRow(rowIndex);
  const headers: TemplateHeaderCell[] = [];
  for (let column = 1; column <= sheet.columnCount; column += 1) {
    const label = cellText(row.getCell(column).value).trim();
    if (label) {
      headers.push({ label, row: rowIndex, column, address: row.getCell(column).address });
    }
  }
  return headers;
}

function detailRegion(
  sheet: ExcelJS.Worksheet,
  headerRow: number,
  headers: TemplateHeaderCell[],
): TemplateRegion {
  const firstColumn = Math.min(...headers.map((header) => header.column));
  const lastColumn = Math.max(...headers.map((header) => header.column));
  const bodyStart = headerRow + 1;
  const bodyEnd = Math.max(bodyStart, Math.min(sheet.rowCount || bodyStart, bodyStart + 20));
  return {
    id: `${sheet.name}:detail:${headerRow}`,
    kind: 'detail_table',
    sheetName: sheet.name,
    headerRange: `${sheet.getRow(headerRow).getCell(firstColumn).address}:${sheet.getRow(headerRow).getCell(lastColumn).address}`,
    bodyRange: `${sheet.getRow(bodyStart).getCell(firstColumn).address}:${sheet.getRow(bodyEnd).getCell(lastColumn).address}`,
    headers,
    writable: true,
    confidence: headers.length >= 2 ? 0.8 : 0.5,
  };
}

function extractMergedCells(sheet: ExcelJS.Worksheet): string[] {
  const model = sheet.model as unknown as { merges?: string[] };
  return Array.isArray(model.merges) ? [...model.merges] : [];
}

function extractFormulas(sheet: ExcelJS.Worksheet): Array<{ address: string; formula: string }> {
  const formulas: Array<{ address: string; formula: string }> = [];
  sheet.eachRow((row) => {
    row.eachCell((cell) => {
      const value = cell.value;
      if (value && typeof value === 'object' && 'formula' in value && value.formula) {
        formulas.push({ address: cell.address, formula: String(value.formula) });
      }
    });
  });
  return formulas;
}

function previewSheetRows(sheet: ExcelJS.Worksheet): string[][] {
  const rows: string[][] = [];
  const rowLimit = Math.min(sheet.rowCount, 8);
  const columnLimit = Math.min(sheet.columnCount, 20);
  for (let rowIndex = 1; rowIndex <= rowLimit; rowIndex += 1) {
    const row = sheet.getRow(rowIndex);
    const values = Array.from({ length: columnLimit }, (_, index) =>
      cellText(row.getCell(index + 1).value),
    );
    if (values.some((value) => value.trim())) rows.push(values);
  }
  return rows;
}

function nonBlankValues(row: ExcelJS.Row): string[] {
  const values: string[] = [];
  row.eachCell((cell) => {
    const text = cellText(cell.value).trim();
    if (text) values.push(text);
  });
  return values;
}

function cellText(value: ExcelJS.CellValue): string {
  if (value === null || value === undefined) return '';
  if (value instanceof Date) return value.toISOString();
  if (typeof value !== 'object') return String(value);
  if ('richText' in value && Array.isArray(value.richText)) {
    return value.richText.map((part) => part.text).join('');
  }
  if ('text' in value && value.text !== undefined) return String(value.text);
  if ('result' in value) return cellText(value.result as ExcelJS.CellValue);
  if ('formula' in value && value.formula !== undefined) return String(value.formula);
  return '';
}
```

- [ ] **Step 4: Attach profile to xlsx manifest entries**

Modify `finance-agents/enterprise_ai_assistant/src/file-workbench/fileInspector.ts` so `inspectUploadedFile` returns `templateProfile` for xlsx:

```ts
import { profileXlsxTemplate } from './templateProfiler.js';
```

Update `InspectUploadedFileInput`:

```ts
export interface InspectUploadedFileInput {
  path: string;
  originalFilename: string;
  contentType: string;
  checksum?: string;
}
```

Update the xlsx branch:

```ts
  if (input.originalFilename.toLowerCase().endsWith('.xlsx')) {
    const profile = await profileXlsxTemplate({
      filePath: input.path,
      originalFilename: input.originalFilename,
      checksum: input.checksum || '',
    });
    return {
      roleHint: profile.classifiedRole,
      sheets: await inspectXlsx(input.path),
      templateProfile: profile,
    };
  }
```

Update the function return type:

```ts
): Promise<{
  sheets: FileSheetPreview[];
  roleHint: UploadedFileRoleHint;
  templateProfile?: TemplateProfile;
}> {
```

- [ ] **Step 5: Persist profile in upload service**

Modify `finance-agents/enterprise_ai_assistant/src/file-workbench/uploadService.ts` to pass the checksum into inspection and store the returned profile:

```ts
    inspected = await inspectUploadedFile({
      path: target,
      originalFilename: input.originalFilename,
      contentType: input.contentType,
      checksum,
    });
```

Add this field to the `entry` object:

```ts
    templateProfile: inspected.templateProfile,
```

- [ ] **Step 6: Add file inspector regression assertions**

Modify `finance-agents/enterprise_ai_assistant/tests/fileInspector.test.ts` in the existing xlsx test:

```ts
      expect(result.templateProfile).toMatchObject({
        profileVersion: 1,
        classifiedRole: 'template',
      });
```

- [ ] **Step 7: Run profiler and inspector tests**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/templateProfiler.test.ts tests/fileInspector.test.ts
```

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/file-workbench/templateProfiler.ts \
  finance-agents/enterprise_ai_assistant/src/file-workbench/fileInspector.ts \
  finance-agents/enterprise_ai_assistant/src/file-workbench/uploadService.ts \
  finance-agents/enterprise_ai_assistant/tests/templateProfiler.test.ts \
  finance-agents/enterprise_ai_assistant/tests/fileInspector.test.ts
git commit -m "feat: profile enterprise ai excel templates"
```

---

## Task 3: Fill Plan Validation and Deterministic Fill Engine

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/fillPlan.ts`
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/templateFillEngine.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/templateFillEngine.test.ts`

- [ ] **Step 1: Write failing fill engine tests**

Add `finance-agents/enterprise_ai_assistant/tests/templateFillEngine.test.ts`:

```ts
import { mkdir, mkdtemp, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import ExcelJS from 'exceljs';
import { describe, expect, it } from 'vitest';

import { executeTemplateFillPlan } from '../src/file-workbench/templateFillEngine.js';

describe('template fill engine', () => {
  it('fills detail rows while preserving styles and formulas', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-template-fill-'));
    try {
      await mkdir(join(root, 'inputs'), { recursive: true });
      await mkdir(join(root, 'outputs'), { recursive: true });
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单');
      sheet.mergeCells('A1:D1');
      sheet.getCell('A1').value = '店铺经营账单';
      sheet.getRow(3).values = ['店铺', '账单日期', '订单数', '金额'];
      sheet.getRow(4).values = ['', '', '', ''];
      sheet.getRow(4).height = 28;
      sheet.getCell('A4').font = { bold: true };
      sheet.getCell('D8').value = { formula: 'SUM(D4:D7)' };
      await workbook.xlsx.writeFile(join(root, 'inputs', 'template.xlsx'));

      const output = await executeTemplateFillPlan({
        workDir: root,
        plan: {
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
              { target_header: '账单日期', source_key: 'biz_date' },
              { target_header: '订单数', source_key: 'order_count' },
              { target_header: '金额', source_key: 'amount' },
            ],
            rows: [
              { shop_name: '万游', biz_date: '2026-07-01', order_count: 2, amount: 100 },
              { shop_name: '万游', biz_date: '2026-07-02', order_count: 1, amount: 50 },
            ],
          }],
          audit: {
            source_summary: '万游店铺经营账单',
            date_range: '2026-07-01 至 2026-07-02',
            shop_scope: '万游',
            basis: '按上传模板字段整理',
            missing_inputs: [],
          },
        },
      });

      expect(output.relativePath).toBe('万游店铺经营账单.xlsx');
      const filled = new ExcelJS.Workbook();
      await filled.xlsx.readFile(join(root, 'outputs', output.relativePath));
      const filledSheet = filled.getWorksheet('账单');
      expect(filledSheet?.getCell('A4').value).toBe('万游');
      expect(filledSheet?.getCell('D5').value).toBe(50);
      expect(filledSheet?.getCell('A4').font?.bold).toBe(true);
      expect(filledSheet?.getCell('A1').value).toBe('店铺经营账单');
      expect(filled.getWorksheet('生成说明')?.getCell('A1').value).toBe('生成说明');
      expect(await readFile(join(root, 'inputs', 'template.xlsx'))).toBeTruthy();
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('rejects unsafe template paths before reading files', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-template-fill-escape-'));
    try {
      await expect(
        executeTemplateFillPlan({
          workDir: root,
          plan: {
            plan_version: 1,
            risk_level: 'low',
            requires_confirmation: false,
            target: {
              template_relative_path: '../outside.xlsx',
              output_filename: 'filled.xlsx',
            },
            operations: [{
              type: 'fill_cells',
              sheet_name: '账单',
              cells: [{ address: 'A1', value: 'x' }],
            }],
            audit: {
              source_summary: 'x',
              date_range: 'x',
              shop_scope: 'x',
              basis: 'x',
              missing_inputs: [],
            },
          },
        }),
      ).rejects.toThrow('invalid template path');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
```

- [ ] **Step 2: Run fill engine tests and verify they fail**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/templateFillEngine.test.ts
```

Expected: FAIL because the engine module does not exist.

- [ ] **Step 3: Implement fill plan validation helper**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/fillPlan.ts`:

```ts
import { templateFillPlanSchema, type TemplateFillPlan } from './templateTypes.js';

export function parseTemplateFillPlan(value: unknown): TemplateFillPlan {
  const parsed = templateFillPlanSchema.safeParse(value);
  if (!parsed.success) {
    throw new Error(`invalid template fill plan: ${parsed.error.issues[0]?.message || 'unknown error'}`);
  }
  return parsed.data;
}
```

- [ ] **Step 4: Implement deterministic fill engine**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/templateFillEngine.ts`:

```ts
import { mkdir } from 'node:fs/promises';
import path from 'node:path';

import ExcelJS from 'exceljs';

import { resolveInputPath, resolveOutputPath } from './pathPolicy.js';
import { parseTemplateFillPlan } from './fillPlan.js';
import { type TemplateFillPlan } from './templateTypes.js';
import { loadXlsxWorkbook } from './xlsxWorkbook.js';

export interface ExecuteTemplateFillPlanInput {
  workDir: string;
  plan: TemplateFillPlan | unknown;
}

export async function executeTemplateFillPlan(
  input: ExecuteTemplateFillPlanInput,
): Promise<{ relativePath: string }> {
  const plan = parseTemplateFillPlan(input.plan);
  const templatePath = resolveInputPath(input.workDir, plan.target.template_relative_path);
  const outputPath = resolveOutputPath(input.workDir, plan.target.output_filename);
  await mkdir(path.dirname(outputPath), { recursive: true });
  const workbook = await loadXlsxWorkbook(templatePath);

  for (const operation of plan.operations) {
    if (operation.type === 'append_rows') {
      appendRows(workbook, operation);
    } else {
      fillCells(workbook, operation);
    }
  }

  writeAuditSheet(workbook, plan);
  await workbook.xlsx.writeFile(outputPath);
  return { relativePath: path.basename(outputPath) };
}

function appendRows(
  workbook: ExcelJS.Workbook,
  operation: Extract<TemplateFillPlan['operations'][number], { type: 'append_rows' }>,
): void {
  const sheet = workbook.getWorksheet(operation.sheet_name);
  if (!sheet) throw new Error(`sheet not found: ${operation.sheet_name}`);

  const headerRowIndex = Math.max(1, operation.start_row - 1);
  const headerIndex = buildHeaderIndex(sheet.getRow(headerRowIndex));
  const styleSourceRow = operation.style_source_row
    ? sheet.getRow(operation.style_source_row)
    : sheet.getRow(operation.start_row);

  if (operation.rows.length > 1) {
    sheet.spliceRows(operation.start_row + 1, 0, ...operation.rows.slice(1).map(() => []));
  }

  operation.rows.forEach((sourceRow, offset) => {
    const targetRow = sheet.getRow(operation.start_row + offset);
    copyRowStyle(styleSourceRow, targetRow, sheet.columnCount);
    operation.mappings.forEach((mapping) => {
      const column = headerIndex.get(mapping.target_header);
      if (!column) return;
      const value = 'value' in mapping
        ? mapping.value
        : mapping.source_key
          ? sourceRow[mapping.source_key]
          : '';
      targetRow.getCell(column).value = normalizeCellValue(value);
    });
    targetRow.commit();
  });
}

function fillCells(
  workbook: ExcelJS.Workbook,
  operation: Extract<TemplateFillPlan['operations'][number], { type: 'fill_cells' }>,
): void {
  const sheet = workbook.getWorksheet(operation.sheet_name);
  if (!sheet) throw new Error(`sheet not found: ${operation.sheet_name}`);
  operation.cells.forEach((cell) => {
    sheet.getCell(cell.address).value = normalizeCellValue(cell.value);
  });
}

function buildHeaderIndex(row: ExcelJS.Row): Map<string, number> {
  const index = new Map<string, number>();
  row.eachCell((cell, column) => {
    const label = String(cell.value ?? '').trim();
    if (label) index.set(label, column);
  });
  return index;
}

function copyRowStyle(source: ExcelJS.Row, target: ExcelJS.Row, columnCount: number): void {
  target.height = source.height;
  for (let column = 1; column <= columnCount; column += 1) {
    const sourceCell = source.getCell(column);
    const targetCell = target.getCell(column);
    targetCell.style = { ...sourceCell.style };
    targetCell.numFmt = sourceCell.numFmt;
    targetCell.alignment = sourceCell.alignment ? { ...sourceCell.alignment } : undefined;
    targetCell.border = sourceCell.border ? { ...sourceCell.border } : undefined;
    targetCell.fill = sourceCell.fill ? { ...sourceCell.fill } : undefined;
    targetCell.font = sourceCell.font ? { ...sourceCell.font } : undefined;
  }
}

function writeAuditSheet(workbook: ExcelJS.Workbook, plan: TemplateFillPlan): void {
  const sheet = workbook.getWorksheet('生成说明') || workbook.addWorksheet('生成说明');
  sheet.getCell('A1').value = '生成说明';
  sheet.getCell('A2').value = '数据来源';
  sheet.getCell('B2').value = plan.audit.source_summary;
  sheet.getCell('A3').value = '时间范围';
  sheet.getCell('B3').value = plan.audit.date_range;
  sheet.getCell('A4').value = '店铺范围';
  sheet.getCell('B4').value = plan.audit.shop_scope;
  sheet.getCell('A5').value = '计算口径';
  sheet.getCell('B5').value = plan.audit.basis;
  sheet.getCell('A6').value = '缺失输入';
  sheet.getCell('B6').value = plan.audit.missing_inputs.length
    ? plan.audit.missing_inputs.join('；')
    : '无';
  sheet.getCell('A7').value = '生成时间';
  sheet.getCell('B7').value = new Date().toISOString();
}

function normalizeCellValue(value: unknown): ExcelJS.CellValue {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return value;
  }
  return String(value);
}
```

- [ ] **Step 5: Run fill engine tests**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/templateFillEngine.test.ts
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/file-workbench/fillPlan.ts \
  finance-agents/enterprise_ai_assistant/src/file-workbench/templateFillEngine.ts \
  finance-agents/enterprise_ai_assistant/tests/templateFillEngine.test.ts
git commit -m "feat: execute enterprise ai template fill plans"
```

---

## Task 4: Pending Confirmation and Internal File Workbench Endpoints

**Files:**
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/pendingTemplateFill.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/internalServer.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/internalFileWorkbench.test.ts`

- [ ] **Step 1: Write failing internal endpoint tests**

Append to `finance-agents/enterprise_ai_assistant/tests/internalFileWorkbench.test.ts`:

```ts
  it('stores pending template fill plans and executes them after confirmation', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-internal-template-fill-'));
    try {
      await mkdir(join(workDir, 'inputs'), { recursive: true });
      await mkdir(join(workDir, 'outputs'), { recursive: true });
      const workbook = new ExcelJS.Workbook();
      const sheet = workbook.addWorksheet('账单');
      sheet.getRow(1).values = ['店铺', '金额'];
      sheet.getRow(2).values = ['', ''];
      await workbook.xlsx.writeFile(join(workDir, 'inputs', 'template.xlsx'));
      const app = createInternalServer(makeDeps(workDir));

      const plan = {
        plan_version: 1,
        risk_level: 'medium',
        requires_confirmation: true,
        target: {
          template_relative_path: 'inputs/template.xlsx',
          output_filename: 'filled.xlsx',
        },
        operations: [{
          type: 'append_rows',
          sheet_name: '账单',
          start_row: 2,
          style_source_row: 2,
          mappings: [
            { target_header: '店铺', source_key: 'shop' },
            { target_header: '金额', source_key: 'amount' },
          ],
          rows: [{ shop: '万游', amount: 100 }],
        }],
        audit: {
          source_summary: '上传源文件',
          date_range: '2026-07',
          shop_scope: '万游',
          basis: '按模板字段整理',
          missing_inputs: [],
        },
      };

      const proposed = await request(app)
        .post('/internal/files/template-fill/propose')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          run_id: 'run-1',
          plan,
          confirmation_text: '将万游数据填入账单模板。',
        });

      expect(proposed.status).toBe(200);
      expect(proposed.body.pending_plan.confirmation_required).toBe(true);

      const executed = await request(app)
        .post('/internal/files/template-fill/execute')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          pending_plan_id: proposed.body.pending_plan.pending_plan_id,
        });

      expect(executed.status).toBe(200);
      expect(executed.body.output.relativePath).toBe('filled.xlsx');
      const filled = new ExcelJS.Workbook();
      await filled.xlsx.readFile(join(workDir, 'outputs', 'filled.xlsx'));
      expect(filled.getWorksheet('账单')?.getCell('A2').value).toBe('万游');
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });
```

- [ ] **Step 2: Run the endpoint test and verify it fails**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/internalFileWorkbench.test.ts -t "stores pending template fill plans"
```

Expected: FAIL with 404 for `/internal/files/template-fill/propose`.

- [ ] **Step 3: Implement pending plan storage**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/pendingTemplateFill.ts`:

```ts
import { randomUUID } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

import { parseTemplateFillPlan } from './fillPlan.js';
import type { TemplateFillPlan } from './templateTypes.js';

export interface PendingTemplateFillPlan {
  pendingPlanId: string;
  runId: string;
  plan: TemplateFillPlan;
  confirmationText: string;
  createdAt: string;
}

export async function savePendingTemplateFillPlan(input: {
  workDir: string;
  runId: string;
  plan: unknown;
  confirmationText: string;
}): Promise<PendingTemplateFillPlan> {
  const pending: PendingTemplateFillPlan = {
    pendingPlanId: randomUUID(),
    runId: input.runId,
    plan: parseTemplateFillPlan(input.plan),
    confirmationText: input.confirmationText,
    createdAt: new Date().toISOString(),
  };
  await mkdir(join(input.workDir, 'results'), { recursive: true });
  await writeFile(
    pendingPlanPath(input.workDir, pending.pendingPlanId),
    JSON.stringify(pending, null, 2),
    'utf-8',
  );
  await writeFile(
    join(input.workDir, 'results', 'latest_pending_template_fill_plan.json'),
    JSON.stringify(pending, null, 2),
    'utf-8',
  );
  return pending;
}

export async function readPendingTemplateFillPlan(input: {
  workDir: string;
  pendingPlanId: string;
}): Promise<PendingTemplateFillPlan> {
  const raw = await readFile(pendingPlanPath(input.workDir, input.pendingPlanId), 'utf-8');
  const parsed = JSON.parse(raw) as PendingTemplateFillPlan;
  return {
    ...parsed,
    plan: parseTemplateFillPlan(parsed.plan),
  };
}

function pendingPlanPath(workDir: string, pendingPlanId: string): string {
  return join(workDir, 'results', `template_fill_plan_${pendingPlanId}.json`);
}
```

- [ ] **Step 4: Add endpoint schemas and handlers**

Modify `finance-agents/enterprise_ai_assistant/src/internalServer.ts` imports:

```ts
import {
  readPendingTemplateFillPlan,
  savePendingTemplateFillPlan,
} from './file-workbench/pendingTemplateFill.js';
import { executeTemplateFillPlan } from './file-workbench/templateFillEngine.js';
```

Add schemas near the existing file schemas:

```ts
const proposeTemplateFillSchema = z.object({
  session_id: z.string().min(1),
  run_id: z.string().min(1),
  plan: z.unknown(),
  confirmation_text: z.string().min(1),
});

const executeTemplateFillSchema = z.object({
  session_id: z.string().min(1),
  pending_plan_id: z.string().min(1).optional(),
  plan: z.unknown().optional(),
});
```

Add these routes before `/internal/artifacts/register`:

```ts
  app.post('/internal/files/template-fill/propose', async (req, res) => {
    const parsed = proposeTemplateFillSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '模板填充计划格式不正确' });
      return;
    }
    const session = await authorize(req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    try {
      const pending = await savePendingTemplateFillPlan({
        workDir: session.workDir,
        runId: parsed.data.run_id,
        plan: parsed.data.plan,
        confirmationText: parsed.data.confirmation_text,
      });
      res.json({
        success: true,
        pending_plan: {
          pending_plan_id: pending.pendingPlanId,
          confirmation_required: pending.plan.requires_confirmation,
          risk_level: pending.plan.risk_level,
          confirmation_text: pending.confirmationText,
          audit: pending.plan.audit,
        },
      });
    } catch (error) {
      respondFileError(res, deps.logger, 'template fill propose failed', error);
    }
  });

  app.post('/internal/files/template-fill/execute', async (req, res) => {
    const parsed = executeTemplateFillSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '模板填充执行请求格式不正确' });
      return;
    }
    const session = await authorize(req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    try {
      const plan = parsed.data.plan
        ? parsed.data.plan
        : (await readPendingTemplateFillPlan({
          workDir: session.workDir,
          pendingPlanId: parsed.data.pending_plan_id || '',
        })).plan;
      const output = await executeTemplateFillPlan({ workDir: session.workDir, plan });
      res.json({ success: true, output });
    } catch (error) {
      respondFileError(res, deps.logger, 'template fill execute failed', error);
    }
  });
```

Add both routes to the invalid-token loop in `internalFileWorkbench.test.ts`.

- [ ] **Step 5: Run internal endpoint tests**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/internalFileWorkbench.test.ts
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/file-workbench/pendingTemplateFill.ts \
  finance-agents/enterprise_ai_assistant/src/internalServer.ts \
  finance-agents/enterprise_ai_assistant/tests/internalFileWorkbench.test.ts
git commit -m "feat: add template fill plan endpoints"
```

---

## Task 5: Agent File Workbench Instructions and Helper API

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/workspace.test.ts`

- [ ] **Step 1: Write failing context expectations**

Modify `finance-agents/enterprise_ai_assistant/tests/workspace.test.ts` inside `writes file workbench helper instructions and tool wrapper`:

```ts
      expect(context).toContain('Template Fill Workflow');
      expect(context).toContain('Create a structured FillPlan');
      expect(context).toContain('Do not use fillXlsxTemplateBasic for normal uploaded business templates');
      expect(fileTool).toContain('proposeTemplateFillPlan');
      expect(fileTool).toContain('/internal/files/template-fill/propose');
      expect(fileTool).toContain('/internal/files/template-fill/execute');
```

- [ ] **Step 2: Run workspace test and verify it fails**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/workspace.test.ts -t "writes file workbench"
```

Expected: FAIL because the context and helper do not mention the new workflow.

- [ ] **Step 3: Update file workbench helper wrapper**

Modify the `FILE_WORKBENCH_TOOL` object in `contextWriter.ts`:

```ts
export const fileWorkbench = {
  inspectFiles: () => call('/internal/files/inspect', {}),
  exportRows: (input) => call('/internal/files/export-rows', input),
  proposeTemplateFillPlan: (input) => call('/internal/files/template-fill/propose', input),
  executeTemplateFillPlan: (input) => call('/internal/files/template-fill/execute', input),
  fillXlsxTemplateBasic: (input) => call('/internal/files/fill-xlsx-template-basic', input),
  registerOutput: (input) => call('/internal/artifacts/register', input),
};
```

Update the CLI usage branch to keep `inspect-files` and `register-output`; do not add a CLI branch for fill execution because agents should call the exported function from scripts where they can build structured JSON safely.

- [ ] **Step 4: Update Enterprise AI context instructions**

Replace the current `# File Workbench` section text in `contextWriter.ts` with:

```md
# File Workbench

Uploaded files are listed in tools/file_manifest.json and stored under inputs/.
Generated files must be written under outputs/ and registered through tools/file_workbench.mjs before being mentioned as downloadable.
Use xlsx or csv outputs only. If written explanation is needed, put it in a summary sheet or description rows inside the generated xlsx/csv.

## Template Fill Workflow

For normal uploaded business templates, do not use fillXlsxTemplateBasic. That helper is only for explicit {{placeholder}} workbooks.
For user templates, inspect tools/file_manifest.json first. Xlsx template entries can include templateProfile with sheets, regions, headers, merged cells, formulas, writable areas, and previewRows.
Create a structured FillPlan with plan_version, target, operations, audit, risk_level, and requires_confirmation.
Use proposeTemplateFillPlan when the plan is medium/high risk, mapping confidence is low, multiple target regions exist, or the user needs to confirm date/shop/amount basis.
Use executeTemplateFillPlan when the plan is low risk or the user has already confirmed a pending plan.
Final answers must describe the filled business workbook and include the download artifact after registration. Do not mention internal endpoints, scripts, command lines, or database tables.

Simple export or comparison tasks may execute directly through exportRows. If the user asks to place the result into an uploaded template, use the Template Fill Workflow instead.
```

- [ ] **Step 5: Run workspace test**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/workspace.test.ts
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts \
  finance-agents/enterprise_ai_assistant/tests/workspace.test.ts
git commit -m "feat: guide enterprise ai template fill workflow"
```

---

## Task 6: Confirmation Stream Event and Frontend Display

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/types.ts`
- Modify: `finance-web/src/enterprise-ai/types.ts`
- Modify: `finance-web/src/enterprise-ai/enterpriseAiApi.ts`
- Modify: `finance-web/src/types.ts`
- Modify: `finance-web/src/App.tsx`
- Modify: `finance-web/src/components/MessageBubble.tsx`
- Test: `finance-web/src/enterprise-ai/__tests__/enterpriseAiApi.test.ts`
- Test: `finance-web/tests/components/enterprise-ai-template-fill-confirmation.spec.tsx`

- [ ] **Step 1: Write failing stream parser test**

Append to `finance-web/src/enterprise-ai/__tests__/enterpriseAiApi.test.ts`:

```ts
  it('parses template fill confirmation events', () => {
    const events = parseEnterpriseAiNdjsonChunk(JSON.stringify({
      type: 'template_fill_confirmation',
      text: '将万游数据填入账单模板。',
      payload: {
        pending_plan_id: 'plan-1',
        risk_level: 'medium',
        audit: { shop_scope: '万游' },
      },
    }));

    expect(events[0]).toMatchObject({
      type: 'template_fill_confirmation',
      text: '将万游数据填入账单模板。',
      payload: {
        pending_plan_id: 'plan-1',
      },
    });
  });
```

- [ ] **Step 2: Run parser test and verify it fails**

```bash
cd /Users/kevin/workspace/financial-ai/finance-web
npx vitest run src/enterprise-ai/__tests__/enterpriseAiApi.test.ts
```

Expected: FAIL because the parser rejects the new event type.

- [ ] **Step 3: Add backend and frontend event type support**

Modify `finance-agents/enterprise_ai_assistant/src/types.ts`:

```ts
export interface StreamEvent {
  type:
    | 'stage'
    | 'assistant_delta'
    | 'artifact'
    | 'trace'
    | 'template_fill_confirmation'
    | 'done'
    | 'error';
  // keep existing optional fields
}
```

Modify `finance-web/src/enterprise-ai/types.ts` the same way:

```ts
export interface EnterpriseAiStreamEvent {
  type:
    | 'stage'
    | 'assistant_delta'
    | 'artifact'
    | 'trace'
    | 'template_fill_confirmation'
    | 'done'
    | 'error';
  // keep existing optional fields
}
```

Modify `finance-web/src/enterprise-ai/enterpriseAiApi.ts`:

```ts
const EVENT_TYPES = new Set([
  'stage',
  'assistant_delta',
  'artifact',
  'trace',
  'template_fill_confirmation',
  'done',
  'error',
]);
```

- [ ] **Step 4: Add message render model**

Modify `finance-web/src/types.ts` to add a message trace-free confirmation payload:

```ts
export interface EnterpriseAiTemplateFillConfirmation {
  pendingPlanId: string;
  riskLevel: 'low' | 'medium' | 'high';
  text: string;
  audit?: Record<string, unknown>;
}
```

Add optional field to `Message`:

```ts
templateFillConfirmation?: EnterpriseAiTemplateFillConfirmation;
```

- [ ] **Step 5: Render the confirmation block**

Modify `finance-web/src/components/MessageBubble.tsx` near existing Enterprise AI assistant content rendering:

```tsx
{message.templateFillConfirmation && (
  <div className="mt-3 rounded-lg border border-blue-100 bg-blue-50 p-3 text-sm text-slate-700">
    <div className="font-semibold text-slate-900">请确认模板填充方案</div>
    <div className="mt-1 whitespace-pre-wrap">{message.templateFillConfirmation.text}</div>
    <div className="mt-2 text-xs text-slate-500">回复“确认”后我会生成可下载文件。</div>
  </div>
)}
```

Keep this text business-facing. Do not display command names, table names, endpoint names, or raw JSON.

- [ ] **Step 6: Turn stream confirmation events into transient messages**

Modify `finance-web/src/App.tsx` in the Enterprise AI stream `onEvent` handler:

```ts
if (event.type === 'template_fill_confirmation') {
  const pendingPlanId = String(event.payload?.pending_plan_id || '');
  setMessages((prev) => [
    ...prev,
    {
      id: `template-fill-confirmation-${Date.now()}`,
      role: 'assistant',
      content: event.text || '',
      timestamp: new Date(),
      type: 'text',
      templateFillConfirmation: {
        pendingPlanId,
        riskLevel: (event.payload?.risk_level as 'low' | 'medium' | 'high') || 'medium',
        text: event.text || '',
        audit: event.payload?.audit as Record<string, unknown> | undefined,
      },
    },
  ]);
  return;
}
```

Use the `timestamp: new Date()` property shown above; `finance-web/src/types.ts` defines `Message.timestamp`.

- [ ] **Step 7: Add component smoke test**

Create `finance-web/tests/components/enterprise-ai-template-fill-confirmation.spec.tsx`:

```tsx
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import MessageBubble from '../../src/components/MessageBubble';
import type { Message } from '../../src/types';

describe('Enterprise AI template fill confirmation', () => {
  it('renders a business-facing confirmation card', () => {
    const message: Message = {
      id: 'm1',
      role: 'assistant',
      content: '将万游数据填入账单模板。',
      timestamp: new Date(),
      type: 'text',
      templateFillConfirmation: {
        pendingPlanId: 'plan-1',
        riskLevel: 'medium',
        text: '将万游数据填入账单模板。',
      },
    };

    render(<MessageBubble message={message} />);

    expect(screen.getByText('请确认模板填充方案')).toBeInTheDocument();
    expect(screen.getByText('将万游数据填入账单模板。')).toBeInTheDocument();
    expect(screen.queryByText(/internal|endpoint|table/i)).not.toBeInTheDocument();
  });
});
```

- [ ] **Step 8: Run frontend tests**

```bash
cd /Users/kevin/workspace/financial-ai/finance-web
npx vitest run src/enterprise-ai/__tests__/enterpriseAiApi.test.ts tests/components/enterprise-ai-template-fill-confirmation.spec.tsx
```

Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/types.ts \
  finance-web/src/enterprise-ai/types.ts \
  finance-web/src/enterprise-ai/enterpriseAiApi.ts \
  finance-web/src/types.ts \
  finance-web/src/App.tsx \
  finance-web/src/components/MessageBubble.tsx \
  finance-web/src/enterprise-ai/__tests__/enterpriseAiApi.test.ts \
  finance-web/tests/components/enterprise-ai-template-fill-confirmation.spec.tsx
git commit -m "feat: show enterprise ai template fill confirmations"
```

---

## Task 7: Template Profile Persistence

**Files:**
- Create: `finance-mcp/auth/migrations/056_enterprise_ai_template_profiles.sql`
- Create: `finance-agents/enterprise_ai_assistant/src/file-workbench/templateProfileRepository.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/index.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/internalServer.ts`
- Test: `finance-agents/enterprise_ai_assistant/tests/templateProfileRepository.test.ts`

- [ ] **Step 1: Write repository contract test**

Create `finance-agents/enterprise_ai_assistant/tests/templateProfileRepository.test.ts`:

```ts
import { describe, expect, it } from 'vitest';

import { PostgresTemplateProfileRepository } from '../src/file-workbench/templateProfileRepository.js';

class FakeClient {
  public queries: Array<{ sql: string; params?: unknown[] }> = [];
  async query<T = Record<string, unknown>>(sql: string, params?: unknown[]): Promise<{ rows: T[] }> {
    this.queries.push({ sql, params });
    if (sql.includes('RETURNING id')) return { rows: [{ id: 'profile-1' } as T] };
    return { rows: [{
      id: 'profile-1',
      profile_name: '店铺经营账单',
      workbook_fingerprint: 'sha256:abc',
      profile: { profileVersion: 1 },
      confirmed_mapping: { fields: [] },
      created_at: new Date('2026-07-07T00:00:00Z'),
      updated_at: new Date('2026-07-07T00:00:00Z'),
    } as T] };
  }
  release() {}
}

describe('template profile repository', () => {
  it('saves and loads confirmed company template mappings', async () => {
    const client = new FakeClient();
    const repository = new PostgresTemplateProfileRepository({
      connect: async () => client,
    });

    const id = await repository.upsertConfirmedProfile({
      companyId: 'company-1',
      profileName: '店铺经营账单',
      workbookFingerprint: 'sha256:abc',
      profile: { profileVersion: 1 },
      confirmedMapping: { fields: [] },
    });
    const loaded = await repository.findByFingerprint({
      companyId: 'company-1',
      workbookFingerprint: 'sha256:abc',
    });

    expect(id).toBe('profile-1');
    expect(loaded?.profileName).toBe('店铺经营账单');
    expect(client.queries[0].sql).toContain('enterprise_ai_template_profile');
    expect(client.queries[1].params).toEqual(['company-1', 'sha256:abc']);
  });
});
```

- [ ] **Step 2: Run repository test and verify it fails**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/templateProfileRepository.test.ts
```

Expected: FAIL because the repository module does not exist.

- [ ] **Step 3: Add migration**

Create `finance-mcp/auth/migrations/056_enterprise_ai_template_profiles.sql`:

```sql
CREATE TABLE IF NOT EXISTS public.enterprise_ai_template_profile (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id text NOT NULL,
  profile_name text NOT NULL DEFAULT '',
  workbook_fingerprint text NOT NULL,
  profile jsonb NOT NULL DEFAULT '{}'::jsonb,
  confirmed_mapping jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS enterprise_ai_template_profile_company_fingerprint_idx
  ON public.enterprise_ai_template_profile(company_id, workbook_fingerprint);

CREATE INDEX IF NOT EXISTS enterprise_ai_template_profile_company_updated_idx
  ON public.enterprise_ai_template_profile(company_id, updated_at DESC);
```

- [ ] **Step 4: Implement repository**

Create `finance-agents/enterprise_ai_assistant/src/file-workbench/templateProfileRepository.ts`:

```ts
interface QueryResult<T> {
  rows: T[];
}

interface PoolClientLike {
  query<T = Record<string, unknown>>(sql: string, params?: unknown[]): Promise<QueryResult<T>>;
  release(): void;
}

interface PoolLike {
  connect(): Promise<PoolClientLike>;
}

export interface TemplateProfileRecord {
  id: string;
  profileName: string;
  workbookFingerprint: string;
  profile: Record<string, unknown>;
  confirmedMapping: Record<string, unknown>;
  createdAt: string;
  updatedAt: string;
}

export interface TemplateProfileRepository {
  upsertConfirmedProfile(input: {
    companyId: string;
    profileName: string;
    workbookFingerprint: string;
    profile: Record<string, unknown>;
    confirmedMapping: Record<string, unknown>;
  }): Promise<string>;
  findByFingerprint(input: {
    companyId: string;
    workbookFingerprint: string;
  }): Promise<TemplateProfileRecord | null>;
}

export class PostgresTemplateProfileRepository implements TemplateProfileRepository {
  constructor(private readonly pool: PoolLike) {}

  async upsertConfirmedProfile(input: {
    companyId: string;
    profileName: string;
    workbookFingerprint: string;
    profile: Record<string, unknown>;
    confirmedMapping: Record<string, unknown>;
  }): Promise<string> {
    const client = await this.pool.connect();
    try {
      const result = await client.query<{ id: string }>(
        `
        INSERT INTO public.enterprise_ai_template_profile (
          company_id,
          profile_name,
          workbook_fingerprint,
          profile,
          confirmed_mapping
        )
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (company_id, workbook_fingerprint)
        DO UPDATE SET
          profile_name = EXCLUDED.profile_name,
          profile = EXCLUDED.profile,
          confirmed_mapping = EXCLUDED.confirmed_mapping,
          updated_at = now()
        RETURNING id
        `,
        [
          input.companyId,
          input.profileName,
          input.workbookFingerprint,
          input.profile,
          input.confirmedMapping,
        ],
      );
      const row = result.rows[0];
      if (!row) throw new Error('Failed to save template profile');
      return row.id;
    } finally {
      client.release();
    }
  }

  async findByFingerprint(input: {
    companyId: string;
    workbookFingerprint: string;
  }): Promise<TemplateProfileRecord | null> {
    const client = await this.pool.connect();
    try {
      const result = await client.query<{
        id: string;
        profile_name: string;
        workbook_fingerprint: string;
        profile: Record<string, unknown>;
        confirmed_mapping: Record<string, unknown>;
        created_at: string | Date;
        updated_at: string | Date;
      }>(
        `
        SELECT id, profile_name, workbook_fingerprint, profile, confirmed_mapping, created_at, updated_at
        FROM public.enterprise_ai_template_profile
        WHERE company_id = $1 AND workbook_fingerprint = $2
        `,
        [input.companyId, input.workbookFingerprint],
      );
      const row = result.rows[0];
      if (!row) return null;
      return {
        id: row.id,
        profileName: row.profile_name,
        workbookFingerprint: row.workbook_fingerprint,
        profile: row.profile,
        confirmedMapping: row.confirmed_mapping,
        createdAt: toIso(row.created_at),
        updatedAt: toIso(row.updated_at),
      };
    } finally {
      client.release();
    }
  }
}

function toIso(value: string | Date): string {
  return value instanceof Date ? value.toISOString() : new Date(value).toISOString();
}
```

- [ ] **Step 5: Wire repository into service construction**

Modify `finance-agents/enterprise_ai_assistant/src/index.ts`:

```ts
import { PostgresTemplateProfileRepository } from './file-workbench/templateProfileRepository.js';
```

After the persistence pool is created:

```ts
  const templateProfileRepository = persistencePool
    ? new PostgresTemplateProfileRepository(persistencePool)
    : null;
```

Pass it into `createInternalServer` dependencies:

```ts
    templateProfileRepository: templateProfileRepository || undefined,
```

Modify `InternalServerDeps` in `internalServer.ts`:

```ts
import type { TemplateProfileRepository } from './file-workbench/templateProfileRepository.js';

export interface InternalServerDeps {
  // existing fields
  templateProfileRepository?: TemplateProfileRepository;
}
```

- [ ] **Step 6: Run repository tests**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/templateProfileRepository.test.ts
```

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add finance-mcp/auth/migrations/056_enterprise_ai_template_profiles.sql \
  finance-agents/enterprise_ai_assistant/src/file-workbench/templateProfileRepository.ts \
  finance-agents/enterprise_ai_assistant/src/index.ts \
  finance-agents/enterprise_ai_assistant/src/internalServer.ts \
  finance-agents/enterprise_ai_assistant/tests/templateProfileRepository.test.ts
git commit -m "feat: persist enterprise ai template profiles"
```

---

## Task 8: Save Confirmed Template Mapping Endpoint

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/src/internalServer.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/internalFileWorkbench.test.ts`
- Modify: `finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts`

- [ ] **Step 1: Write failing save-profile endpoint test**

Append to `finance-agents/enterprise_ai_assistant/tests/internalFileWorkbench.test.ts`:

```ts
  it('saves confirmed template mappings through the internal server', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-internal-template-profile-'));
    const saved: Record<string, unknown>[] = [];
    try {
      const deps = makeDeps(workDir);
      deps.templateProfileRepository = {
        async upsertConfirmedProfile(input) {
          saved.push(input);
          return 'profile-1';
        },
        async findByFingerprint() {
          return null;
        },
      };
      const app = createInternalServer(deps);

      const response = await request(app)
        .post('/internal/files/template-profiles/confirm')
        .set('authorization', 'Bearer good-token')
        .send({
          session_id: 'session-1',
          profile_name: '店铺经营账单',
          workbook_fingerprint: 'sha256:abc',
          profile: { profileVersion: 1 },
          confirmed_mapping: { fields: [{ target: '金额', source: 'amount' }] },
        });

      expect(response.status).toBe(200);
      expect(response.body.profile_id).toBe('profile-1');
      expect(saved[0]).toMatchObject({
        companyId: 'company-1',
        profileName: '店铺经营账单',
        workbookFingerprint: 'sha256:abc',
      });
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });
```

- [ ] **Step 2: Run targeted test and verify it fails**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/internalFileWorkbench.test.ts -t "saves confirmed template mappings"
```

Expected: FAIL with 404.

- [ ] **Step 3: Add endpoint schema and route**

Modify `internalServer.ts`:

```ts
const confirmTemplateProfileSchema = z.object({
  session_id: z.string().min(1),
  profile_name: z.string().min(1),
  workbook_fingerprint: z.string().min(1),
  profile: z.record(z.string(), z.unknown()),
  confirmed_mapping: z.record(z.string(), z.unknown()),
});
```

Add route before artifact registration:

```ts
  app.post('/internal/files/template-profiles/confirm', async (req, res) => {
    const parsed = confirmTemplateProfileSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ success: false, error: '模板档案保存请求格式不正确' });
      return;
    }
    const session = await authorize(req, parsed.data.session_id);
    if (!session) {
      res.status(401).json({ success: false, error: '企业 AI 助手会话已失效' });
      return;
    }
    if (!deps.templateProfileRepository) {
      res.status(503).json({ success: false, error: '模板档案服务未启用' });
      return;
    }
    try {
      const profileId = await deps.templateProfileRepository.upsertConfirmedProfile({
        companyId: session.companyId,
        profileName: parsed.data.profile_name,
        workbookFingerprint: parsed.data.workbook_fingerprint,
        profile: parsed.data.profile,
        confirmedMapping: parsed.data.confirmed_mapping,
      });
      res.json({ success: true, profile_id: profileId });
    } catch (error) {
      respondFileError(res, deps.logger, 'template profile confirm failed', error);
    }
  });
```

Add this route to the invalid-token loop.

- [ ] **Step 4: Expose helper to agent**

Modify `contextWriter.ts` `fileWorkbench` object:

```ts
  saveConfirmedTemplateProfile: (input) => call('/internal/files/template-profiles/confirm', input),
```

Add one instruction line in `Template Fill Workflow`:

```md
After a user confirms a recurring template mapping, save the confirmed profile with saveConfirmedTemplateProfile so later uploads with the same workbook fingerprint can reuse it.
```

- [ ] **Step 5: Run internal file workbench and workspace tests**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/internalFileWorkbench.test.ts tests/workspace.test.ts
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add finance-agents/enterprise_ai_assistant/src/internalServer.ts \
  finance-agents/enterprise_ai_assistant/src/sessions/contextWriter.ts \
  finance-agents/enterprise_ai_assistant/tests/internalFileWorkbench.test.ts \
  finance-agents/enterprise_ai_assistant/tests/workspace.test.ts
git commit -m "feat: save confirmed enterprise ai template mappings"
```

---

## Task 9: End-to-End Regression and Build Verification

**Files:**
- Modify: `finance-agents/enterprise_ai_assistant/tests/uploadEndpoint.test.ts`
- Modify: `finance-agents/enterprise_ai_assistant/tests/fileWorkbenchExportTools.test.ts`
- No production code unless tests expose integration bugs.

- [ ] **Step 1: Add upload manifest profile assertion**

Modify `finance-agents/enterprise_ai_assistant/tests/uploadEndpoint.test.ts` in the csv upload test only if it remains csv-specific. Add a new xlsx upload test:

```ts
  it('uploads an xlsx template with a template profile in the manifest', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-upload-template-'));
    const uploadFile = join(root, '店铺经营账单_空白模板.xlsx');
    const workbook = new ExcelJS.Workbook();
    workbook.addWorksheet('账单').getRow(3).values = ['店铺', '金额'];
    await workbook.xlsx.writeFile(uploadFile);
    try {
      const app = createServer({
        config: { jwtSecret: 'secret', workRoot: root },
        runtime: createMockRuntime(),
        sessionStore: new InMemoryRuntimeSessionStore(),
      });
      const token = jwt.sign({ sub: 'user-1', company_id: 'company-1' }, 'secret');

      const response = await request(app)
        .post('/uploads')
        .set('authorization', `Bearer ${token}`)
        .field('chatSessionId', 'chat-1')
        .attach('file', uploadFile);

      expect(response.status).toBe(200);
      expect(response.body.file.roleHint).toBe('template');
      expect(response.body.file.templateProfile).toMatchObject({
        profileVersion: 1,
        classifiedRole: 'template',
      });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
```

Ensure imports include `ExcelJS` if not already present.

- [ ] **Step 2: Run targeted integration tests**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test -- tests/uploadEndpoint.test.ts tests/internalFileWorkbench.test.ts tests/templateFillEngine.test.ts
```

Expected: PASS.

- [ ] **Step 3: Run full Enterprise AI tests**

```bash
cd /Users/kevin/workspace/financial-ai/finance-agents/enterprise_ai_assistant
npm test
npm run build
```

Expected: all Enterprise AI tests PASS and TypeScript build exits 0.

- [ ] **Step 4: Run frontend targeted tests and build**

```bash
cd /Users/kevin/workspace/financial-ai/finance-web
npx vitest run src/enterprise-ai/__tests__/enterpriseAiApi.test.ts tests/components/enterprise-ai-template-fill-confirmation.spec.tsx
npm run build
```

Expected: targeted frontend tests PASS and production build exits 0.

- [ ] **Step 5: Run whitespace check**

```bash
cd /Users/kevin/workspace/financial-ai
git diff --check
```

Expected: no output and exit 0.

- [ ] **Step 6: Restart services**

```bash
cd /Users/kevin/workspace/financial-ai
./START_ALL_SERVICES.sh
```

Expected: all services report healthy, including `enterprise_ai` on port 8200 and `finance-web` on port 5173.

- [ ] **Step 7: Commit verification test updates**

```bash
git add finance-agents/enterprise_ai_assistant/tests/uploadEndpoint.test.ts \
  finance-agents/enterprise_ai_assistant/tests/fileWorkbenchExportTools.test.ts
git commit -m "test: cover enterprise ai template fill workflow"
```

---

## Spec Coverage Review

- Template classifier: Task 2.
- Template profiler: Task 2.
- FillPlan schema and validator: Tasks 1 and 3.
- Deterministic fill engine: Task 3.
- Pending confirmation path: Tasks 4 and 6.
- Business-facing confirmation display: Task 6.
- Reusable template profiles: Tasks 7 and 8.
- Existing AI table export remains unchanged: Tasks 5 and 9 verify that `exportRowsToXlsx` remains separate.
- Workspace path policy: Tasks 3 and 4 test unsafe path rejection.
- Artifact registration: existing `/internal/artifacts/register` remains unchanged; Task 5 keeps instructions requiring registration.

## Execution Notes

- Use TDD for each task: write the failing test, run it, implement the minimum code, rerun.
- Keep commits scoped to one task.
- Do not revert unrelated dirty files in this repository.
- After modifying Enterprise AI or frontend code, restart services with `./START_ALL_SERVICES.sh` before final handoff.
