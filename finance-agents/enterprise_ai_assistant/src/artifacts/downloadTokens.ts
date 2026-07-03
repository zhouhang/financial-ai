import { createHash, randomBytes } from 'node:crypto';

export interface DownloadTokenRecordState {
  expiresAt: string;
  revokedAt?: string | null;
}

export function createDownloadToken(): string {
  return randomBytes(32).toString('base64url');
}

export function hashDownloadToken(token: string): string {
  return `sha256:${createHash('sha256').update(token).digest('hex')}`;
}

export function expiresAtFromNow(hours: number): string {
  return new Date(Date.now() + hours * 60 * 60 * 1000).toISOString();
}

export function isDownloadTokenActive(record: DownloadTokenRecordState): boolean {
  if (record.revokedAt) {
    return false;
  }
  return new Date(record.expiresAt).getTime() > Date.now();
}
