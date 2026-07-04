import { createHmac, randomUUID } from 'node:crypto';
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';

import type { StorageObjectRecord, StorageObjectRepository } from './storageObjectRepository.js';
import { storeUploadedFile } from './uploadService.js';
import type { UploadedFileManifestEntry } from './types.js';

export interface ChatAttachmentRef {
  name?: string;
  path: string;
  size?: number;
}

export interface MaterializeChatAttachmentsInput {
  workDir: string;
  companyId: string;
  maxBytes: number;
  storage: UploadStorageConfig;
  storageObjectRepository?: StorageObjectRepository;
  attachments: ChatAttachmentRef[];
}

export interface UploadStorageConfig {
  backend: string;
  localUploadRoot: string;
  ossBucket: string;
  ossEndpoint: string;
  ossAccessKeyId: string;
  ossAccessKeySecret: string;
  ossPrefix: string;
}

export async function materializeChatAttachments(
  input: MaterializeChatAttachmentsInput,
): Promise<UploadedFileManifestEntry[]> {
  const entries: UploadedFileManifestEntry[] = [];
  for (const attachment of input.attachments) {
    entries.push(await materializeOneAttachment(input, attachment));
  }
  return entries;
}

async function materializeOneAttachment(
  input: MaterializeChatAttachmentsInput,
  attachment: ChatAttachmentRef,
): Promise<UploadedFileManifestEntry> {
  const logicalPath = validateLogicalUploadPath(attachment.path, input.companyId);
  const storageObject = await input.storageObjectRepository?.getByLogicalPath(logicalPath) ?? null;
  validateStorageObjectCompany(logicalPath, input.companyId, storageObject);
  if (storageObject?.sizeBytes && storageObject.sizeBytes > input.maxBytes) {
    throw new Error('上传文件超过企业 AI 文件工作台大小限制');
  }

  const originalFilename = resolveAttachmentFilename(attachment, logicalPath, storageObject);
  const contentType = storageObject?.contentType || '';
  const data = await readAttachmentBytes({
    logicalPath,
    storageObject,
    storage: input.storage,
    maxBytes: input.maxBytes,
  });
  if (data.length > input.maxBytes) {
    throw new Error('上传文件超过企业 AI 文件工作台大小限制');
  }

  const tempPath = path.join(input.workDir, 'inputs', `.materialize-${randomUUID()}`);
  await mkdir(path.dirname(tempPath), { recursive: true });
  await writeFile(tempPath, data);
  try {
    return await storeUploadedFile({
      workDir: input.workDir,
      tempPath,
      originalFilename,
      contentType,
      sizeBytes: data.length,
      sourceLogicalPath: logicalPath,
    });
  } catch (error) {
    await rm(tempPath, { force: true });
    throw error;
  }
}

export function validateLogicalUploadPath(filePath: string, companyId: string): string {
  const logicalPath = String(filePath || '').trim();
  if (!logicalPath.startsWith('/uploads/')) {
    throw new Error('仅支持处理当前聊天上传的文件');
  }
  if (logicalPath.includes('..') || logicalPath.includes('\\') || logicalPath.includes('\0')) {
    throw new Error('上传文件路径不合法');
  }
  if (logicalPath.startsWith('/uploads/oss/')) {
    const companyPrefix = `/uploads/oss/${companyId}/`;
    if (!logicalPath.startsWith(companyPrefix)) {
      throw new Error('上传文件不属于当前公司');
    }
  }
  return logicalPath;
}

function validateStorageObjectCompany(
  logicalPath: string,
  companyId: string,
  storageObject: StorageObjectRecord | null,
): void {
  if (storageObject && !storageObject.companyId) {
    throw new Error('无法验证上传文件归属');
  }
  if (storageObject?.companyId && storageObject.companyId !== companyId) {
    throw new Error('上传文件不属于当前公司');
  }
  if (logicalPath.startsWith('/uploads/oss/')) {
    const companyPrefix = `/uploads/oss/${companyId}/`;
    if (!logicalPath.startsWith(companyPrefix)) {
      throw new Error('上传文件不属于当前公司');
    }
    return;
  }
  if (!storageObject) {
    throw new Error('无法验证上传文件归属');
  }
}

