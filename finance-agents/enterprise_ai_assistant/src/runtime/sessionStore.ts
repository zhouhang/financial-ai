import { createHash, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto';

import path from 'node:path';

import type { SessionRepository } from '../db/sessionRepository.js';
import type {
  EnterpriseAiConversationDetail,
  EnterpriseAiConversationSummary,
} from '../db/sessionRepository.js';
import type { CompanyDataContextService } from '../context/companyDataContextService.js';
import type { CompanyDataContextResolved } from '../context/companyDataContextTypes.js';
import { classifyQuestionRisk } from '../answerTrust/riskClassifier.js';
import type { AnswerRiskPlan } from '../answerTrust/types.js';
import { classifyEnumerationIntent } from '../answerTrust/enumerationIntent.js';
import { buildEnumerationFacts, renderEnumerationFactsMarkdown } from '../answerTrust/factsPreamble.js';
import { extractAnalysisScope } from '../answerTrust/scopeExtractor.js';
import type { InternalQueryGateway } from '../internalServer.js';
import { writeSessionContext } from '../sessions/contextWriter.js';
import { ensureWorkspace, type SessionWorkspace } from '../sessions/workspace.js';

export async function buildEnumerationPreamble(input: {
  companyId: string;
  question: string;
  queryGateway: Pick<InternalQueryGateway, 'runReadonlyQuery'>;
  timeoutMs: number;
}): Promise<string | null> {
  try {
    const intent = classifyEnumerationIntent(input.question);
    if (!intent.isEnumeration) return null;
    const scope = extractAnalysisScope({ question: input.question, companyDataContext: null });
    const facts = await buildEnumerationFacts({
      companyId: input.companyId,
      dateRange: scope.dateRange,
      queryGateway: input.queryGateway,
      timeoutMs: input.timeoutMs,
    });
    if (!facts || facts.datasets.length === 0) return null;
    return renderEnumerationFactsMarkdown(facts);
  } catch {
    return null;
  }
}

export interface RuntimeSessionRecord {
  id: string;
  companyId: string;
  userId: string;
  chatSessionId: string;
  model: string;
  providerSessionId?: string;
  homeDir: string;
  workDir: string;
  sessionToken: string;
  sessionTokenHash: string;
}

export interface RuntimeRunRecord {
  id: string;
  sessionId: string;
  userMessageId: string;
  status: 'running' | 'completed' | 'failed';
  stage?: string;
  error?: { code: string; message: string };
}

export interface PreparedSessionQuestion {
  companyDataContext: CompanyDataContextResolved | null;
  riskPlan: AnswerRiskPlan;
}

export interface RuntimeSessionStore {
  getOrCreateSession(input: {
    companyId: string;
    userId: string;
    chatSessionId: string;
    model: string;
    workRoot: string;
  }): Promise<RuntimeSessionRecord>;
  verifySessionToken(
    sessionId: string,
    token: string,
  ): Promise<{ id: string; companyId: string; workDir: string } | null>;
  createMessage(input: {
    sessionId: string;
    role: 'user' | 'assistant' | 'system';
    content: string;
    metadata?: Record<string, unknown>;
  }): Promise<string>;
  createRun(input: { sessionId: string; userMessageId: string }): Promise<string>;
  finishRun(
    runId: string,
    status: 'completed' | 'failed',
    error?: { code: string; message: string },
  ): Promise<void>;
  updateRunStage?(runId: string, stage: string): Promise<void>;
  setProviderSessionId(sessionId: string, providerSessionId: string): Promise<void>;
  // 可选：resume 降级注入历史(Fix 1)依赖它，取最近 N 条消息按时间正序返回。
  // 未实现该方法的 session store（例如部分测试里的最小 fake）等价于“无历史可注入”。
  listRecentMessages?(input: {
    sessionId: string;
    limit: number;
  }): Promise<Array<{ role: 'user' | 'assistant' | 'system'; content: string }>>;
  prepareSessionQuestion?(input: {
    session: RuntimeSessionRecord;
    question: string;
  }): Promise<PreparedSessionQuestion | void>;
  listConversations?(input: {
    companyId: string;
    userId: string;
    limit: number;
    offset: number;
  }): Promise<EnterpriseAiConversationSummary[]>;
  getConversation?(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<EnterpriseAiConversationDetail | null>;
  deleteConversation?(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<boolean>;
}

export class InMemoryRuntimeSessionStore implements RuntimeSessionStore {
  private readonly sessionsByKey = new Map<string, RuntimeSessionRecord>();
  private readonly sessionsById = new Map<string, RuntimeSessionRecord>();
  private readonly runsById = new Map<string, RuntimeRunRecord>();
  private readonly messagesBySessionId = new Map<string, EnterpriseAiConversationDetail['messages']>();

  async getOrCreateSession(input: {
    companyId: string;
    userId: string;
    chatSessionId: string;
    model: string;
    workRoot: string;
  }): Promise<RuntimeSessionRecord> {
    const key = `${input.companyId}:${input.userId}:${input.chatSessionId}`;
    const existing = this.sessionsByKey.get(key);
    if (existing) {
      return existing;
    }

    const sessionId = randomUUID();
    const sessionToken = randomBytes(32).toString('hex');
    const root = path.join(input.workRoot, input.companyId, sessionId);
    const session: RuntimeSessionRecord = {
      id: sessionId,
      companyId: input.companyId,
      userId: input.userId,
      chatSessionId: input.chatSessionId,
      model: input.model,
      homeDir: path.join(root, 'home'),
      workDir: path.join(root, 'work'),
      sessionToken,
      sessionTokenHash: hashSessionToken(sessionToken),
    };

    this.sessionsByKey.set(key, session);
    this.sessionsById.set(sessionId, session);
    this.messagesBySessionId.set(sessionId, []);
    await ensureRuntimeWorkspace(session);
    return session;
  }

  async verifySessionToken(
    sessionId: string,
    token: string,
  ): Promise<{ id: string; companyId: string; workDir: string } | null> {
    const session = this.sessionsById.get(sessionId);
    if (!session || !safeEqual(session.sessionTokenHash, hashSessionToken(token))) {
      return null;
    }
    return {
      id: session.id,
      companyId: session.companyId,
      workDir: session.workDir,
    };
  }

  async createMessage(input: {
    sessionId: string;
    role: 'user' | 'assistant' | 'system';
    content: string;
    metadata?: Record<string, unknown>;
  }): Promise<string> {
    const messageId = randomUUID();
    const messages = this.messagesBySessionId.get(input.sessionId) || [];
    messages.push({
      id: messageId,
      role: input.role,
      content: input.content,
      metadata: input.metadata || {},
      created_at: new Date().toISOString(),
    });
    this.messagesBySessionId.set(input.sessionId, messages);
    return messageId;
  }

  async createRun(input: { sessionId: string; userMessageId: string }): Promise<string> {
    const id = randomUUID();
    this.runsById.set(id, {
      id,
      sessionId: input.sessionId,
      userMessageId: input.userMessageId,
      status: 'running',
    });
    return id;
  }

  async finishRun(
    runId: string,
    status: 'completed' | 'failed',
    error?: { code: string; message: string },
  ): Promise<void> {
    const existing = this.runsById.get(runId);
    if (!existing) {
      return;
    }
    this.runsById.set(runId, {
      ...existing,
      status,
      error,
    });
  }

  async updateRunStage(runId: string, stage: string): Promise<void> {
    const existing = this.runsById.get(runId);
    if (!existing) {
      return;
    }
    this.runsById.set(runId, {
      ...existing,
      stage,
    });
  }

  async setProviderSessionId(sessionId: string, providerSessionId: string): Promise<void> {
    const session = this.sessionsById.get(sessionId);
    if (!session) {
      return;
    }
    session.providerSessionId = providerSessionId;
  }

  async listRecentMessages(input: {
    sessionId: string;
    limit: number;
  }): Promise<Array<{ role: 'user' | 'assistant' | 'system'; content: string }>> {
    const messages = this.messagesBySessionId.get(input.sessionId) || [];
    return messages.slice(-input.limit).map((message) => ({
      role: message.role,
      content: message.content,
    }));
  }

  async prepareSessionQuestion(input: {
    session: RuntimeSessionRecord;
    question: string;
  }): Promise<PreparedSessionQuestion> {
    const riskPlan = classifyQuestionRisk({
      question: input.question,
      companyDataContext: null,
    });
    await writeSessionContext({
      workspace: workspaceFromSession(input.session.homeDir, input.session.workDir),
      question: input.question,
      riskPlan,
    });
    return { companyDataContext: null, riskPlan };
  }

  async listConversations(input: {
    companyId: string;
    userId: string;
    limit: number;
    offset: number;
  }): Promise<EnterpriseAiConversationSummary[]> {
    return Array.from(this.sessionsById.values())
      .filter((session) => session.companyId === input.companyId && session.userId === input.userId)
      .slice(input.offset, input.offset + input.limit)
      .map((session) => ({
        id: session.id,
        chat_session_id: session.chatSessionId,
        title: this.messagesBySessionId.get(session.id)?.find((message) => message.role === 'user')?.content || '新对话',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        status: 'active',
      }));
  }

  async getConversation(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<EnterpriseAiConversationDetail | null> {
    const session = this.sessionsById.get(input.sessionId);
    if (!session || session.companyId !== input.companyId || session.userId !== input.userId) {
      return null;
    }
    const messages = this.messagesBySessionId.get(session.id) || [];
    const now = new Date().toISOString();
    return {
      id: session.id,
      chat_session_id: session.chatSessionId,
      title: messages.find((message) => message.role === 'user')?.content || '新对话',
      created_at: now,
      updated_at: now,
      status: 'active',
      messages,
    };
  }

  async deleteConversation(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<boolean> {
    const session = this.sessionsById.get(input.sessionId);
    if (!session || session.companyId !== input.companyId || session.userId !== input.userId) {
      return false;
    }
    this.sessionsById.delete(input.sessionId);
    this.messagesBySessionId.delete(input.sessionId);
    return true;
  }
}

export class PostgresRuntimeSessionStore implements RuntimeSessionStore {
  constructor(
    private readonly repository: SessionRepository,
    private readonly options: {
      internalUrl?: string;
      companyDataContextService?: CompanyDataContextService;
      queryGateway?: Pick<InternalQueryGateway, 'runReadonlyQuery'>;
      anchorTimeoutMs?: number;
    } = {},
  ) {}

  async getOrCreateSession(input: {
    companyId: string;
    userId: string;
    chatSessionId: string;
    model: string;
    workRoot: string;
  }): Promise<RuntimeSessionRecord> {
    const workspace = buildStableWorkspace(input);
    const persisted = await this.repository.getOrCreateSession({
      companyId: input.companyId,
      userId: input.userId,
      chatSessionId: input.chatSessionId,
      model: input.model,
      homeDir: workspace.homeDir,
      workDir: workspace.workDir,
    });
    const sessionToken = randomBytes(32).toString('hex');
    const sessionTokenHash = hashSessionToken(sessionToken);

    await ensureWorkspace(workspaceFromSession(persisted.homeDir, persisted.workDir));
    await this.repository.setSessionSecretHash(persisted.id, sessionTokenHash);

    return {
      id: persisted.id,
      companyId: persisted.companyId,
      userId: persisted.userId || input.userId,
      chatSessionId: persisted.chatSessionId,
      model: persisted.model,
      providerSessionId: persisted.providerSessionId || undefined,
      homeDir: persisted.homeDir,
      workDir: persisted.workDir,
      sessionToken,
      sessionTokenHash,
    };
  }

  async verifySessionToken(
    sessionId: string,
    token: string,
  ): Promise<{ id: string; companyId: string; workDir: string } | null> {
    const session = await this.repository.getSessionForInternalToken(sessionId);
    if (!session || !safeEqual(session.sessionSecretHash, hashSessionToken(token))) {
      return null;
    }
    return {
      id: session.id,
      companyId: session.companyId,
      workDir: session.workDir,
    };
  }

  async createMessage(input: {
    sessionId: string;
    role: 'user' | 'assistant' | 'system';
    content: string;
    metadata?: Record<string, unknown>;
  }): Promise<string> {
    return this.repository.createMessage(input);
  }

  async createRun(input: { sessionId: string; userMessageId: string }): Promise<string> {
    return this.repository.createRun(input);
  }

  async finishRun(
    runId: string,
    status: 'completed' | 'failed',
    error?: { code: string; message: string },
  ): Promise<void> {
    await this.repository.finishRun(runId, status, error);
  }

  async updateRunStage(runId: string, stage: string): Promise<void> {
    await this.repository.updateRunStage(runId, stage);
  }

  async setProviderSessionId(sessionId: string, providerSessionId: string): Promise<void> {
    await this.repository.setProviderSessionId(sessionId, providerSessionId);
  }

  async listRecentMessages(input: {
    sessionId: string;
    limit: number;
  }): Promise<Array<{ role: 'user' | 'assistant' | 'system'; content: string }>> {
    return this.repository.listRecentMessages(input);
  }

  async prepareSessionQuestion(input: {
    session: RuntimeSessionRecord;
    question: string;
  }): Promise<PreparedSessionQuestion> {
    const companyDataContext = this.options.companyDataContextService
      ? await this.options.companyDataContextService.resolve(input.session.companyId)
      : null;
    const riskPlan = classifyQuestionRisk({
      question: input.question,
      companyDataContext: companyDataContext?.pack ?? null,
    });

    const enumerationFactsMarkdown = this.options.queryGateway
      ? await buildEnumerationPreamble({
          companyId: input.session.companyId,
          question: input.question,
          queryGateway: this.options.queryGateway,
          timeoutMs: this.options.anchorTimeoutMs ?? 8000,
        })
      : null;

    await writeSessionContext({
      workspace: workspaceFromSession(input.session.homeDir, input.session.workDir),
      question: input.question,
      internalUrl: this.options.internalUrl,
      companyDataContext: companyDataContext
        ? { markdown: companyDataContext.markdown, json: companyDataContext.pack }
        : undefined,
      riskPlan,
      enumerationFactsMarkdown,
    });
    return { companyDataContext, riskPlan };
  }

  async listConversations(input: {
    companyId: string;
    userId: string;
    limit: number;
    offset: number;
  }): Promise<EnterpriseAiConversationSummary[]> {
    return this.repository.listConversations(input);
  }

  async getConversation(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<EnterpriseAiConversationDetail | null> {
    return this.repository.getConversation(input);
  }

  async deleteConversation(input: {
    companyId: string;
    userId: string;
    sessionId: string;
  }): Promise<boolean> {
    return this.repository.deleteConversation(input);
  }
}

export async function ensureRuntimeWorkspace(session: Pick<RuntimeSessionRecord, 'homeDir' | 'workDir'>): Promise<void> {
  await ensureWorkspace(workspaceFromSession(session.homeDir, session.workDir));
}

export function hashSessionToken(token: string): string {
  return createHash('sha256').update(token).digest('hex');
}

function safeEqual(left: string, right: string): boolean {
  const leftBuffer = Buffer.from(left);
  const rightBuffer = Buffer.from(right);
  return leftBuffer.length === rightBuffer.length && timingSafeEqual(leftBuffer, rightBuffer);
}

function buildStableWorkspace(input: {
  workRoot: string;
  companyId: string;
  chatSessionId: string;
}): SessionWorkspace {
  const stableSegment = createHash('sha256').update(input.chatSessionId).digest('hex').slice(0, 24);
  const root = path.join(input.workRoot, input.companyId, `chat-${stableSegment}`);
  const workDir = path.join(root, 'work');
  return {
    homeDir: path.join(root, 'home'),
    workDir,
    scriptsDir: path.join(workDir, 'scripts'),
    resultsDir: path.join(workDir, 'results'),
    tracesDir: path.join(workDir, 'traces'),
    inputsDir: path.join(workDir, 'inputs'),
    outputsDir: path.join(workDir, 'outputs'),
  };
}

function workspaceFromSession(homeDir: string, workDir: string): SessionWorkspace {
  return {
    homeDir,
    workDir,
    scriptsDir: path.join(workDir, 'scripts'),
    resultsDir: path.join(workDir, 'results'),
    tracesDir: path.join(workDir, 'traces'),
    inputsDir: path.join(workDir, 'inputs'),
    outputsDir: path.join(workDir, 'outputs'),
  };
}
