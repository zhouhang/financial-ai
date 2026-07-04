import { describe, expect, it } from 'vitest';

import {
  enterpriseAiArtifactEventToAttachment,
  enterpriseAiMetadataArtifactsToAttachments,
} from '../artifactAttachments';

describe('enterprise AI artifact attachments', () => {
  it('turns artifact stream payloads into downloadable attachments', () => {
    expect(
      enterpriseAiArtifactEventToAttachment({
        type: 'artifact',
        payload: {
          filename: 'report.xlsx',
          size_bytes: 2048,
          download_url: '/api/enterprise-ai/artifacts/download/token',
        },
      }),
    ).toEqual({
      name: 'report.xlsx',
      size: 2048,
      path: '/api/enterprise-ai/artifacts/download/token',
    });
  });

  it('turns persisted metadata artifacts into attachments', () => {
    expect(
      enterpriseAiMetadataArtifactsToAttachments({
        artifacts: [{
          filename: 'report.csv',
          size_bytes: 8,
          download_url: '/api/enterprise-ai/artifacts/download/token',
        }],
      }),
    ).toEqual([{
      name: 'report.csv',
      size: 8,
      path: '/api/enterprise-ai/artifacts/download/token',
    }]);
  });
});
