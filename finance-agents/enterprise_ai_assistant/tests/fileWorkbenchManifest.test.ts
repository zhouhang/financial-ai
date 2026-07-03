import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';

import { describe, expect, it } from 'vitest';

import { appendUploadedFileManifest, readFileManifest } from '../src/file-workbench/manifest.js';

describe('file workbench manifest', () => {
  it('writes and reads uploaded file manifest entries', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-manifest-'));
    try {
      await appendUploadedFileManifest(workDir, {
        fileId: 'file-1',
        originalFilename: '账单.xlsx',
        safeFilename: 'file-1__账单.xlsx',
        relativePath: 'inputs/file-1__账单.xlsx',
        contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        sizeBytes: 1024,
        checksum: 'sha256:abc',
        roleHint: 'source',
        sheets: [{ name: 'Sheet1', rowCount: 2, columnCount: 2, headers: ['订单号'], sampleRows: [] }],
      });

      const manifest = await readFileManifest(workDir);
      expect(manifest.files).toHaveLength(1);
      expect(manifest.files[0]).toMatchObject({
        fileId: 'file-1',
        originalFilename: '账单.xlsx',
        roleHint: 'source',
      });

      const raw = await readFile(join(workDir, 'tools', 'file_manifest.json'), 'utf-8');
      expect(JSON.parse(raw).files[0].relativePath).toBe('inputs/file-1__账单.xlsx');
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });

  it('replaces entries with the same fileId instead of duplicating', async () => {
    const workDir = await mkdtemp(join(tmpdir(), 'enterprise-ai-manifest-dup-'));
    try {
      const base = {
        fileId: 'file-1',
        originalFilename: 'a.csv',
        safeFilename: 'file-1__a.csv',
        relativePath: 'inputs/file-1__a.csv',
        contentType: 'text/csv',
        sizeBytes: 10,
        checksum: 'sha256:a',
        roleHint: 'source' as const,
        sheets: [],
      };
      await appendUploadedFileManifest(workDir, base);
      await appendUploadedFileManifest(workDir, { ...base, checksum: 'sha256:b' });

      const manifest = await readFileManifest(workDir);
      expect(manifest.files).toHaveLength(1);
      expect(manifest.files[0].checksum).toBe('sha256:b');
    } finally {
      await rm(workDir, { force: true, recursive: true });
    }
  });
});
