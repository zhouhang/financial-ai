import type { MessageAttachment } from '../types';
import type { EnterpriseAiStreamEvent } from './types';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function attachmentFromPayload(payload: unknown): MessageAttachment | null {
  if (!isRecord(payload)) {
    return null;
  }

  const downloadUrl = typeof payload.download_url === 'string' ? payload.download_url : '';
  const filename = typeof payload.filename === 'string' ? payload.filename : '生成文件';
  const sizeBytes = typeof payload.size_bytes === 'number' ? payload.size_bytes : 0;
  if (!downloadUrl) {
    return null;
  }

  return {
    name: filename,
    path: downloadUrl,
    size: Number.isFinite(sizeBytes) ? sizeBytes : 0,
  };
}

export function enterpriseAiArtifactEventToAttachment(
  event: EnterpriseAiStreamEvent,
): MessageAttachment | null {
  return attachmentFromPayload(event.payload);
}

export function enterpriseAiMetadataArtifactsToAttachments(
  metadata: Record<string, unknown> | undefined,
): MessageAttachment[] | undefined {
  const artifacts = metadata?.artifacts;
  if (!Array.isArray(artifacts)) {
    return undefined;
  }

  const attachments = artifacts
    .map(attachmentFromPayload)
    .filter((attachment): attachment is MessageAttachment => Boolean(attachment));
  return attachments.length ? attachments : undefined;
}
