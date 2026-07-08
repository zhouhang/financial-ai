import { randomUUID } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { mkdir, rm, stat } from 'node:fs/promises';
import { basename, join } from 'node:path';
import express from 'express';
import multer from 'multer';
import { z } from 'zod';

import type { ArtifactRepository } from './artifacts/artifactRepository.js';
import { appendEnumerationCorrection, applyAnswerPolicy } from './answerTrust/answerPolicy.js';
import { writeTrustArtifacts } from './answerTrust/artifactWriter.js';
import { DEFAULT_DIFF_POLICY } from './answerTrust/types.js';
import type { AnswerTrustService } from './answerTrust/trustGate.js';
import { classifyEnumerationIntent } from './answerTrust/enumerationIntent.js';
import { buildEnumerationFacts } from './answerTrust/factsPreamble.js';
import { findMissingDatasets } from './answerTrust/anchors/enumerationAnchor.js';
import { extractAnalysisScope } from './answerTrust/scopeExtractor.js';
import type { InternalQueryGateway } from './internalServer.js';
import {
  createDownloadToken,
  expiresAtFromNow,
  hashDownloadToken,
  isDownloadTokenActive,
} from './artifacts/downloadTokens.js';
import { requireAuth } from './auth.js';
import { selectCapability } from './capabilities/registry.js';
import { createReconciliationCapability } from './capabilities/reconciliation/runtime.js';
import { createStageEventController } from './events/stageMapper.js';
import { createNdjsonStreamWriter, setNdjsonHeaders } from './events/stream.js';
import type { Logger } from './logger.js';
import { logger as defaultLogger } from './logger.js';
import type { ReadinessReport } from './readiness.js';
import {
  buildPersistedFinalAnswer,
  classifyAssistantDeltaForFinalAnswer,
} from './presentation/finalAnswer.js';
import {
  materializeChatAttachments,
  type ChatAttachmentRef,
} from './file-workbench/attachmentService.js';
import type { StorageObjectRepository } from './file-workbench/storageObjectRepository.js';
import type { UploadedFileRepository } from './file-workbench/uploadedFileRepository.js';
import type { UploadedFileManifestEntry } from './file-workbench/types.js';
import { storeUploadedFile } from './file-workbench/uploadService.js';
import {
  InMemoryRuntimeSessionStore,
  type RuntimeSessionStore,
} from './runtime/sessionStore.js';
import type { AgentRuntime, RuntimeTraceEvent } from './runtime/types.js';

export interface BrowserServerConfig {
  jwtSecret: string;
  model?: string;
  workRoot?: string;
  internalUrl?: string;
  uploadMaxBytes?: number;
  publicBaseUrl?: string;
  downloadTokenTtlHours?: number;
  storageBackend?: string;
  localUploadRoot?: string;
  ossBucket?: string;
  ossEndpoint?: string;
  ossAccessKeyId?: string;
  ossAccessKeySecret?: string;
  ossPrefix?: string;
}

export interface BrowserServerDeps {
  config: BrowserServerConfig;
  runtime: AgentRuntime;
  sessionStore?: RuntimeSessionStore;
  artifactRepository?: ArtifactRepository;
  answerTrustService?: Pick<AnswerTrustService, 'evaluate'>;
  uploadedFileRepository?: UploadedFileRepository;
  storageObjectRepository?: StorageObjectRepository;
  getReadiness?: () => Promise<ReadinessReport>;
  logger?: Logger;
  // 答后枚举兜底复用 trust gate 同一只读查询网关与超时预算（见 index.ts），
  // 枚举事实查询本质上也是 anchor 式聚合，不应另开连接池或另定超时。
  queryGateway?: Pick<InternalQueryGateway, 'runReadonlyQuery'>;
  anchorTimeoutMs?: number;
}

const chatStreamSchema = z.object({
  chatSessionId: z.string().trim().min(1).max(128).optional(),
  message: z.string().trim().min(1).max(8_000),
  attachments: z.array(z.object({
    name: z.string().trim().max(255).optional(),
    path: z.string().trim().min(1).max(2_048),
    size: z.coerce.number().int().nonnegative().optional(),
  })).max(20).optional().default([]),
});

