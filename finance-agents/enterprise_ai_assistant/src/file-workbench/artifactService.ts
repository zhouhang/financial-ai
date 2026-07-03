import { createHash } from 'node:crypto';
import { copyFile, mkdir, readFile, stat } from 'node:fs/promises';
import path from 'node:path';

import type { ArtifactRepository } from '../artifacts/artifactRepository.js';
import {
  createDownloadToken,
  expiresAtFromNow,
  hashDownloadToken,
} from '../artifacts/downloadTokens.js';
import { resolveOutputPath } from './pathPolicy.js';
import type { GeneratedOutputKind } from './types.js';

export class LocalArtifactFileStore {
  constructor(private readonly root: string) {}

  async putFile(sourcePath: string, input: { runId: string; filename: string }): Promise<string> {
    const target = path.join(this.root, input.runId, input.filename);
    await mkdir(path.dirname(target), { recursive: true });
    await copyFile(sourcePath, target);
    return target;
  }
}

function contentTypeFor(filename: string): string {
  if (filename.endsWith('.csv')) return 'text/csv';
  if (filename.endsWith('.xlsx')) {
    return 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
  }
  return 'application/octet-stream';
}

async function checksumFor(pathname: string): Promise<string> {
  const data = await readFile(pathname);
  return `sha256:${createHash('sha256').update(data).digest('hex')}`;
}

export interface RegisteredArtifact {
  artifactId: string;
  filename: string;
  contentType: string;
  sizeBytes: number;
  checksum: string;
  downloadUrl: string;
  expiresAt: string;
  storedPath: string;
}

export async function registerGeneratedArtifact(input: {
  workDir: string;
  artifactRoot: string;
  repository: ArtifactRepository;
  sessionId: string;
  runId: string;
  relativeOutputPath: string;
  outputKind: GeneratedOutputKind;
  downloadTokenTtlHours: number;
  publicBaseUrl: string;
}): Promise<RegisteredArtifact> {
  const outputPath = resolveOutputPath(input.workDir, input.relativeOutputPath);
  const fileStat = await stat(outputPath);
  if (!fileStat.isFile()) {
    throw new Error('output path is not a file');
  }
  const filename = path.basename(outputPath);
  const store = new LocalArtifactFileStore(input.artifactRoot);
  const storedPath = await store.putFile(outputPath, { runId: input.runId, filename });
  const checksum = await checksumFor(outputPath);
  const contentType = contentTypeFor(filename);
  const expiresAt = expiresAtFromNow(input.downloadTokenTtlHours);
  const artifactId = await input.repository.recordArtifact({
    sessionId: input.sessionId,
    runId: input.runId,
    artifactType: 'file',
    storageRef: storedPath,
    contentPreview: filename,
    originalFilename: filename,
    contentType,
    sizeBytes: fileStat.size,
    checksum,
    expiresAt,
    metadata: { output_kind: input.outputKind },
  });
  const token = createDownloadToken();
  await input.repository.createDownloadToken({
    artifactId,
    tokenHash: hashDownloadToken(token),
    expiresAt,
  });
  return {
    artifactId,
    filename,
    contentType,
    sizeBytes: fileStat.size,
    checksum,
    downloadUrl: `${input.publicBaseUrl}/artifacts/download/${token}`,
    expiresAt,
    storedPath,
  };
}
