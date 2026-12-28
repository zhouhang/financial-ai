import { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  Bot,
  CheckCircle2,
  CircleStop,
  Loader2,
  MessageSquareText,
  Pause,
  Play,
  Send,
  Sparkles,
  UserRound,
  Wifi,
  WifiOff,
  X,
} from 'lucide-react';

import {
  BrowserAuthoringCreateTimeoutError,
  cancelBrowserAuthoringSession,
  confirmBrowserAuthoringResult,
  createBrowserAuthoringSession,
  publishBrowserAuthoringTemplate,
  startBrowserAuthoringReplay,
} from './api';
import { BrowserAuthoringViewport } from './BrowserAuthoringViewport';
import type { CreateBrowserAuthoringSessionResponse } from './types';
import { useBrowserAuthoringSession } from './useBrowserAuthoringSession';

interface BrowserTemplateAuthoringWorkspaceProps {
  authToken: string;
  onClose: () => void;
  initialGoal?: string;
  mode?: 'create' | 'regenerate';
  templateKey?: string;
  baseTemplateVersion?: number;
  browserProfileReference?: string;
}

type AuthoringWorkflowState =
  | 'generating'
  | 'validating'
  | 'automation_failed'
  | 'validation_failed'
  | 'ready_to_publish'
  | 'publishing'
  | 'published';

const TERMINAL_SESSION_STATUSES = new Set(['completed', 'cancelled', 'failed', 'published']);

interface DraftBusinessSummary {
  title: string;
  summary: string;
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? value as Record<string, unknown> : {};
}

function stringValue(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

function stableJsonValue(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stableJsonValue);
  if (!value || typeof value !== 'object') return value;
  return Object.keys(value as Record<string, unknown>)
    .sort()
    .reduce<Record<string, unknown>>((result, key) => {
      result[key] = stableJsonValue((value as Record<string, unknown>)[key]);
      return result;
    }, {});
}

function stableStringify(value: unknown): string {
  return JSON.stringify(stableJsonValue(value));
}

function extractDraftBusinessSummary(response: Record<string, unknown>, fallbackTitle: string): DraftBusinessSummary {
  const draft = record(response.draft);
  const playbookBody = record(draft.playbook_body);
  const generationSummary = record(draft.generation_summary || response.generation_summary);
  return {
    title: stringValue(playbookBody.title) || fallbackTitle || '新浏览器模板',
    summary: stringValue(generationSummary.summary) || '已根据业务目标生成模板并完成自动验证',
  };
}

function statusLabel(status: string): string {
  if (status === 'clarifying') return '理解需求';
  if (status === 'connecting_agent') return '连接 Agent';
  if (status === 'exploring') return '制作中';
  if (status === 'waiting_agent') return '等待 Agent';
  if (status === 'running') return '制作中';
  if (status === 'paused') return '已暂停';
  if (status === 'human_control') return '人工验证';
  if (status === 'completed') return '已完成';
  if (status === 'cancelled') return '已取消';
  if (status === 'failed') return '失败';
  if (status === 'result_review' || status === 'draft_ready') return '正在生成模板';
  if (status === 'validating') return '正在验证';
  if (status === 'validation_failed') return '验证未通过';
  if (status === 'ready_to_publish') return '可发布';
  if (status === 'published') return '已发布';
  return status || '准备中';
}

function connectionLabel(status: string): string {
  if (status === 'connected') return '实时连接';
  if (status === 'reconnecting') return '正在重连';
  if (status === 'connecting') return '正在连接';
  if (status === 'closed') return '连接关闭';
  return '尚未连接';
}