const listConversationsQuerySchema = z.object({
  limit: z.coerce.number().int().positive().max(100).optional().default(50),
  offset: z.coerce.number().int().min(0).optional().default(0),
});

const uploadFieldsSchema = z.object({
  chatSessionId: z.string().trim().min(1).max(128),
});

export function createServer(deps: BrowserServerDeps): express.Express {
  const app = express();
  const log = deps.logger || defaultLogger;
  const sessionStore: RuntimeSessionStore = deps.sessionStore || new InMemoryRuntimeSessionStore();

  app.use(express.json({ limit: '1mb' }));

  app.get('/health', (_req, res) => {
    res.json({
      success: true,
      service: 'enterprise_ai_assistant',
    });
  });

  // 临时下载链接：token 即凭证，无需登录（24h 过期 + 哈希存储）。
  app.get('/artifacts/download/:token', async (req, res) => {
    if (!deps.artifactRepository) {
      res.status(404).send('Not found');
      return;
    }
    try {
      const tokenHash = hashDownloadToken(req.params.token);
      const artifact = await deps.artifactRepository.getArtifactByDownloadTokenHash(tokenHash);
      if (
        !artifact ||
        !isDownloadTokenActive({
          expiresAt: artifact.tokenExpiresAt,
          revokedAt: artifact.tokenRevokedAt,
        })
      ) {
        res.status(410).send('Download link expired');
        return;
      }
      const fileStat = await stat(artifact.storageRef).catch(() => null);
      if (!fileStat || !fileStat.isFile()) {
        res.status(404).send('Not found');
        return;
      }
      res.setHeader('Content-Type', artifact.contentType || 'application/octet-stream');
      res.setHeader(
        'Content-Disposition',
        `attachment; filename*=UTF-8''${encodeURIComponent(
          artifact.originalFilename || basename(artifact.storageRef),
        )}`,
      );
      res.setHeader('Content-Length', String(fileStat.size));
      createReadStream(artifact.storageRef).pipe(res);
    } catch (error) {
      log.error('artifact download failed', {
        message: error instanceof Error ? error.message : String(error),
      });
      if (!res.headersSent) {
        res.status(500).send('Download failed');
      } else {
        res.end();
      }
    }
  });

  app.get('/ready', async (_req, res) => {
    if (!deps.getReadiness) {
      res.json({
        success: true,
        ready: true,
        checks: [],
      });
      return;
    }

    const report = await deps.getReadiness();
    res.status(report.ready ? 200 : 503).json({
      success: report.ready,
      ...report,
    });
  });

  app.get('/conversations', requireAuth(deps.config.jwtSecret), async (req, res) => {
    const user = req.user;
    if (!user) {
      res.status(401).json({
        success: false,
        error: '请先登录后再查看企业 AI 对话',
      });
      return;
    }

    const parsed = listConversationsQuerySchema.safeParse(req.query);
    if (!parsed.success || !sessionStore.listConversations) {
      res.status(400).json({
        success: false,
        error: '加载企业 AI 对话失败',
      });
      return;
    }

    const conversations = await sessionStore.listConversations({
      companyId: user.companyId,
      userId: user.userId,
      limit: parsed.data.limit,
      offset: parsed.data.offset,
    });
    res.json({ success: true, conversations });
  });

  app.get('/conversations/:sessionId', requireAuth(deps.config.jwtSecret), async (req, res) => {
    const user = req.user;
    if (!user) {
      res.status(401).json({
        success: false,
        error: '请先登录后再查看企业 AI 对话',
      });
      return;
    }

    if (!sessionStore.getConversation) {
      res.status(404).json({
        success: false,
        error: '企业 AI 对话不存在',
      });
      return;
    }

    const conversation = await sessionStore.getConversation({
      companyId: user.companyId,
      userId: user.userId,
      sessionId: req.params.sessionId,
    });
    if (!conversation) {
      res.status(404).json({
        success: false,
        error: '企业 AI 对话不存在',
      });
      return;
    }
    res.json({ success: true, conversation });
  });

  app.delete('/conversations/:sessionId', requireAuth(deps.config.jwtSecret), async (req, res) => {
    const user = req.user;
    if (!user) {
      res.status(401).json({
        success: false,
        error: '请先登录后再删除企业 AI 对话',
      });
      return;
    }

    const deleted = sessionStore.deleteConversation
      ? await sessionStore.deleteConversation({
          companyId: user.companyId,
          userId: user.userId,
          sessionId: req.params.sessionId,
        })
      : false;
    if (!deleted) {
      res.status(404).json({
        success: false,
        error: '企业 AI 对话不存在',
      });
      return;
    }
    res.json({ success: true });
  });

  // multer 临时文件放专用子目录，避免污染 workRoot 根（成功路径会 rename 走）。
  const uploadTmpDir = join(deps.config.workRoot || '/tmp/tally-enterprise-ai', 'uploads-tmp');
  const upload = multer({
    dest: uploadTmpDir,
    limits: { fileSize: deps.config.uploadMaxBytes || 20 * 1024 * 1024 },
  });

  app.post('/uploads', requireAuth(deps.config.jwtSecret), (req, res, next) => {
    void mkdir(uploadTmpDir, { recursive: true }).then(
      () => upload.single('file')(req, res, next),
      next,
    );
  }, async (req, res) => {
    const user = req.user;
    if (!user || !req.file) {
      res.status(400).json({ success: false, error: '请选择要上传的文件' });
      return;
    }
    const parsed = uploadFieldsSchema.safeParse(req.body);
    if (!parsed.success) {
      await rm(req.file.path, { force: true });
      res.status(400).json({ success: false, error: '请选择企业 AI 对话' });
      return;
    }
    try {
      const session = await sessionStore.getOrCreateSession({
        companyId: user.companyId,
        userId: user.userId,
        chatSessionId: parsed.data.chatSessionId,
        model: deps.config.model || 'deepseek-v4-pro',
        workRoot: deps.config.workRoot || '/tmp/tally-enterprise-ai',
      });
      // multer 的 originalname 是 latin1 字节流，中文文件名需按 UTF-8 还原。
      const originalFilename = Buffer.from(req.file.originalname, 'latin1').toString('utf-8');
      const file = await storeUploadedFile({
        workDir: session.workDir,
        tempPath: req.file.path,
        originalFilename,
        contentType: req.file.mimetype,
        sizeBytes: req.file.size,
      });
      res.json({ success: true, file });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      log.error('enterprise ai upload failed', { message });
      res.status(400).json({ success: false, error: message });
    }
  });

  app.post('/chat/stream', requireAuth(deps.config.jwtSecret), async (req, res) => {
    const parsed = chatStreamSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({
        success: false,
        error: '请输入要分析的问题',
      });
      return;
    }

    const user = req.user;
    if (!user) {
      res.status(401).json({
        success: false,
        error: '请先登录后再使用企业 AI 助手',
      });
      return;
    }

    const model = deps.config.model || 'deepseek-v4-pro';
    const chatSessionId = parsed.data.chatSessionId || randomUUID();
    const workRoot = deps.config.workRoot || '/tmp/tally-enterprise-ai';
    let stream: ReturnType<typeof createNdjsonStreamWriter> | null = null;
    let runId = '';

    try {
      const session = await sessionStore.getOrCreateSession({
        companyId: user.companyId,
        userId: user.userId,
        chatSessionId,
        model,
        workRoot,
      });
      const attachmentRefs = parsed.data.attachments.filter((attachment) => attachment.path);
      const materializedFiles = attachmentRefs.length
        ? await materializeChatAttachments({
            workDir: session.workDir,
            companyId: user.companyId,
            maxBytes: deps.config.uploadMaxBytes || 20 * 1024 * 1024,
            storage: {
              backend: deps.config.storageBackend || 'local',
              localUploadRoot: deps.config.localUploadRoot || '/app/finance-mcp/uploads',
              ossBucket: deps.config.ossBucket || '',
              ossEndpoint: deps.config.ossEndpoint || '',
              ossAccessKeyId: deps.config.ossAccessKeyId || '',
              ossAccessKeySecret: deps.config.ossAccessKeySecret || '',
              ossPrefix: deps.config.ossPrefix || '',
            },
            storageObjectRepository: deps.storageObjectRepository,
            attachments: attachmentRefs as ChatAttachmentRef[],
          })
        : [];
      if (attachmentRefs.length) {
        await Promise.all(materializedFiles.map((file) =>
          deps.uploadedFileRepository?.recordUploadedFile({
            sessionId: session.id,
            companyId: user.companyId,
            ownerUserId: user.userId,
            file,
          }),
        ));
      }
      // 仅当预期会走 resume（session 已有 providerSessionId）时才取历史，供 resume
      // 失败降级时重建 prompt 用（Fix 1）；必须在写入本轮用户消息之前取，避免把
      // 当轮问题自己算进历史。resume 成功时 SDK 自带记忆，这份历史不会被用到。
      const conversationHistory = session.providerSessionId
        ? await loadConversationHistoryForResumeFallback(sessionStore, session.id)
        : undefined;
      const userMessageId = await sessionStore.createMessage({
        sessionId: session.id,
        role: 'user',
        content: parsed.data.message,
        metadata: attachmentRefs.length ? { attachments: attachmentRefs } : undefined,
      });
      runId = await sessionStore.createRun({
        sessionId: session.id,
        userMessageId,
      });

      setNdjsonHeaders(res);
      const streamWriter = createNdjsonStreamWriter(res);
      stream = streamWriter;
      const stages = createStageEventController();
      let finalAnswer = '';
      let fullAssistantText = '';
      let liveTraceCounter = 0;

      const streamRuntimeTrace = (trace: RuntimeTraceEvent): void => {
        liveTraceCounter += 1;
        streamWriter.write({
          type: 'trace',
          trace_id: `live-${runId}-${liveTraceCounter}`,
          trace_type: trace.traceType,
          title: trace.title,
          detail: trace.detail || '',
          status: trace.status,
          tool_name: trace.toolName || '',
          run_id: runId,
          payload: trace.metadata,
        });
      };

      stream.stage({ stage: 'understanding', text: '正在理解业务问题' });

      const templateClarification = buildTemplateFillClarification({
        message: parsed.data.message,
        files: materializedFiles,
      });
      if (templateClarification) {
        stream.write({
          type: 'assistant_delta',
          text: `最终答案：${templateClarification}`,
          trust_status: 'unavailable',
          verification_status: 'not_required',
        });
        const answerId = await sessionStore.createMessage({
          sessionId: session.id,
          role: 'assistant',
          content: templateClarification,
          metadata: {
            message_type: 'final_answer',
            renderContext: 'enterprise_ai_final_answer',
            risk_level: 'low',
            trust_status: 'unavailable',
            verification_status: 'not_required',
            answer_policy: 'pass',
            execution_mode: 'template_fill_clarification',
          },
        });
        stream.stage({ stage: 'done', text: '分析完成' });
        await sessionStore.finishRun(runId, 'completed');
        stream.write({
          type: 'done',
          run_id: runId,
          answer_id: answerId,
          session_id: session.id,
          chat_session_id: session.chatSessionId,
        });
        res.end();
        return;
      }

      const now = new Date();
      const selectedCapability = selectCapability({
        capabilities: [createReconciliationCapability()],
        question: parsed.data.message,
        now,
      });
      if (selectedCapability) {
        stream.stage({ stage: 'planning', text: '正在进入对账能力' });
      }
      const executionMode = selectedCapability
        ? `capability:${selectedCapability.capability.key}`
        : 'agent';
      const internalUrl = deps.config.internalUrl || 'http://127.0.0.1:8201';
      const runtimeQuestion = selectedCapability
        ? selectedCapability.capability.buildPrompt({
            question: parsed.data.message,
            now,
            match: selectedCapability.match,
            session: {
              id: session.id,
              runId,
              companyId: user.companyId,
              userId: user.userId,
              internalUrl,
            },
          })
        : parsed.data.message;

      const prepared = await sessionStore.prepareSessionQuestion?.({
        session,
        question: runtimeQuestion,
      });

      for await (const event of deps.runtime.run({
        sessionId: session.id,
        runId,
        companyId: user.companyId,
        userId: user.userId,
        prompt: runtimeQuestion,
        model,
        providerSessionId: session.providerSessionId,
        conversationHistory,
        homeDir: session.homeDir,
        workDir: session.workDir,
        env: {
          ENTERPRISE_AI_INTERNAL_URL: internalUrl,
          ENTERPRISE_AI_SESSION_ID: session.id,
          ENTERPRISE_AI_RUN_ID: runId,
          ENTERPRISE_AI_SESSION_TOKEN: session.sessionToken,
        },
      })) {
        const stage = stages.next(event);
        if (stage) {
          stream.stage(stage);
        }

        if (event.type === 'assistant_delta' && event.text) {
          fullAssistantText += event.text;
          const classified = classifyAssistantDeltaForFinalAnswer(event.text);
          if (classified?.kind === 'answer') {
            finalAnswer += classified.text;
          } else if (classified?.kind === 'progress') {
            stream.write({ type: 'assistant_delta', text: `过程：${classified.text}` });
          }
        } else if (event.type === 'artifact' && event.artifact) {
          stream.write({
            type: 'artifact',
            artifact_type: event.artifact.type,
            text: event.artifact.preview,
            payload: event.artifact.metadata,
          });
        } else if (event.type === 'trace' && event.trace) {
          streamRuntimeTrace(event.trace);
        } else if (event.type === 'provider_session') {
          // Fix 2：不等 done——run 超时/失败时 done 永远不会出现，早写 DB
          // 才能让下一轮真正走上 resume，而不是每轮都重复失忆。
          if (event.providerSessionId) {
            await sessionStore.setProviderSessionId(session.id, event.providerSessionId);
          }
        } else if (event.type === 'done') {
          // 兜底：正常收尾路径仍然写一次（幂等），防止 provider_session 事件
          // 因运行时实现差异漏发。
          if (event.providerSessionId) {
            await sessionStore.setProviderSessionId(session.id, event.providerSessionId);
          }
        } else if (event.type === 'error') {
          throw new Error(event.error?.message || 'runtime failed');
        }
      }

      const candidateAnswer = buildPersistedFinalAnswer(fullAssistantText, finalAnswer);
      const fallbackRiskPlan = prepared?.riskPlan ?? {
        riskLevel: 'low' as const,
        topic: 'general' as const,
        defaultDateBasis: 'settlement' as const,
        analysisScope: {
          dateRange: null,
          dateBasis: 'settlement' as const,
          scopeConfidence: 'unbounded' as const,
          shopFilter: null,
          notes: ['未生成风险计划'],
        },
        requiredChecks: [],
        diffPolicy: DEFAULT_DIFF_POLICY,
        reasons: ['未生成风险计划'],
      };
      const trustReport = deps.answerTrustService
        ? await deps.answerTrustService.evaluate({
            companyId: user.companyId,
            question: parsed.data.message,
            candidateAnswer,
            companyDataContext: prepared?.companyDataContext?.pack ?? null,
            riskPlan: fallbackRiskPlan,
          })
        : null;

      if (trustReport) {
        try {
          await writeTrustArtifacts({
            workspace: {
              homeDir: session.homeDir,
              workDir: session.workDir,
              scriptsDir: join(session.workDir, 'scripts'),
              resultsDir: join(session.workDir, 'results'),
              tracesDir: join(session.workDir, 'traces'),
              inputsDir: join(session.workDir, 'inputs'),
              outputsDir: join(session.workDir, 'outputs'),
            },
            report: trustReport,
            artifactRepository: deps.artifactRepository,
            sessionId: session.id,
            runId,
          });
        } catch (artifactError) {
          log.error('write trust artifacts failed', {
            runId,
            message: artifactError instanceof Error ? artifactError.message : String(artifactError),
          });
        }
      }
      const persistedAnswer = applyAnswerPolicy(candidateAnswer, trustReport);

      // 答后确定性兜底：排名/汇总类问题如果模型的回答遗漏了本时间窗内实际有数据的
      // 数据集，直接用已查得的枚举事实追加确定性更正块，而不是重新生成一次答案
      // （更快、更准，也避免流式输出后再整体替换的糟糕体验）。任何失败都吞掉，
      // 绝不影响本轮问答主流程。
      let finalPersistedAnswer = persistedAnswer;
      if (deps.queryGateway && classifyEnumerationIntent(parsed.data.message).isEnumeration) {
        try {
          const scope = extractAnalysisScope({ question: parsed.data.message, companyDataContext: null });
          const facts = await buildEnumerationFacts({
            companyId: user.companyId,
            dateRange: scope.dateRange,
            queryGateway: deps.queryGateway,
            timeoutMs: deps.anchorTimeoutMs ?? 8000,
          });
          if (facts) {
            const missing = findMissingDatasets({ answer: candidateAnswer, facts });
            if (missing.length > 0) {
              finalPersistedAnswer = appendEnumerationCorrection(finalPersistedAnswer, missing);
              log.info('enumeration correction applied', { runId, missing: missing.length });
            }
          }
        } catch (enumError) {
          log.error('enumeration guard failed', {
            runId,
            message: enumError instanceof Error ? enumError.message : String(enumError),
          });
        }
      }

      // 产物卡片不依赖 agent 文本：运行结束后列出本 run 注册的 file 产物，
      // 为每个补发新下载 token，推流 artifact 事件并持久化到消息 metadata。
      const artifactPayloads: Array<Record<string, unknown>> = [];
      if (deps.artifactRepository) {
        try {
          const fileArtifacts = await deps.artifactRepository.listFileArtifactsByRun(runId);
          for (const artifact of fileArtifacts) {
            const downloadToken = createDownloadToken();
            const expiresAt = expiresAtFromNow(deps.config.downloadTokenTtlHours || 24);
            await deps.artifactRepository.createDownloadToken({
              artifactId: artifact.id,
              tokenHash: hashDownloadToken(downloadToken),
              expiresAt,
            });
            const payload = {
              filename: artifact.originalFilename,
              content_type: artifact.contentType,
              size_bytes: artifact.sizeBytes,
              download_url: `${deps.config.publicBaseUrl || '/api/enterprise-ai'}/artifacts/download/${downloadToken}`,
              expires_at: expiresAt,
            };
            artifactPayloads.push(payload);
            stream.write({ type: 'artifact', artifact_type: 'file', payload });
          }
        } catch (artifactError) {
          // 产物列取失败不吞掉主回答，只记日志。
          log.error('list run artifacts failed', {
            runId,
            message: artifactError instanceof Error ? artifactError.message : String(artifactError),
          });
        }
      }

      stream.write({
        type: 'assistant_delta',
        text: `最终答案：${finalPersistedAnswer}`,
        trust_status: trustReport?.status,
        verification_status: trustReport?.verificationStatus,
      });

      const answerId = await sessionStore.createMessage({
        sessionId: session.id,
        role: 'assistant',
        content: finalPersistedAnswer,
        metadata: {
          message_type: 'final_answer',
          renderContext: 'enterprise_ai_final_answer',
          risk_level: trustReport?.riskPlan.riskLevel ?? fallbackRiskPlan.riskLevel,
          trust_status: trustReport?.status ?? 'unavailable',
          verification_status: trustReport?.verificationStatus ?? 'unavailable',
          answer_policy: trustReport?.answerPolicy ?? 'pass',
          execution_mode: executionMode,
          ...(artifactPayloads.length ? { artifacts: artifactPayloads } : {}),
        },
      });
      stream.stage({ stage: 'done', text: '分析完成' });
      await sessionStore.finishRun(runId, 'completed');
      stream.write({
        type: 'done',
        run_id: runId,
        answer_id: answerId,
        session_id: session.id,
        chat_session_id: session.chatSessionId,
      });
      res.end();
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : String(error);
      log.error('chat stream failed', {
        runId: runId || undefined,
        headersSent: res.headersSent,
        message: errorMessage,
      });
      if (runId) {
        await sessionStore.finishRun(runId, 'failed', {
          code: 'runtime_failed',
          message: errorMessage,
        });
      }

      if (!res.headersSent) {
        res.status(500).json({
          success: false,
          error: '企业 AI 助手暂时不可用，请稍后重试',
        });
        return;
      }

      stream?.write({
        type: 'error',
        code: 'runtime_failed',
        message: '企业 AI 助手执行失败，请稍后重试；历史对话和已完成结果不会丢失',
      });
      res.end();
    }
  });

  return app;
}

