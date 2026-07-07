import { createHash, randomUUID } from 'node:crypto';
import { mkdir, readFile, rename, rm } from 'node:fs/promises';
import path from 'node:path';

import { appendUploadedFileManifest } from './manifest.js';
import { inspectUploadedFile, isAllowedUploadFilename } from './fileInspector.js';
import type { UploadedFileManifestEntry } from './types.js';

export async function storeUploadedFile(input: {
  workDir: string;
  tempPath: string;
  originalFilename: string;
  contentType: string;
  sizeBytes: number;
  sourceLogicalPath?: string;
}): Promise<UploadedFileManifestEntry> {
  if (!isAllowedUploadFilename(input.originalFilename)) {
    await rm(input.tempPath, { force: true });
    throw new Error('仅支持上传 .csv 或 .xlsx 文件');
  }
  const fileId = randomUUID();
  const safeFilename = `${fileId}__${sanitizeFilename(input.originalFilename)}`;
  const inputsDir = path.join(input.workDir, 'inputs');
  await mkdir(inputsDir, { recursive: true });
  const target = path.join(inputsDir, safeFilename);
  await rename(input.tempPath, target);
  const checksum = await checksumFor(target);
  let inspected: Awaited<ReturnType<typeof inspectUploadedFile>>;
  try {
    inspected = await inspectUploadedFile({
      path: target,
      originalFilename: input.originalFilename,
      contentType: input.contentType,
      checksum,
    });
  } catch (error) {
    // 文件内容与扩展名不符（例如假 .xlsx）：删掉入库文件并明确报错，
    // 不能让损坏文件留在 inputs/ 里被后续任务消费。
    await rm(target, { force: true });
    throw new Error(
      `文件解析失败，请确认内容为有效的 CSV/XLSX：${error instanceof Error ? error.message : String(error)}`,
    );
  }
  const entry: UploadedFileManifestEntry = {
    fileId,
    originalFilename: input.originalFilename,
    safeFilename,
    relativePath: `inputs/${safeFilename}`,
    sourceLogicalPath: input.sourceLogicalPath,
    contentType: input.contentType,
    sizeBytes: input.sizeBytes,
    checksum,
    roleHint: inspected.roleHint,
    sheets: inspected.sheets,
    templateProfile: inspected.templateProfile,
  };
  await appendUploadedFileManifest(input.workDir, entry);
  return entry;
}

function sanitizeFilename(filename: string): string {
  const clean = path.basename(filename).replace(/[^\p{L}\p{N}._-]+/gu, '_');
  return clean || 'upload.bin';
}

async function checksumFor(filePath: string): Promise<string> {
  const data = await readFile(filePath);
  return `sha256:${createHash('sha256').update(data).digest('hex')}`;
}