export function BrowserTemplateAuthoringWorkspace({
  authToken,
  onClose,
  initialGoal = '',
  mode = 'create',
  templateKey = '',
  baseTemplateVersion,
  browserProfileReference = '',
}: BrowserTemplateAuthoringWorkspaceProps) {
  const [goal, setGoal] = useState(initialGoal);
  const [created, setCreated] = useState<CreateBrowserAuthoringSessionResponse | null>(null);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState('');
  const [message, setMessage] = useState('');
  const [sending, setSending] = useState(false);
  const [actionError, setActionError] = useState('');
  const [workflowState, setWorkflowState] = useState<AuthoringWorkflowState>('generating');
  const [draftSummary, setDraftSummary] = useState<DraftBusinessSummary | null>(null);
  const [publishedTemplate, setPublishedTemplate] = useState<Record<string, unknown> | null>(null);
  const [automationPump, setAutomationPump] = useState(0);
  const [closing, setClosing] = useState(false);
  const conversationEndRef = useRef<HTMLDivElement | null>(null);
  const messageInputRef = useRef<HTMLTextAreaElement | null>(null);
  const publishedDoneRef = useRef<HTMLButtonElement | null>(null);
  const attemptedCandidatesRef = useRef(new Set<string>());
  const latestCandidateRef = useRef<{ key: string; candidate: Record<string, unknown> } | null>(null);
  const automationBusyRef = useRef(false);
  const automationGenerationRef = useRef(0);
  const closingRef = useRef(false);
  const creationPromiseRef = useRef<Promise<CreateBrowserAuthoringSessionResponse> | null>(null);

  const authoring = useBrowserAuthoringSession(
    authToken,
    created?.session || null,
    created?.stream_token || '',
  );

  useEffect(() => {
    conversationEndRef.current?.scrollIntoView?.({ block: 'end' });
  }, [authoring.messages]);

  useEffect(() => {
    if (publishedTemplate) publishedDoneRef.current?.focus();
  }, [publishedTemplate]);

  useEffect(() => {
    const status = authoring.session?.status || '';
    setWorkflowState((current) => {
      if (current === 'publishing' || current === 'published') return current;
      if (['connecting_agent', 'exploring', 'paused', 'human_control', 'result_review'].includes(status)) {
        return 'generating';
      }
      if (status === 'ready_to_publish' && authoring.hydrationStatus === 'ready') {
        return 'ready_to_publish';
      }
      if (status === 'validation_failed' || status === 'failed') return 'validation_failed';
      if (status === 'validating') return 'validating';
      if (
        status === 'draft_ready'
        && [...authoring.validations].reverse().find((item) => item.validation_type === 'replay')?.status === 'failed'
      ) {
        return 'validation_failed';
      }
      return current;
    });
  }, [authoring.hydrationStatus, authoring.session?.status, authoring.validations]);

  useEffect(() => {
    const sessionId = created?.session.id;
    const candidate = authoring.resultCandidate;
    if (!sessionId || !candidate) return;
    const candidateKey = [
      sessionId,
      authoring.resultCandidateInstructionRevision,
      stableStringify(candidate),
    ].join(':');
    if (latestCandidateRef.current?.key !== candidateKey) {
      latestCandidateRef.current = { key: candidateKey, candidate };
      automationGenerationRef.current += 1;
    }
    if (authoring.hydrationStatus !== 'ready') return;
    if (authoring.session?.status !== 'result_review') return;
    if (automationBusyRef.current) return;
    if (attemptedCandidatesRef.current.has(candidateKey)) return;
    attemptedCandidatesRef.current.add(candidateKey);
    automationBusyRef.current = true;
    const automationGeneration = automationGenerationRef.current;

    const automate = async () => {
      setWorkflowState('generating');
      setActionError('');
      try {
        const response = await confirmBrowserAuthoringResult(authToken, sessionId, candidate);
        if (
          automationGenerationRef.current !== automationGeneration
          || latestCandidateRef.current?.key !== candidateKey
        ) return;
        setDraftSummary(extractDraftBusinessSummary(response, created.session.natural_language_goal));
        setWorkflowState('validating');
        await startBrowserAuthoringReplay(authToken, sessionId);
      } catch {
        if (
          automationGenerationRef.current === automationGeneration
          && latestCandidateRef.current?.key === candidateKey
        ) {
          setActionError('');
          setWorkflowState('automation_failed');
        }
      } finally {
        automationBusyRef.current = false;
        setAutomationPump((current) => current + 1);
      }
    };
    void automate();
  }, [
    authToken,
    authoring.hydrationStatus,
    authoring.resultCandidate,
    authoring.resultCandidateInstructionRevision,
    authoring.session?.status,
    authoring.validations,
    automationPump,
    created,
  ]);

  const retryAutomation = () => {
    const candidateKey = latestCandidateRef.current?.key;
    if (!candidateKey || automationBusyRef.current) return;
    attemptedCandidatesRef.current.delete(candidateKey);
    setActionError('');
    setWorkflowState('generating');
    setAutomationPump((current) => current + 1);
  };

  const start = async () => {
    const normalizedGoal = goal.trim();
    if (!normalizedGoal || creating) return;
    setCreating(true);
    setCreateError('');
    const creationPromise = createBrowserAuthoringSession(authToken, normalizedGoal, {
      mode, templateKey, baseTemplateVersion, browserProfileReference,
    });
    creationPromiseRef.current = creationPromise;
    try {
      setCreated(await creationPromise);
    } catch (error) {
      setCreateError(error instanceof BrowserAuthoringCreateTimeoutError
        ? error.message
        : '浏览器模板制作会话创建失败，请重试');
    } finally {
      if (creationPromiseRef.current === creationPromise) creationPromiseRef.current = null;
      setCreating(false);
    }
  };

  const sendMessage = async () => {
    const normalizedMessage = message.trim();
    if (!normalizedMessage || sending) return;
    setMessage('');
    setSending(true);
    setActionError('');
    automationGenerationRef.current += 1;
    setWorkflowState('generating');
    try {
      await authoring.sendMessage(normalizedMessage);
    } catch {
      setMessage(normalizedMessage);
      setActionError('消息发送失败，请重试');
    } finally {
      setSending(false);
    }
  };

  const cancel = async () => {
    setActionError('');
    try {
      await authoring.cancel();
    } catch {
      setActionError('取消模板制作失败，请重试');
    }
  };

  const requestClose = async () => {
    if (closingRef.current || workflowState === 'publishing') return;
    const pendingCreation = creationPromiseRef.current;
    if (!created && !pendingCreation) {
      onClose();
      return;
    }
    closingRef.current = true;
    setClosing(true);
    setActionError('');
    let pendingCreated: CreateBrowserAuthoringSessionResponse | null = null;
    if (!created && pendingCreation) {
      try {
        pendingCreated = await pendingCreation;
      } catch {
        closingRef.current = false;
        setClosing(false);
        onClose();
        return;
      }
    }
    const currentStatus = authoring.session?.status
      || created?.session.status
      || pendingCreated?.session.status
      || '';
    if (TERMINAL_SESSION_STATUSES.has(currentStatus)) {
      closingRef.current = false;
      setClosing(false);
      onClose();
      return;
    }
    try {
      if (created) {
        await authoring.cancel();
      } else if (pendingCreated) {
        await cancelBrowserAuthoringSession(authToken, pendingCreated.session.id);
      }
    } catch {
      closingRef.current = false;
      setClosing(false);
      setActionError('关闭失败，browser-agent 会话尚未确认清理，请重试');
      return;
    }
    closingRef.current = false;
    setClosing(false);
    onClose();
  };

  const publishTemplate = async () => {
    if (!created?.session.id || workflowState !== 'ready_to_publish') return;
    setWorkflowState('publishing'); setActionError('');
    try {
      const response = await publishBrowserAuthoringTemplate(authToken, created.session.id);
      authoring.markSessionPublished();
      setPublishedTemplate((response.template as Record<string, unknown>) || response);
      setWorkflowState('published');
    } catch { setActionError('模板发布失败，请重试'); }
    finally {
      setWorkflowState((current) => current === 'publishing' ? 'ready_to_publish' : current);
    }
  };

  const sessionStatus = authoring.session?.status || created?.session.status || '';
  const browserAgentId = authoring.session?.browser_agent_id || created?.session.browser_agent_id || '';
  const isTerminal = TERMINAL_SESSION_STATUSES.has(sessionStatus);
  const isConnectionClosed = authoring.connectionStatus === 'closed' && !isTerminal;
  const isRealtimeInteractionDisabled = isTerminal
    || isConnectionClosed
    || workflowState === 'publishing';
  const hasHumanControl = sessionStatus === 'human_control' || authoring.session?.control_actor === 'admin';
  const isAgentMessageDisabled = isRealtimeInteractionDisabled || hasHumanControl;
  const latestReplayValidation = [...authoring.validations]
    .reverse()
    .find((item) => item.validation_type === 'replay');
  const validationError = '模板验证失败，请继续修复';
  const templateTitle = draftSummary?.title || created?.session.natural_language_goal || '新浏览器模板';
  const templateSummary = draftSummary?.summary || '已根据业务目标生成模板并完成自动验证';

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="浏览器模板制作工作台"
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        event.stopPropagation();
        void requestClose();
      }}
      className="fixed inset-0 z-[80] flex min-h-0 flex-col bg-surface text-text-primary"
    >
      <header className="flex h-14 shrink-0 items-center justify-between border-b border-border bg-surface px-4">
        <div className="flex min-w-0 items-center gap-3">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-blue-600 text-white">
            <Sparkles className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold">浏览器模板制作</h2>
            {created && (
              <p className="truncate text-xs text-text-secondary">{created.session.natural_language_goal}</p>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          {created && (
            <>
              <span className="hidden rounded-md bg-surface-secondary px-2 py-1 text-xs text-text-secondary sm:inline">
                {statusLabel(sessionStatus)}
              </span>
              <span
                className={`hidden items-center gap-1.5 text-xs sm:flex ${
                  authoring.connectionStatus === 'connected' ? 'text-emerald-600' : 'text-text-secondary'
                }`}
              >
                {authoring.connectionStatus === 'connected' ? (
                  <Wifi className="h-3.5 w-3.5" />
                ) : (
                  <WifiOff className="h-3.5 w-3.5" />
                )}
                {connectionLabel(authoring.connectionStatus)}
              </span>
            </>
          )}
          <button
            type="button"
            onClick={() => void requestClose()}
            disabled={closing || workflowState === 'publishing'}
            aria-label="关闭模板制作工作台"
            title="关闭"
            className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-border text-text-secondary hover:bg-surface-secondary hover:text-text-primary disabled:opacity-40"
          >
            {closing ? <Loader2 className="h-4 w-4 animate-spin" /> : <X className="h-4 w-4" />}
          </button>
        </div>
      </header>

      {!created ? (
        <main className="flex min-h-0 flex-1 items-center justify-center bg-surface-secondary px-5 py-8">
          <div className="w-full max-w-3xl">
            <div className="mb-5 flex items-center gap-3">
              <span className="flex h-10 w-10 items-center justify-center rounded-md border border-border bg-surface text-blue-600">
                <MessageSquareText className="h-5 w-5" />
              </span>
              <div>
                <h3 className="text-lg font-semibold">描述需要制作的浏览器模板</h3>
              </div>
            </div>
            <label htmlFor="browser-template-goal" className="sr-only">
              模板目标
            </label>
            <textarea
              id="browser-template-goal"
              aria-label="模板目标"
              value={goal}
              onChange={(event) => setGoal(event.target.value)}
              onKeyDown={(event) => {
                if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') void start();
              }}
              autoFocus
              placeholder="例如：登录商家后台，进入订单管理，按昨天日期查询全部订单，并采集订单号、付款时间、商品名称、实付金额和订单状态。"
              className="min-h-52 w-full resize-none rounded-md border border-border bg-surface p-4 text-base leading-7 outline-none transition-colors placeholder:text-text-tertiary focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
            />
            {createError && (
              <div className="mt-3 flex items-start gap-2 text-sm text-red-600">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{createError}</span>
              </div>
            )}
            <div className="mt-4 flex justify-end">
              <button
                type="button"
                onClick={() => void start()}
                disabled={!goal.trim() || creating}
                className="inline-flex h-10 items-center gap-2 rounded-md bg-blue-600 px-4 text-sm font-medium text-white hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {creating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
                开始制作
              </button>
            </div>
          </div>
        </main>
      ) : (
        <main className="grid min-h-0 flex-1 grid-cols-1 grid-rows-[minmax(260px,38%)_minmax(0,1fr)_96px] lg:grid-cols-[36%_64%] lg:grid-rows-[minmax(0,1fr)_96px]">
          <section className="flex min-h-0 flex-col border-b border-border bg-surface lg:border-b-0 lg:border-r">
            <div className="flex h-11 shrink-0 items-center justify-between border-b border-border px-4">
              <h3 className="text-sm font-medium">对话</h3>
              {browserAgentId && (
                <span className="max-w-40 truncate text-xs text-text-tertiary" title={browserAgentId}>
                  {browserAgentId}
                </span>
              )}
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
              <div className="space-y-4">
                {authoring.messages.map((item) => (
                  <div key={item.id} className={`flex gap-2.5 ${item.role === 'user' ? 'justify-end' : ''}`}>
                    {item.role === 'assistant' && (
                      <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-blue-50 text-blue-600">
                        <Bot className="h-3.5 w-3.5" />
                      </span>
                    )}
                    <div
                      className={`max-w-[84%] whitespace-pre-wrap break-words rounded-md px-3 py-2 text-sm leading-6 ${
                        item.role === 'user'
                          ? 'bg-blue-600 text-white'
                          : 'border border-border bg-surface-secondary text-text-primary'
                      }`}
                    >
                      {item.text}
                    </div>
                    {item.role === 'user' && (
                      <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-surface-secondary text-text-secondary">
                        <UserRound className="h-3.5 w-3.5" />
                      </span>
                    )}
                  </div>
                ))}
                <div ref={conversationEndRef} />
              </div>
            </div>
            {(authoring.error || actionError) && (
              <div className="flex shrink-0 items-start gap-2 border-t border-red-100 bg-red-50 px-3 py-2 text-xs text-red-600">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span className="flex-1">{actionError || authoring.error}</span>
                {authoring.hydrationStatus === 'error' && (
                  <button
                    type="button"
                    onClick={() => void authoring.retryHydration()}
                    className="h-7 shrink-0 rounded-md border border-red-200 bg-surface px-2 font-medium text-red-700 hover:bg-red-100"
                  >
                    重试连接状态
                  </button>
                )}
              </div>
            )}
            <div className="shrink-0 border-t border-border p-3">
              <div className="flex items-end gap-2">
                <label htmlFor="browser-authoring-message" className="sr-only">
                  给 Agent 发送消息
                </label>
                <textarea
                  ref={messageInputRef}
                  id="browser-authoring-message"
                  aria-label="给 Agent 发送消息"
                  value={message}
                  onChange={(event) => setMessage(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && !event.shiftKey) {
                      event.preventDefault();
                      void sendMessage();
                    }
                  }}
                  disabled={isAgentMessageDisabled}
                  rows={2}
                  placeholder="继续描述或纠正操作"
                  className="min-h-16 min-w-0 flex-1 resize-none rounded-md border border-border bg-surface-secondary px-3 py-2 text-sm outline-none focus:border-blue-400 disabled:opacity-50"
                />
                <button
                  type="button"
                  onClick={() => void sendMessage()}
                  disabled={!message.trim() || sending || isAgentMessageDisabled}
                  aria-label="发送消息"
                  title="发送"
                  className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-blue-600 text-white hover:bg-blue-500 disabled:opacity-50"
                >
                  {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
                </button>
              </div>
            </div>
          </section>

          <section className="flex min-h-0 flex-col bg-neutral-950">
            <div className="flex h-11 shrink-0 items-center justify-between border-b border-white/10 px-4 text-white">
              <h3 className="text-sm font-medium">实时浏览器</h3>
              <button
                type="button"
                onClick={hasHumanControl ? authoring.returnControl : authoring.takeover}
                disabled={isRealtimeInteractionDisabled || authoring.connectionStatus !== 'connected'}
                className={`rounded-md px-3 py-1.5 text-xs font-medium disabled:opacity-40 ${hasHumanControl ? 'bg-emerald-600 text-white hover:bg-emerald-500' : 'border border-white/20 text-neutral-200 hover:bg-white/10'}`}
              >
                {hasHumanControl ? '交还 Agent' : '接管浏览器'}
              </button>
            </div>
            <div className="min-h-0 flex-1">
              <BrowserAuthoringViewport
                frame={authoring.frame}
                connectionStatus={authoring.connectionStatus}
                interactive={hasHumanControl && authoring.connectionStatus === 'connected' && !isRealtimeInteractionDisabled}
                onInput={authoring.sendBrowserInput}
              />
            </div>
          </section>

          <section className="col-span-1 flex min-w-0 items-center border-t border-border bg-surface-secondary px-4 lg:col-span-2">
            <div className="mr-4 flex shrink-0 items-center gap-2 border-r border-border pr-4">
              <span className="text-xs font-medium text-text-secondary">执行轨迹</span>
              {sessionStatus === 'paused' ? (
                <button
                  type="button"
                  onClick={authoring.resume}
                  disabled={isRealtimeInteractionDisabled}
                  aria-label="继续制作"
                  title="继续"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-border bg-surface text-text-secondary hover:text-text-primary disabled:opacity-40"
                >
                  <Play className="h-3.5 w-3.5" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={authoring.pause}
                  disabled={isRealtimeInteractionDisabled}
                  aria-label="暂停制作"
                  title="暂停"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-border bg-surface text-text-secondary hover:text-text-primary disabled:opacity-40"
                >
                  <Pause className="h-3.5 w-3.5" />
                </button>
              )}
              <button
                type="button"
                onClick={() => void cancel()}
                disabled={isTerminal || closing || workflowState === 'publishing'}
                aria-label="取消制作"
                title="取消"
                className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-red-200 bg-surface text-red-600 hover:bg-red-50 disabled:opacity-40"
              >
                <CircleStop className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="flex min-w-0 flex-1 gap-2 overflow-x-auto py-3">
              {authoring.toolEvents.length === 0 ? (
                <span className="text-xs text-text-tertiary">等待 Agent 执行动作</span>
              ) : (
                authoring.toolEvents.map((item) => (
                  <div
                    key={item.id}
                    className="flex h-11 min-w-40 shrink-0 items-center gap-2 rounded-md border border-border bg-surface px-3"
                  >
                    {item.status === 'running' ? (
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-blue-600" />
                    ) : (
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          item.status === 'failed' ? 'bg-red-500' : 'bg-emerald-500'
                        }`}
                      />
                    )}
                    <div className="min-w-0">
                      <p className="truncate font-mono text-xs text-text-primary">{item.tool}</p>
                      <p className="truncate text-[11px] text-text-tertiary">
                        {item.summary || (item.status === 'running' ? '执行中' : item.status === 'failed' ? '失败' : '完成')}
                      </p>
                    </div>
                  </div>
                ))
              )}
            </div>
            <div className="ml-4 flex min-w-72 shrink-0 items-center justify-between gap-4 border-l border-border py-3 pl-4">
              {workflowState === 'generating' && (
                <div className="flex items-center gap-2 text-sm text-text-secondary">
                  <Loader2 className="h-4 w-4 animate-spin text-blue-600" />
                  <span>正在生成模板</span>
                </div>
              )}
              {workflowState === 'validating' && (
                <div className="flex items-center gap-2 text-sm text-text-secondary">
                  {latestReplayValidation?.status === 'success' ? (
                    <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                  ) : (
                    <Loader2 className="h-4 w-4 animate-spin text-blue-600" />
                  )}
                  <span>
                    {latestReplayValidation?.status === 'success'
                      ? '本账号重放验证成功，正在等待发布条件'
                      : '正在自动重放并验证模板'}
                  </span>
                </div>
              )}
              {workflowState === 'validation_failed' && (
                <div className="min-w-0 flex-1">
                  <div className="flex items-start gap-2 text-sm text-red-600">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span className="line-clamp-2">{validationError}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => messageInputRef.current?.focus()}
                    className="mt-2 h-8 rounded-md border border-border bg-surface px-3 text-xs font-medium text-text-primary hover:bg-surface-secondary"
                  >
                    继续修复
                  </button>
                </div>
              )}
              {workflowState === 'automation_failed' && (
                <div className="min-w-0 flex-1">
                  <div className="flex items-start gap-2 text-sm text-red-600">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>模板生成与验证启动失败，请重试</span>
                  </div>
                  <button
                    type="button"
                    onClick={retryAutomation}
                    className="mt-2 h-8 rounded-md border border-border bg-surface px-3 text-xs font-medium text-text-primary hover:bg-surface-secondary"
                  >
                    重试生成与验证
                  </button>
                </div>
              )}
              {(workflowState === 'ready_to_publish' || workflowState === 'publishing') && (
                <>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 text-sm font-medium text-emerald-700">
                      <CheckCircle2 className="h-4 w-4 shrink-0" />
                      <span>模板验证通过</span>
                    </div>
                    <p className="mt-1 truncate text-sm font-medium text-text-primary">{templateTitle}</p>
                    <p className="mt-0.5 line-clamp-1 text-xs text-text-secondary">{templateSummary}</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void publishTemplate()}
                    disabled={workflowState !== 'ready_to_publish'}
                    aria-label={workflowState === 'publishing' ? '正在发布模板' : '发布模板'}
                    className="inline-flex h-9 shrink-0 items-center gap-2 rounded-md bg-blue-600 px-4 text-sm font-medium text-white hover:bg-blue-500 disabled:opacity-50"
                  >
                    {workflowState === 'publishing' && <Loader2 className="h-4 w-4 animate-spin" />}
                    {workflowState === 'publishing' ? '正在发布' : '发布模板'}
                  </button>
                </>
              )}
            </div>
          </section>
          {publishedTemplate && (
            <div
              role="dialog"
              aria-modal="true"
              aria-label="模板已发布"
              onKeyDown={(event) => {
                if (event.key === 'Tab') {
                  event.preventDefault();
                  publishedDoneRef.current?.focus();
                }
                if (event.key === 'Escape') {
                  event.preventDefault();
                  event.stopPropagation();
                  void requestClose();
                }
              }}
              className="fixed inset-0 z-[100] flex items-center justify-center bg-black/55 p-5"
            >
              <div className="w-full max-w-lg rounded-md bg-surface p-6 shadow-xl">
                <h3 className="text-lg font-semibold">模板已发布</h3>
                <p className="mt-3 text-sm font-medium text-text-primary">
                  {stringValue(publishedTemplate.display_name) || templateTitle}
                </p>
                <p className="mt-1 text-sm text-text-secondary">
                  版本 {String(publishedTemplate.version || '')}
                </p>
                <p className="mt-3 text-sm text-text-secondary">模板已经进入新增浏览器采集任务的模板列表。</p>
                <button
                  ref={publishedDoneRef}
                  type="button"
                  onClick={() => void requestClose()}
                  className="mt-5 h-9 w-full rounded-md bg-blue-600 text-sm font-medium text-white"
                >
                  完成
                </button>
              </div>
            </div>
          )}
        </main>
      )}
    </div>
  );
}
