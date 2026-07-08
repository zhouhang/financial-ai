import type { PoolConfig } from 'pg';

export type EnterpriseAiRuntimeMode = 'claude' | 'mock';

export interface AppConfig {
  port: number;
  host: string;
  internalUrl: string;
  internalHost: string;
  internalPort: number;
  dataAgentBaseUrl: string;
  runtime: EnterpriseAiRuntimeMode;
  jwtSecret: string;
  provider: string;
  providerBaseUrl: string;
  apiKey: string;
  model: string;
  defaultOpusModel: string;
  defaultSonnetModel: string;
  defaultHaikuModel: string;
  subagentModel: string;
  effortLevel: string;
  workRoot: string;
  artifactRoot: string;
  publicBaseUrl: string;
  downloadTokenTtlHours: number;
  uploadMaxBytes: number;
  generatedFileMaxBytes: number;
  storageBackend: string;
  localUploadRoot: string;
  ossBucket: string;
  ossEndpoint: string;
  ossAccessKeyId: string;
  ossAccessKeySecret: string;
  ossPrefix: string;
  sessionTtlMinutes: number;
  maxSessionLifetimeHours: number;
  maxTurns: number;
  timeoutSeconds: number;
  dbStatementTimeoutMs: number;
  dbPoolMax: number;
  trustGatePoolMax: number;
  maxResultRows: number;
  database: PoolConfig;
  persistenceDatabase: PoolConfig;
  companyContextSecret: string;
}

type Env = Record<string, string | undefined>;

const DEFAULT_INTERNAL_URL = 'http://127.0.0.1:8201';

export function loadConfig(env: Env = process.env): AppConfig {
  const runtime = parseRuntime(env.ENTERPRISE_AI_RUNTIME);
  const jwtSecret = required(env.JWT_SECRET, 'JWT_SECRET');
  const apiKey = (env.ENTERPRISE_AI_API_KEY || env.DEEPSEEK_API_KEY || '').trim();

  if (!apiKey && runtime !== 'mock') {
    throw new Error('ENTERPRISE_AI_API_KEY is required; DEEPSEEK_API_KEY may be used as fallback');
  }

  const databaseUrl = (env.ENTERPRISE_AI_DATABASE_URL || '').trim();
  if (!databaseUrl && runtime !== 'mock') {
    throw new Error('ENTERPRISE_AI_DATABASE_URL is required unless ENTERPRISE_AI_RUNTIME=mock');
  }

  const companyContextSecret = (env.ENTERPRISE_AI_COMPANY_CONTEXT_SECRET || '').trim();
  if (!companyContextSecret && runtime !== 'mock') {
    throw new Error(
      'ENTERPRISE_AI_COMPANY_CONTEXT_SECRET is required unless ENTERPRISE_AI_RUNTIME=mock',
    );
  }

  const persistenceDatabase = buildPersistenceDatabaseConfig(env);
  if (!hasDatabaseConfig(persistenceDatabase) && runtime !== 'mock') {
    throw new Error('DATABASE_URL or DB_HOST is required unless ENTERPRISE_AI_RUNTIME=mock');
  }

  const internalUrl = (
    env.ENTERPRISE_AI_INTERNAL_URL ||
    buildDefaultInternalUrl(env) ||
    DEFAULT_INTERNAL_URL
  ).trim();
  const parsedInternalUrl = parseInternalUrl(internalUrl);
  const workRoot = env.ENTERPRISE_AI_WORK_ROOT || '/var/lib/tally/enterprise-ai';
  const maxTurns = Math.max(parseInteger(env.ENTERPRISE_AI_MAX_TURNS, 40), 40);

  return {
    port: parseInteger(env.ENTERPRISE_AI_PORT, 8200),
    host: env.ENTERPRISE_AI_HOST || '0.0.0.0',
    internalUrl,
    internalHost: parsedInternalUrl.hostname,
    internalPort: parsedInternalUrl.port,
    dataAgentBaseUrl: (
      env.ENTERPRISE_AI_DATA_AGENT_URL ||
      env.DATA_AGENT_URL ||
      env.DATA_AGENT_BASE_URL ||
      'http://127.0.0.1:8100'
    ).trim().replace(/\/+$/, ''),
    runtime,
    jwtSecret,
    provider: env.ENTERPRISE_AI_PROVIDER || 'deepseek',
    providerBaseUrl: env.ENTERPRISE_AI_BASE_URL || 'https://api.deepseek.com/anthropic',
    apiKey,
    model: env.ENTERPRISE_AI_MODEL || 'deepseek-v4-pro',
    defaultOpusModel: env.ENTERPRISE_AI_DEFAULT_OPUS_MODEL || 'deepseek-v4-pro',
    defaultSonnetModel: env.ENTERPRISE_AI_DEFAULT_SONNET_MODEL || 'deepseek-v4-pro',
    defaultHaikuModel: env.ENTERPRISE_AI_DEFAULT_HAIKU_MODEL || 'deepseek-v4-flash',
    subagentModel: env.ENTERPRISE_AI_SUBAGENT_MODEL || 'deepseek-v4-flash',
    effortLevel: env.ENTERPRISE_AI_EFFORT_LEVEL || 'max',
    workRoot,
    artifactRoot: env.ENTERPRISE_AI_ARTIFACT_ROOT || `${workRoot}/artifacts`,
    // nginx 只把 /api/enterprise-ai/ 代理到本服务，下载链接必须带该前缀，
    // 裸 /artifacts/download/... 在 web 源站是 404。
    publicBaseUrl: (env.ENTERPRISE_AI_PUBLIC_BASE_URL || '/api/enterprise-ai').replace(/\/$/, ''),
    downloadTokenTtlHours: parseInteger(env.ENTERPRISE_AI_DOWNLOAD_TOKEN_TTL_HOURS, 24),
    uploadMaxBytes: parseInteger(env.ENTERPRISE_AI_UPLOAD_MAX_BYTES, 20 * 1024 * 1024),
    generatedFileMaxBytes: parseInteger(
      env.ENTERPRISE_AI_GENERATED_FILE_MAX_BYTES,
      50 * 1024 * 1024,
    ),
    storageBackend: (env.STORAGE_BACKEND || 'local').trim().toLowerCase(),
    localUploadRoot: (
      env.ENTERPRISE_AI_LOCAL_UPLOAD_ROOT ||
      env.FINANCE_MCP_UPLOAD_DIR ||
      env.UPLOAD_DIR ||
      '/app/finance-mcp/uploads'
    ).replace(/\/$/, ''),
    ossBucket: (env.OSS_BUCKET || '').trim(),
    ossEndpoint: (env.OSS_ENDPOINT || '').trim(),
    ossAccessKeyId: (env.OSS_ACCESS_KEY_ID || '').trim(),
    ossAccessKeySecret: (env.OSS_ACCESS_KEY_SECRET || '').trim(),
    ossPrefix: (env.OSS_PREFIX || 'financial-ai/prod').trim().replace(/^\/+|\/+$/g, ''),
    sessionTtlMinutes: parseInteger(env.ENTERPRISE_AI_SESSION_TTL_MINUTES, 30),
    maxSessionLifetimeHours: parseInteger(env.ENTERPRISE_AI_MAX_SESSION_LIFETIME_HOURS, 24),
    // 核对/生成文件类任务是多步的(探schema→取数→写脚本→生成xlsx→注册产物)，
    // 20 轮偏少;配合走索引的高效取数(见 contextWriter 性能规则)和 600s 超时兜底，
    // 放宽到 40。仍可用 ENTERPRISE_AI_MAX_TURNS 覆盖。
    maxTurns,
    timeoutSeconds: parseInteger(env.ENTERPRISE_AI_TIMEOUT_SECONDS, 600),
    dbStatementTimeoutMs: parseInteger(env.ENTERPRISE_AI_DB_STATEMENT_TIMEOUT_MS, 60_000),
    dbPoolMax: parseInteger(env.ENTERPRISE_AI_DB_POOL_MAX, 10),
    trustGatePoolMax: parseInteger(env.ENTERPRISE_AI_TRUST_POOL_MAX, 3),
    maxResultRows: parseInteger(env.ENTERPRISE_AI_MAX_RESULT_ROWS, 5_000),
    database: databaseUrl ? { connectionString: databaseUrl } : {},
    persistenceDatabase,
    companyContextSecret,
  };
}

