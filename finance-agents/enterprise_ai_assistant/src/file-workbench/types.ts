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
