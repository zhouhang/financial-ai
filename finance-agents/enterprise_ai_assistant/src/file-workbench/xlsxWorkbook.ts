import { readFile } from 'node:fs/promises';

import ExcelJS from 'exceljs';
import JSZip from 'jszip';

type ExcelJsWorkbookBuffer = Parameters<ExcelJS.Workbook['xlsx']['load']>[0];

const OPTIONAL_REL_TYPES_TO_STRIP = [
  'http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments',
  'http://schemas.openxmlformats.org/officeDocument/2006/relationships/vmlDrawing',
];

const OPTIONAL_PART_PATTERNS = [
  /^xl\/comments\d+\.xml$/i,
  /^xl\/drawings\/vmlDrawing\d+\.vml$/i,
  /^xl\/threadedComments\/.*\.xml$/i,
  /^xl\/persons\/.*\.xml$/i,
];

export async function loadXlsxWorkbook(filePath: string): Promise<ExcelJS.Workbook> {
  const data = await readFile(filePath);
  try {
    return await loadWorkbookBuffer(data);
  } catch (initialError) {
    const sanitized = await stripFragileOptionalMetadata(data);
    if (!sanitized) {
      throw initialError;
    }
    try {
      return await loadWorkbookBuffer(sanitized);
    } catch {
      throw initialError;
    }
  }
}

async function loadWorkbookBuffer(data: Buffer): Promise<ExcelJS.Workbook> {
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(data as unknown as ExcelJsWorkbookBuffer);
  return workbook;
}

async function stripFragileOptionalMetadata(data: Buffer): Promise<Buffer | null> {
  let zip: JSZip;
  try {
    zip = await JSZip.loadAsync(data);
  } catch {
    return null;
  }

  let changed = false;
  for (const name of Object.keys(zip.files)) {
    if (OPTIONAL_PART_PATTERNS.some((pattern) => pattern.test(name))) {
      zip.remove(name);
      changed = true;
    }
  }

  for (const relName of Object.keys(zip.files)) {
    if (!/^xl\/worksheets\/_rels\/sheet\d+\.xml\.rels$/i.test(relName)) continue;
    const entry = zip.file(relName);
    if (!entry) continue;
    const xml = await entry.async('string');
    const stripped = stripOptionalWorksheetRelationships(xml);
    if (stripped !== xml) {
      zip.file(relName, stripped);
      changed = true;
    }
  }

  if (!changed) return null;
  return zip.generateAsync({ type: 'nodebuffer' });
}

function stripOptionalWorksheetRelationships(xml: string): string {
  return OPTIONAL_REL_TYPES_TO_STRIP.reduce((current, relType) => {
    const escapedType = escapeRegExp(relType);
    const relationshipPattern = new RegExp(
      `<Relationship\\b(?=[^>]*\\bType=["']${escapedType}["'])[^>]*(?:/>|>\\s*</Relationship>)`,
      'gi',
    );
    return current.replace(relationshipPattern, '');
  }, xml);
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}
