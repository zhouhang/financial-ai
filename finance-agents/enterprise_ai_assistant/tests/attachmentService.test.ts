import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { describe, expect, it } from 'vitest';

import { materializeChatAttachments } from '../src/file-workbench/attachmentService.js';
import type { UploadStorageConfig } from '../src/file-workbench/attachmentService.js';

const storage = (localUploadRoot: string): UploadStorageConfig => ({
  backend: 'local',
  localUploadRoot,
  ossBucket: '',
  ossEndpoint: '',
  ossAccessKeyId: '',
  ossAccessKeySecret: '',
  ossPrefix: '',
});

describe('enterprise AI chat attachment materialization', () => {
  it('rejects legacy local upload paths when company ownership cannot be verified', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-attachment-unverified-'));
    try {
      await expect(materializeChatAttachments({
        workDir: join(root, 'work'),
        companyId: 'company-1',
        maxBytes: 1024 * 1024,
        storage: storage(join(root, 'uploads')),
        storageObjectRepository: {
          async getByLogicalPath() {
            return null;
          },
        },
        attachments: [{ name: 'orders.csv', path: '/uploads/2026-07-04/orders.csv' }],
      })).rejects.toThrow('无法验证上传文件归属');
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });

  it('allows registered local uploads only for the current company', async () => {
    const root = await mkdtemp(join(tmpdir(), 'enterprise-ai-attachment-local-'));
    const uploadRoot = join(root, 'uploads');
    const localPath = join(uploadRoot, '2026-07-04', 'orders.csv');
    await mkdir(join(uploadRoot, '2026-07-04'), { recursive: true });
    await writeFile(localPath, '订单号,金额\nA1,10\n', 'utf-8');

    try {
      const entries = await materializeChatAttachments({
        workDir: join(root, 'work'),
        companyId: 'company-1',
        maxBytes: 1024 * 1024,
        storage: storage(uploadRoot),
        storageObjectRepository: {
          async getByLogicalPath(logicalPath) {
            return {
              logicalPath,
              companyId: 'company-1',
              storageProvider: 'local',
              storageBucket: '',
              storageKey: '',
              storageUri: '',
              localPath,
              originalFilename: 'orders.csv',
              contentType: 'text/csv',
              sizeBytes: 18,
              checksum: '',
            };
          },
        },
        attachments: [{ name: 'orders.csv', path: '/uploads/2026-07-04/orders.csv' }],
      });

      expect(entries[0]).toMatchObject({
        originalFilename: 'orders.csv',
        roleHint: 'source',
        sourceLogicalPath: '/uploads/2026-07-04/orders.csv',
      });
    } finally {
      await rm(root, { force: true, recursive: true });
    }
  });
});