async function readAttachmentBytes(input: {
  logicalPath: string;
  storageObject: StorageObjectRecord | null;
  storage: UploadStorageConfig;
  maxBytes: number;
}): Promise<Buffer> {
  const provider = (input.storageObject?.storageProvider || '').toLowerCase();
  if (provider === 'oss' || (!provider && input.logicalPath.startsWith('/uploads/oss/'))) {
    return readOssObject(input);
  }
  if ((provider === 'local' || !provider) && input.storageObject?.localPath) {
    return readLocalFile(input.storageObject.localPath, input.storage.localUploadRoot);
  }
  throw new Error('无法读取未登记的上传文件');
}

async function readOssObject(input: {
  logicalPath: string;
  storageObject: StorageObjectRecord | null;
  storage: UploadStorageConfig;
  maxBytes: number;
}): Promise<Buffer> {
  const bucket = input.storageObject?.storageBucket || input.storage.ossBucket;
  const key = input.storageObject?.storageKey || storageKeyFromLogicalPath(input.logicalPath, input.storage);
  if (!bucket || !key || !input.storage.ossEndpoint || !input.storage.ossAccessKeyId || !input.storage.ossAccessKeySecret) {
    throw new Error('OSS 读取配置不完整，无法读取上传文件');
  }

  const date = new Date().toUTCString();
  const canonicalResource = `/${bucket}/${key}`;
  const stringToSign = `GET\n\n\n${date}\n${canonicalResource}`;
  const signature = createHmac('sha1', input.storage.ossAccessKeySecret)
    .update(stringToSign)
    .digest('base64');
  const response = await fetch(buildOssObjectUrl(input.storage.ossEndpoint, bucket, key), {
    method: 'GET',
    headers: {
      Date: date,
      Authorization: `OSS ${input.storage.ossAccessKeyId}:${signature}`,
    },
  });
  if (!response.ok) {
    throw new Error(`读取 OSS 上传文件失败: ${response.status}`);
  }
  const declaredLength = Number(response.headers.get('content-length') || 0);
  if (Number.isFinite(declaredLength) && declaredLength > input.maxBytes) {
    throw new Error('上传文件超过企业 AI 文件工作台大小限制');
  }
  return Buffer.from(await response.arrayBuffer());
}

async function readLocalFile(filePath: string, localUploadRoot: string): Promise<Buffer> {
  const uploadRoot = path.resolve(localUploadRoot);
  const target = path.resolve(filePath);
  if (target !== uploadRoot && !target.startsWith(`${uploadRoot}${path.sep}`)) {
    throw new Error('上传文件路径不合法');
  }
  return readFile(target);
}

function storageKeyFromLogicalPath(logicalPath: string, storage: UploadStorageConfig): string {
  const marker = '/uploads/oss/';
  if (!logicalPath.startsWith(marker)) {
    return '';
  }
  const parts = logicalPath.slice(marker.length).split('/');
  const companyId = parts.shift();
  const relativeKey = parts.join('/');
  if (!companyId || !relativeKey) {
    return '';
  }
  const prefix = storage.ossPrefix ? `${storage.ossPrefix}/` : '';
  return `${prefix}uploads/${companyId}/${relativeKey}`;
}

function buildOssObjectUrl(endpoint: string, bucket: string, key: string): string {
  const normalizedEndpoint = endpoint.includes('://') ? endpoint : `https://${endpoint}`;
  const url = new URL(normalizedEndpoint);
  if (!url.hostname.startsWith(`${bucket}.`)) {
    url.host = `${bucket}.${url.host}`;
  }
  url.pathname = `/${encodeOssKey(key)}`;
  url.search = '';
  return url.toString();
}

function encodeOssKey(key: string): string {
  return key.split('/').map((segment) => encodeURIComponent(segment)).join('/');
}

function resolveAttachmentFilename(
  attachment: ChatAttachmentRef,
  logicalPath: string,
  storageObject: StorageObjectRecord | null,
): string {
  const storedName = String(storageObject?.originalFilename || '').trim();
  if (storedName) {
    return path.basename(storedName);
  }
  const rawName = String(attachment.name || '').trim();
  if (rawName) {
    return path.basename(rawName);
  }
  const decodedPath = safeDecodeURIComponent(logicalPath);
  return path.basename(decodedPath) || 'upload';
}

function safeDecodeURIComponent(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}
