import { describe, expect, it } from 'vitest';

import {
  createDownloadToken,
  hashDownloadToken,
  isDownloadTokenActive,
} from '../src/artifacts/downloadTokens.js';

describe('artifact download tokens', () => {
  it('creates unguessable tokens and hashes them for storage', () => {
    const token = createDownloadToken();

    expect(token).toMatch(/^[A-Za-z0-9_-]{43,}$/);
    expect(hashDownloadToken(token)).toMatch(/^sha256:/);
    expect(hashDownloadToken(token)).toBe(hashDownloadToken(token));
    expect(createDownloadToken()).not.toBe(token);
  });

  it('treats expired and revoked token records as inactive', () => {
    const future = new Date(Date.now() + 60_000).toISOString();
    const past = new Date(Date.now() - 60_000).toISOString();

    expect(isDownloadTokenActive({ expiresAt: future, revokedAt: null })).toBe(true);
    expect(isDownloadTokenActive({ expiresAt: past, revokedAt: null })).toBe(false);
    expect(
      isDownloadTokenActive({ expiresAt: future, revokedAt: new Date().toISOString() }),
    ).toBe(false);
  });
});
