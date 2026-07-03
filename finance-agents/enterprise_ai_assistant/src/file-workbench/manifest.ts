import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

import type { FileManifest, UploadedFileManifestEntry } from './types.js';

const EMPTY_MANIFEST: FileManifest = { version: 1, files: [] };

export function manifestPath(workDir: string): string {
  return join(workDir, 'tools', 'file_manifest.json');
}

export async function readFileManifest(workDir: string): Promise<FileManifest> {
  try {
    const raw = await readFile(manifestPath(workDir), 'utf-8');
    const parsed = JSON.parse(raw) as FileManifest;
    if (parsed.version !== 1 || !Array.isArray(parsed.files)) {
      return EMPTY_MANIFEST;
    }
    return parsed;
  } catch {
    return EMPTY_MANIFEST;
  }
}

export async function writeFileManifest(workDir: string, manifest: FileManifest): Promise<void> {
  await mkdir(join(workDir, 'tools'), { recursive: true });
  await writeFile(manifestPath(workDir), JSON.stringify(manifest, null, 2), 'utf-8');
}

export async function appendUploadedFileManifest(
  workDir: string,
  entry: UploadedFileManifestEntry,
): Promise<FileManifest> {
  const manifest = await readFileManifest(workDir);
  const next = {
    version: 1 as const,
    files: [...manifest.files.filter((file) => file.fileId !== entry.fileId), entry],
  };
  await writeFileManifest(workDir, next);
  return next;
}