function parseRuntime(value: string | undefined): EnterpriseAiRuntimeMode {
  if (!value) {
    return 'claude';
  }
  if (value === 'mock' || value === 'claude') {
    return value;
  }
  throw new Error(`Unsupported ENTERPRISE_AI_RUNTIME: ${value}`);
}

function required(value: string | undefined, name: string): string {
  const normalized = (value || '').trim();
  if (!normalized) {
    throw new Error(`${name} is required`);
  }
  return normalized;
}

function parseInteger(value: string | undefined, fallback: number): number {
  const raw = (value || '').trim();
  if (!raw) {
    return fallback;
  }
  if (!/^[1-9]\d*$/.test(raw)) {
    throw new Error(`Expected positive decimal integer but got: ${value}`);
  }
  return Number.parseInt(raw, 10);
}

function parseInternalUrl(value: string): { hostname: string; port: number } {
  const parsed = new URL(value);
  const port = parsed.port ? Number.parseInt(parsed.port, 10) : parsed.protocol === 'https:' ? 443 : 80;
  return {
    hostname: parsed.hostname || '127.0.0.1',
    port,
  };
}

function buildDefaultInternalUrl(env: Env): string {
  const port = env.ENTERPRISE_AI_INTERNAL_PORT;
  if (!port) {
    return '';
  }
  const host = (env.ENTERPRISE_AI_INTERNAL_HOST || '127.0.0.1').trim();
  return `http://${host}:${parseInteger(port, 8201)}`;
}

function buildPersistenceDatabaseConfig(env: Env): PoolConfig {
  const databaseUrl = (env.DATABASE_URL || '').trim();
  if (databaseUrl) {
    return { connectionString: databaseUrl };
  }

  const host = (env.DB_HOST || '').trim();
  const database = (env.DB_NAME || '').trim();
  const user = (env.DB_USER || '').trim();
  const password = (env.DB_PASSWORD || '').trim();
  const hostFields = [host, database, user, password];
  if (hostFields.every((value) => !value)) {
    return {};
  }

  if (hostFields.some((value) => !value)) {
    throw new Error(
      'Set DATABASE_URL or provide DB_HOST, DB_NAME, DB_USER, and DB_PASSWORD together',
    );
  }

  return {
    host,
    port: parseInteger(env.DB_PORT, 5432),
    database,
    user,
    password,
  };
}

function hasDatabaseConfig(config: PoolConfig): boolean {
  return Boolean(config.connectionString || config.host);
}
