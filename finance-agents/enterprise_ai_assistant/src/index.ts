import jwt from 'jsonwebtoken';

import { loadConfig } from './config.js';
import { buildCompanyDataContextPack } from './context/companyDataContextBuilder.js';
import { PostgresCompanyDataContextDataRepository } from './context/companyDataContextDataRepository.js';
import { PostgresCompanyDataContextPackRepository } from './context/companyDataContextPackRepository.js';
import { CompanyDataContextService } from './context/companyDataContextService.js';
import { ensureCompanyContextSecret } from './db/contextSecret.js';
import { createPersistencePool, createPool } from './db/pool.js';
import { ReadonlyQueryGateway } from './db/queryGateway.js';
import { PostgresArtifactRepository } from './artifacts/artifactRepository.js';
import { AnswerTrustService } from './answerTrust/trustGate.js';
import { PostgresSessionRepository } from './db/sessionRepository.js';
import { PostgresStorageObjectRepository } from './file-workbench/storageObjectRepository.js';
import { PostgresUploadedFileRepository } from './file-workbench/uploadedFileRepository.js';
import { createInternalServer } from './internalServer.js';
import type { InternalQueryGateway } from './internalServer.js';
import { logger } from './logger.js';
import { runReadinessChecks } from './readiness.js';
import { createReconDataAgentClient } from './capabilities/reconciliation/dataAgentClient.js';
import { createRuntime } from './runtime/runtimeFactory.js';
import {
  InMemoryRuntimeSessionStore,
  PostgresRuntimeSessionStore,
} from './runtime/sessionStore.js';
import { createServer } from './server.js';

const config = loadConfig();

async function main(): Promise<void> {
  const runtime = createRuntime(config);
  const queryPool = hasDatabaseConfig(config.database)
    ? createPool(config, { max: config.dbPoolMax })
    : null;
  // The trust gate runs its cross-check anchor queries on a dedicated small pool
  // so they can never starve the agent's own read-only queries (which share
  // queryPool via the internal /query endpoint).
  const trustQueryPool = hasDatabaseConfig(config.database)
    ? createPool(config, { max: config.trustGatePoolMax })
    : null;
  const persistencePool = hasDatabaseConfig(config.persistenceDatabase)
    ? createPersistencePool(config, { max: config.dbPoolMax })
    : null;
  const sessionRepository = persistencePool
    ? new PostgresSessionRepository(persistencePool)
    : null;
  const artifactRepository = persistencePool
    ? new PostgresArtifactRepository(persistencePool)
    : null;
  const uploadedFileRepository = persistencePool
    ? new PostgresUploadedFileRepository(persistencePool)
    : null;
  const storageObjectRepository = persistencePool
    ? new PostgresStorageObjectRepository(persistencePool)
    : null;
  const companyDataContextService = persistencePool
    ? new CompanyDataContextService({
        repository: new PostgresCompanyDataContextPackRepository(persistencePool),
        buildPack: async (companyId: string, options: { includeStats: boolean }) => {
          const dataRepository = new PostgresCompanyDataContextDataRepository(persistencePool);
          const snapshot = await dataRepository.loadSnapshot(companyId, {
            includeStats: options.includeStats,
          });
          return buildCompanyDataContextPack({ companyId, snapshot });
        },
      })
    : null;
  const queryGateway = queryPool
    ? new ReadonlyQueryGateway(queryPool, {
        statementTimeoutMs: config.dbStatementTimeoutMs,
        maxResultRows: config.maxResultRows,
        companyContextSecret: config.companyContextSecret,
      })
    : createDisabledQueryGateway();
  const trustQueryGateway = trustQueryPool
    ? new ReadonlyQueryGateway(trustQueryPool, {
        statementTimeoutMs: config.dbStatementTimeoutMs,
        maxResultRows: config.maxResultRows,
        companyContextSecret: config.companyContextSecret,
      })
    : null;
  // Same dedicated small pool + timeout the trust gate uses for its anchor
  // cross-check queries; enumeration facts are anchor-style aggregations too,
  // so they must not compete with the agent's own queries on queryGateway.
  const anchorTimeoutMs = Math.min(config.dbStatementTimeoutMs, 3000);
  const answerTrustService = trustQueryGateway
    ? new AnswerTrustService({
        queryGateway: trustQueryGateway,
        timeoutMs: anchorTimeoutMs,
      })
    : undefined;
  const reconciliationClient = createReconDataAgentClient({
    baseUrl: config.dataAgentBaseUrl,
    authTokenProvider: (companyId) => {
      const nowSeconds = Math.floor(Date.now() / 1000);
      return jwt.sign(
        {
          sub: `enterprise-ai:${companyId}`,
          username: 'enterprise-ai',
          role: 'system',
          company_id: companyId,
          department_id: null,
          iat: nowSeconds,
          exp: nowSeconds + 2 * 60 * 60,
        },
        config.jwtSecret,
        { algorithm: 'HS256' },
      );
    },
  });

  const sessionStore = sessionRepository
    ? new PostgresRuntimeSessionStore(sessionRepository, {
        internalUrl: config.internalUrl,
        companyDataContextService: companyDataContextService || undefined,
        queryGateway: trustQueryGateway || undefined,
        anchorTimeoutMs,
      })
    : new InMemoryRuntimeSessionStore();

  if (persistencePool && config.companyContextSecret) {
    await ensureCompanyContextSecret(persistencePool, config.companyContextSecret);
  }

  const browserApp = createServer({
    config,
    runtime,
    sessionStore,
    artifactRepository: artifactRepository || undefined,
    answerTrustService,
    uploadedFileRepository: uploadedFileRepository || undefined,
    storageObjectRepository: storageObjectRepository || undefined,
    // 答后枚举兜底复用 trust gate 同一只读查询网关与超时预算，避免另开连接池。
    queryGateway: trustQueryGateway || undefined,
    anchorTimeoutMs,
    getReadiness: () =>
      runReadinessChecks({
        config,
        persistencePool,
        queryPool,
      }),
    logger,
  });

  browserApp.listen(config.port, config.host, () => {
    logger.info(`browser-facing service listening on ${config.host}:${config.port}`);
  });

  const internalApp = createInternalServer({
    verifySessionToken: ({ sessionId, token }) => sessionStore.verifySessionToken(sessionId, token),
    queryGateway,
    fileWorkbench: {
      artifactRoot: config.artifactRoot,
      downloadTokenTtlHours: config.downloadTokenTtlHours,
      publicBaseUrl: config.publicBaseUrl,
    },
    artifactRepository: artifactRepository || undefined,
    reconciliation: reconciliationClient,
    logger,
  });

  internalApp.listen(config.internalPort, config.internalHost, () => {
    logger.info(`internal service listening on ${config.internalHost}:${config.internalPort}`);
  });
}

function hasDatabaseConfig(config: { connectionString?: string; host?: string }): boolean {
  return Boolean(config.connectionString || config.host);
}

function createDisabledQueryGateway(): InternalQueryGateway {
  return {
    async runReadonlyQuery() {
      throw new Error('Enterprise AI readonly query gateway is not configured');
    },
  };
}

main().catch((error) => {
  logger.error('enterprise_ai_assistant failed to start', {
    message: error instanceof Error ? error.message : String(error),
  });
  process.exit(1);
});