const RESUME_HISTORY_MESSAGE_LIMIT = 8;
const RESUME_HISTORY_CONTENT_MAX_CHARS = 2000;

export async function loadConversationHistoryForResumeFallback(
  sessionStore: RuntimeSessionStore,
  sessionId: string,
): Promise<Array<{ role: 'user' | 'assistant'; content: string }> | undefined> {
  if (!sessionStore.listRecentMessages) {
    return undefined;
  }
  const rows = await sessionStore.listRecentMessages({
    sessionId,
    limit: RESUME_HISTORY_MESSAGE_LIMIT,
  });
  const history = rows
    .filter((row): row is { role: 'user' | 'assistant'; content: string } =>
      row.role === 'user' || row.role === 'assistant')
    .map((row) => ({
      role: row.role,
      content: truncateHistoryContent(row.content),
    }));
  return history.length > 0 ? history : undefined;
}

function truncateHistoryContent(content: string): string {
  if (content.length <= RESUME_HISTORY_CONTENT_MAX_CHARS) {
    return content;
  }
  return `${content.slice(0, RESUME_HISTORY_CONTENT_MAX_CHARS)}...`;
}

export function buildTemplateFillClarification(input: {
  message: string;
  files: UploadedFileManifestEntry[];
}): string | null {
  if (!looksLikeTemplateFillRequest(input.message)) {
    return null;
  }
  if (input.files.length !== 1) {
    return null;
  }
  const [file] = input.files;
  const isTemplateFile =
    file.roleHint === 'template' ||
    file.originalFilename.includes('模板') ||
    file.originalFilename.toLowerCase().includes('template');
  if (!isTemplateFile || hasExplicitFillScope(input.message)) {
    return null;
  }

  return [
    `我已收到「${file.originalFilename}」，但当前问题还缺少生成账单必须确认的范围。`,
    '请补充要填充的账期/时间范围，例如“2026年6月”或“2026-06-01 到 2026-06-30”；同时说明使用当前公司已接入数据，还是继续以上传文件里的订单、账单、成本等数据为准。',
    '确认后我再按模板生成可下载 Excel，避免把错误期间或不完整数据写进模板。',
  ].join('\n\n');
}

function looksLikeTemplateFillRequest(message: string): boolean {
  const normalized = message.trim();
  return (
    /(模板|文件模板|账单模板)/.test(normalized) &&
    /(填充|填进去|填入|整理|生成|按照)/.test(normalized)
  );
}

function hasExplicitFillScope(message: string): boolean {
  const normalized = message.trim();
  return [
    /\d{4}\s*[-/.年]\s*\d{1,2}/,
    /\d{1,2}\s*月/,
    /\d{1,2}\s*[-/]\s*\d{1,2}/,
    /(今天|昨天|昨日|前天|本月|上月|这个月|上个月|本周|上周|今年|去年)/,
    /(近|最近)\s*\d+\s*天/,
    /(这些上传文件|上传文件里|上传的.*(订单|账单|明细|数据)|当前公司已接入数据|已接入数据)/,
  ].some((pattern) => pattern.test(normalized));
}
