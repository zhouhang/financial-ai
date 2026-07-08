import { describe, expect, it } from 'vitest';

import { loadConfig } from '../src/config.js';

describe('loadConfig', () => {
  it('maps DeepSeek Anthropic defaults', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      DEEPSEEK_API_KEY: 'deepseek-key',
      DB_HOST: 'localhost',
      DB_PORT: '5432',
      DB_NAME: 'tally',
      DB_USER: 'tally_user',
      DB_PASSWORD: 'pw',
      ENTERPRISE_AI_DATABASE_URL: 'postgresql://enterprise_ai_ro:pw@localhost:5432/tally',
      ENTERPRISE_AI_COMPANY_CONTEXT_SECRET: 'company-context-secret',
    });

    expect(config.port).toBe(8200);
    expect(config.internalPort).toBe(8201);
    expect(config.internalHost).toBe('127.0.0.1');
    expect(config.internalUrl).toBe('http://127.0.0.1:8201');
    expect(config.dataAgentBaseUrl).toBe('http://127.0.0.1:8100');
    expect(config.providerBaseUrl).toBe('https://api.deepseek.com/anthropic');
    expect(config.apiKey).toBe('deepseek-key');
    expect(config.model).toBe('deepseek-v4-pro');
    expect(config.defaultOpusModel).toBe('deepseek-v4-pro');
    expect(config.defaultSonnetModel).toBe('deepseek-v4-pro');
    expect(config.defaultHaikuModel).toBe('deepseek-v4-flash');
    expect(config.subagentModel).toBe('deepseek-v4-flash');
    expect(config.database.connectionString).toBe(
      'postgresql://enterprise_ai_ro:pw@localhost:5432/tally',
    );
    expect(config.persistenceDatabase).toMatchObject({
      host: 'localhost',
      port: 5432,
      database: 'tally',
      user: 'tally_user',
      password: 'pw',
    });
  });

  it('rejects missing API key', () => {
    expect(() => loadConfig({ JWT_SECRET: 'secret' })).toThrow(/ENTERPRISE_AI_API_KEY/);
  });

  it('allows mock runtime without database or company context secret', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      ENTERPRISE_AI_API_KEY: 'mock-key',
    });

    expect(config.runtime).toBe('mock');
    expect(config.database).toEqual({});
    expect(config.companyContextSecret).toBe('');
  });

  it('loads file workbench artifact and upload settings with safe defaults', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      ENTERPRISE_AI_API_KEY: 'test-key',
    });

    expect(config.artifactRoot).toBe('/var/lib/tally/enterprise-ai/artifacts');
    expect(config.publicBaseUrl).toBe('/api/enterprise-ai');
    expect(config.downloadTokenTtlHours).toBe(24);
    expect(config.uploadMaxBytes).toBe(20 * 1024 * 1024);
    expect(config.generatedFileMaxBytes).toBe(50 * 1024 * 1024);
    expect(config.storageBackend).toBe('local');
    expect(config.localUploadRoot).toBe('/app/finance-mcp/uploads');
  });

  it('strips trailing slashes from the public base URL', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      ENTERPRISE_AI_API_KEY: 'test-key',
      ENTERPRISE_AI_PUBLIC_BASE_URL: '/api/enterprise-ai/',
    });

    expect(config.publicBaseUrl).toBe('/api/enterprise-ai');
  });

  it('loads OSS settings from the shared storage environment', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      ENTERPRISE_AI_API_KEY: 'test-key',
      STORAGE_BACKEND: 'oss',
      OSS_BUCKET: 'finance-oss',
      OSS_ENDPOINT: 'https://oss-cn-hangzhou.aliyuncs.com',
      OSS_ACCESS_KEY_ID: 'ak',
      OSS_ACCESS_KEY_SECRET: 'sk',
      OSS_PREFIX: '/financial-ai/prod/',
      FINANCE_MCP_UPLOAD_DIR: '/var/lib/tally/uploads/',
    });

    expect(config.storageBackend).toBe('oss');
    expect(config.localUploadRoot).toBe('/var/lib/tally/uploads');
    expect(config.ossBucket).toBe('finance-oss');
    expect(config.ossEndpoint).toBe('https://oss-cn-hangzhou.aliyuncs.com');
    expect(config.ossAccessKeyId).toBe('ak');
    expect(config.ossAccessKeySecret).toBe('sk');
    expect(config.ossPrefix).toBe('financial-ai/prod');
  });

  it('requires complete host persistence database settings when DATABASE_URL is absent', () => {
    const baseEnv = {
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      ENTERPRISE_AI_API_KEY: 'test-key',
      DB_HOST: 'localhost',
      DB_NAME: 'tally',
      DB_USER: 'tally_user',
      DB_PASSWORD: 'pw',
    };

    for (const key of ['DB_HOST', 'DB_NAME', 'DB_USER', 'DB_PASSWORD'] as const) {
      const env = { ...baseEnv, [key]: undefined };

      expect(() => loadConfig(env)).toThrow(/DB_HOST, DB_NAME, DB_USER, and DB_PASSWORD/);
    }
  });

  it('uses the default persistence database port when DB_PORT is omitted', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      ENTERPRISE_AI_API_KEY: 'test-key',
      DB_HOST: 'localhost',
      DB_NAME: 'tally',
      DB_USER: 'tally_user',
      DB_PASSWORD: 'pw',
    });

    expect(config.persistenceDatabase.port).toBe(5432);
  });

  it('rejects malformed integer settings', () => {
    for (const value of ['20mb', '1e3', '10.5', ' 123abc ']) {
      expect(() =>
        loadConfig({
          JWT_SECRET: 'secret',
          ENTERPRISE_AI_RUNTIME: 'mock',
          ENTERPRISE_AI_API_KEY: 'test-key',
          ENTERPRISE_AI_UPLOAD_MAX_BYTES: value,
        }),
      ).toThrow(/Expected positive decimal integer/);
    }
  });

  it('prefers ENTERPRISE_AI_API_KEY over DEEPSEEK_API_KEY', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_API_KEY: 'enterprise-key',
      DEEPSEEK_API_KEY: 'deepseek-key',
      ENTERPRISE_AI_RUNTIME: 'mock',
    });

    expect(config.apiKey).toBe('enterprise-key');
  });

  it('ignores shared root PORT and uses ENTERPRISE_AI_PORT only', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      PORT: '8100',
    });

    expect(config.port).toBe(8200);
  });

  it('loads data-agent URL for chat-triggered reconciliation execution', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      DATA_AGENT_URL: 'http://data-agent:8100/',
    });

    expect(config.dataAgentBaseUrl).toBe('http://data-agent:8100');
  });

  it('enforces a minimum turn budget for file and reconciliation tasks', () => {
    const config = loadConfig({
      JWT_SECRET: 'secret',
      ENTERPRISE_AI_RUNTIME: 'mock',
      ENTERPRISE_AI_MAX_TURNS: '20',
    });

    expect(config.maxTurns).toBe(40);
  });
});
