import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { CompanyDataContextService } from '../src/context/companyDataContextService.js';
import type { CompanyDataContextPack } from '../src/context/companyDataContextTypes.js';

function pack(sourceHash = 'hash-1'): CompanyDataContextPack {
  return {
    packType: 'company_data_context',
    companyId: 'company-1',
    generatedAt: '2026-07-03T04:00:00.000Z',
    sourceHash,
    datasets: [],
    availableAnalysis: [],
    dataGaps: [],
    queryExamples: [],
  };
}

describe('CompanyDataContextService', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-07-03T04:00:00.000Z'));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('returns a valid cached ready pack without rebuilding', async () => {
    const builder = vi.fn(async () => pack('hash-new'));
    const repository = {
      getPack: vi.fn(async () => ({
        pack: pack('hash-1'),
        markdown: '# cached',
        sourceHash: 'hash-1',
        status: 'ready',
        expiresAt: new Date(Date.now() + 3600_000).toISOString(),
      })),
      upsertPack: vi.fn(),
      markFailed: vi.fn(),
    };
    const service = new CompanyDataContextService({ repository, buildPack: builder });

    const resolved = await service.resolve('company-1');

    expect(resolved.source).toBe('cache');
    expect(resolved.stale).toBe(false);
    expect(resolved.markdown).toBe('# cached');
    expect(builder).not.toHaveBeenCalled();
  });

  it('builds a lightweight pack when cache is missing and starts full background refresh', async () => {
    const builder = vi
      .fn()
      .mockResolvedValueOnce(pack('hash-light'))
      .mockResolvedValueOnce(pack('hash-full'));
    const repository = {
      getPack: vi.fn(async () => null),
      upsertPack: vi.fn(),
      markFailed: vi.fn(),
    };
    const service = new CompanyDataContextService({
      repository,
      buildPack: builder,
    });

    const resolved = await service.resolve('company-1');
    await vi.runAllTimersAsync();

    expect(resolved.source).toBe('generated');
    expect(resolved.pack?.sourceHash).toBe('hash-light');
    expect(builder).toHaveBeenNthCalledWith(1, 'company-1', { includeStats: false });
    expect(builder).toHaveBeenNthCalledWith(2, 'company-1', { includeStats: true });
    expect(repository.upsertPack).toHaveBeenCalledWith(
      expect.objectContaining({
        companyId: 'company-1',
        pack: expect.objectContaining({ sourceHash: 'hash-light' }),
      }),
    );
  });

  it('uses stale cached pack and applies backoff after background refresh failure', async () => {
    const builder = vi.fn(async () => {
      throw new Error('refresh failed');
    });
    const repository = {
      getPack: vi.fn(async () => ({
        pack: pack('hash-stale'),
        markdown: '# stale',
        sourceHash: 'hash-stale',
        status: 'ready',
        expiresAt: new Date(Date.now() - 1_000).toISOString(),
      })),
      upsertPack: vi.fn(),
      markFailed: vi.fn(),
    };
    const service = new CompanyDataContextService({
      repository,
      buildPack: builder,
      refreshBackoffMs: 60_000,
    });

    const first = await service.resolve('company-1');
    await vi.runAllTimersAsync();
    const second = await service.resolve('company-1');

    expect(first.source).toBe('cache');
    expect(first.stale).toBe(true);
    expect(second.source).toBe('cache');
    expect(builder).toHaveBeenCalledTimes(1);
    expect(builder).toHaveBeenNthCalledWith(1, 'company-1', { includeStats: true });
    expect(repository.markFailed).toHaveBeenCalledWith(
      expect.objectContaining({ companyId: 'company-1', errorMessage: 'refresh failed' }),
    );
  });

  it('applies refresh backoff when background cache write fails', async () => {
    const builder = vi.fn(async () => pack('hash-full'));
    const repository = {
      getPack: vi.fn(async () => ({
        pack: pack('hash-stale'),
        markdown: '# stale',
        sourceHash: 'hash-stale',
        status: 'ready',
        expiresAt: new Date(Date.now() - 1_000).toISOString(),
      })),
      upsertPack: vi.fn(async () => {
        throw new Error('cache write failed');
      }),
      markFailed: vi.fn(),
    };
    const service = new CompanyDataContextService({
      repository,
      buildPack: builder,
      refreshBackoffMs: 60_000,
    });

    await service.resolve('company-1');
    await vi.runAllTimersAsync();
    await service.resolve('company-1');

    expect(builder).toHaveBeenCalledTimes(1);
    expect(repository.markFailed).toHaveBeenCalledWith(
      expect.objectContaining({ companyId: 'company-1', errorMessage: 'cache write failed' }),
    );
  });

  it('falls back when lightweight build fails and no cache exists', async () => {
    const repository = {
      getPack: vi.fn(async () => null),
      upsertPack: vi.fn(),
      markFailed: vi.fn(),
    };
    const service = new CompanyDataContextService({
      repository,
      buildPack: vi.fn(async () => {
        throw new Error('boom');
      }),
    });

    const resolved = await service.resolve('company-1');

    expect(resolved.source).toBe('fallback');
    expect(resolved.markdown).toContain('公司数据上下文暂不可用');
    expect(repository.markFailed).toHaveBeenCalled();
  });

  it('still returns a generated pack when only the cache table is unavailable', async () => {
    const repository = {
      getPack: vi.fn(async () => {
        throw new Error('cache table missing');
      }),
      upsertPack: vi.fn(async () => {
        throw new Error('cache write failed');
      }),
      markFailed: vi.fn(),
    };
    const service = new CompanyDataContextService({
      repository,
      buildPack: vi.fn(async () => pack('hash-light')),
    });

    const resolved = await service.resolve('company-1');

    expect(resolved.source).toBe('generated');
    expect(resolved.pack?.sourceHash).toBe('hash-light');
    expect(resolved.markdown).toContain('# Company Data Context');
  });
});
