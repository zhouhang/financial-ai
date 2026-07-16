import { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  Bot,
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

import { createBrowserAuthoringSession } from './api';
import { confirmBrowserAuthoringResult, publishBrowserAuthoringTemplate, startBrowserAuthoringValidation } from './api';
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

function statusLabel(status: string): string {
  if (status === 'clarifying') return '理解需求';
  if (status === 'connecting_agent') return '连接 Agent';
  if (status === 'exploring') return '制作中';
  if (status === 'waiting_agent') return '等待 Agent';
  if (status === 'running') return '制作中';
  if (status === 'paused') return '已暂停';
  if (status === 'completed') return '已完成';
  if (status === 'cancelled') return '已取消';
  if (status === 'failed') return '失败';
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
  const [confirmingResult, setConfirmingResult] = useState(false);
  const [draft, setDraft] = useState<Record<string, unknown> | null>(null);
  const [sampleProfile, setSampleProfile] = useState('');
  const [validationBusy, setValidationBusy] = useState(false);
  const [publishedTemplate, setPublishedTemplate] = useState<Record<string, unknown> | null>(null);
  const conversationEndRef = useRef<HTMLDivElement | null>(null);

  const authoring = useBrowserAuthoringSession(
    authToken,
    created?.session || null,
    created?.stream_token || '',
  );

  useEffect(() => {
    conversationEndRef.current?.scrollIntoView?.({ block: 'end' });
  }, [authoring.messages]);

  const start = async () => {
    const normalizedGoal = goal.trim();
    if (!normalizedGoal || creating) return;
    setCreating(true);
    setCreateError('');
    try {
      setCreated(await createBrowserAuthoringSession(authToken, normalizedGoal, {
        mode, templateKey, baseTemplateVersion, browserProfileReference,
      }));
    } catch (error) {
      setCreateError(error instanceof Error ? error.message : '浏览器模板制作会话创建失败');
    } finally {
      setCreating(false);
    }
  };

  const sendMessage = async () => {
    const normalizedMessage = message.trim();
    if (!normalizedMessage || sending) return;
    setMessage('');
    setSending(true);
    setActionError('');
    try {
      await authoring.sendMessage(normalizedMessage);
    } catch (error) {
      setMessage(normalizedMessage);
      setActionError(error instanceof Error ? error.message : '消息发送失败');
    } finally {
      setSending(false);
    }
  };

  const cancel = async () => {
    setActionError('');
    try {
      await authoring.cancel();
    } catch (error) {
      setActionError(error instanceof Error ? error.message : '取消失败');
    }
  };

  const confirmResult = async () => {
    if (!created?.session.id || !authoring.resultCandidate || confirmingResult) return;
    setConfirmingResult(true);
    setActionError('');
    try {
      const response = await confirmBrowserAuthoringResult(authToken, created.session.id, authoring.resultCandidate);
      setDraft((response.draft as Record<string, unknown>) || null);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : '确认结果失败');
    } finally {
      setConfirmingResult(false);
    }
  };

  const runValidation = async (type: 'replay' | 'sample') => {
    if (!created?.session.id || validationBusy) return;
    setValidationBusy(true); setActionError('');
    try { await startBrowserAuthoringValidation(authToken, created.session.id, type, type === 'sample' ? sampleProfile.trim() : ''); }
    catch (error) { setActionError(error instanceof Error ? error.message : '启动验证失败'); }
    finally { setValidationBusy(false); }
  };

  const publishTemplate = async () => {
    if (!created?.session.id || validationBusy) return;
    setValidationBusy(true); setActionError('');
    try {
      const response = await publishBrowserAuthoringTemplate(authToken, created.session.id);
      setPublishedTemplate((response.template as Record<string, unknown>) || response);
    } catch (error) { setActionError(error instanceof Error ? error.message : '发布失败'); }
    finally { setValidationBusy(false); }
  };

  const sessionStatus = authoring.session?.status || created?.session.status || '';
  const browserAgentId = authoring.session?.browser_agent_id || created?.session.browser_agent_id || '';
  const isTerminal = ['completed', 'cancelled', 'failed'].includes(sessionStatus);
  const hasHumanControl = sessionStatus === 'human_control' || authoring.session?.control_actor === 'admin';

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="浏览器模板制作工作台"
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
            onClick={onClose}
            aria-label="关闭模板制作工作台"
            title="关闭"
            className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-border text-text-secondary hover:bg-surface-secondary hover:text-text-primary"
          >
            <X className="h-4 w-4" />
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
                <span>{actionError || authoring.error}</span>
              </div>
            )}
            <div className="shrink-0 border-t border-border p-3">
              <div className="flex items-end gap-2">
                <label htmlFor="browser-authoring-message" className="sr-only">
                  给 Agent 发送消息
                </label>
                <textarea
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
                  disabled={isTerminal}
                  rows={2}
                  placeholder="继续描述或纠正操作"
                  className="min-h-16 min-w-0 flex-1 resize-none rounded-md border border-border bg-surface-secondary px-3 py-2 text-sm outline-none focus:border-blue-400 disabled:opacity-50"
                />
                <button
                  type="button"
                  onClick={() => void sendMessage()}
                  disabled={!message.trim() || sending || isTerminal}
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
                disabled={isTerminal || authoring.connectionStatus !== 'connected'}
                className={`rounded-md px-3 py-1.5 text-xs font-medium disabled:opacity-40 ${hasHumanControl ? 'bg-emerald-600 text-white hover:bg-emerald-500' : 'border border-white/20 text-neutral-200 hover:bg-white/10'}`}
              >
                {hasHumanControl ? '交还 Agent' : '接管浏览器'}
              </button>
            </div>
            <div className="min-h-0 flex-1">
              <BrowserAuthoringViewport
                frame={authoring.frame}
                connectionStatus={authoring.connectionStatus}
                interactive={hasHumanControl}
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
                  aria-label="继续制作"
                  title="继续"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-border bg-surface text-text-secondary hover:text-text-primary"
                >
                  <Play className="h-3.5 w-3.5" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={authoring.pause}
                  disabled={isTerminal}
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
                disabled={isTerminal}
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
          </section>
          {authoring.resultCandidate && !draft && (
            <div className="fixed inset-0 z-[90] flex items-center justify-center bg-black/55 p-5">
              <div className="max-h-[80vh] w-full max-w-3xl overflow-auto rounded-md bg-surface p-5 shadow-xl">
                <h3 className="text-base font-semibold">确认采集结果</h3>
                <pre className="mt-4 overflow-auto rounded-md bg-surface-secondary p-4 text-xs leading-5">{JSON.stringify(authoring.resultCandidate, null, 2)}</pre>
                <div className="mt-4 flex justify-end gap-2">
                  <button type="button" onClick={() => setActionError('请在左侧对话中告诉 Agent 需要修改的内容')} className="h-9 rounded-md border border-border px-3 text-sm">需要修改</button>
                  <button type="button" onClick={() => void confirmResult()} disabled={confirmingResult} className="h-9 rounded-md bg-blue-600 px-4 text-sm font-medium text-white disabled:opacity-50">
                    {confirmingResult ? '正在生成' : '确认并生成 Playbook'}
                  </button>
                </div>
              </div>
            </div>
          )}
          {draft && (
            <div className="fixed inset-0 z-[90] flex items-center justify-center bg-black/55 p-5">
              <div className="max-h-[84vh] w-full max-w-4xl overflow-auto rounded-md bg-surface p-5 shadow-xl">
                <h3 className="text-base font-semibold">Playbook 草稿</h3>
                <pre className="mt-4 overflow-auto rounded-md bg-surface-secondary p-4 text-xs leading-5">{JSON.stringify(draft.playbook_body || draft, null, 2)}</pre>
                <div className="mt-4 border-t border-border pt-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <button type="button" onClick={() => void runValidation('replay')} disabled={validationBusy} className="h-9 rounded-md border border-border px-3 text-sm">本账号重放</button>
                    <input value={sampleProfile} onChange={(event) => setSampleProfile(event.target.value)} placeholder="抽样任务 Profile" className="h-9 min-w-52 rounded-md border border-border px-3 text-sm" />
                    <button type="button" onClick={() => void runValidation('sample')} disabled={!sampleProfile.trim() || validationBusy} className="h-9 rounded-md border border-border px-3 text-sm">抽样验证</button>
                    <button type="button" onClick={() => void publishTemplate()} disabled={validationBusy} className="ml-auto h-9 rounded-md bg-blue-600 px-4 text-sm font-medium text-white disabled:opacity-50">发布模板</button>
                  </div>
                  <div className="mt-3 space-y-2">
                    {authoring.validations.map((item, index) => <div key={`${item.validation_type}-${item.browser_profile_reference}-${index}`} className={`rounded-md border px-3 py-2 text-xs ${item.status === 'success' ? 'border-emerald-200 text-emerald-700' : 'border-red-200 text-red-600'}`}>{item.validation_type === 'replay' ? '重放' : '抽样'} · {item.browser_profile_reference} · {item.status === 'success' ? '通过' : item.error_message || '失败'}</div>)}
                  </div>
                </div>
                <div className="mt-4 flex justify-end"><button type="button" onClick={() => setDraft(null)} className="h-9 rounded-md border border-border px-3 text-sm">返回工作台</button></div>
              </div>
            </div>
          )}
          {publishedTemplate && <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/55 p-5"><div className="w-full max-w-lg rounded-md bg-surface p-6 shadow-xl"><h3 className="text-lg font-semibold">模板已发布</h3><p className="mt-3 text-sm text-text-secondary">模板已经进入新增浏览器采集任务的模板列表。</p><pre className="mt-4 rounded-md bg-surface-secondary p-3 text-xs">{JSON.stringify({ template_key: publishedTemplate.template_key, version: publishedTemplate.version, display_name: publishedTemplate.display_name }, null, 2)}</pre><button type="button" onClick={onClose} className="mt-5 h-9 w-full rounded-md bg-blue-600 text-sm font-medium text-white">完成</button></div></div>}
        </main>
      )}
    </div>
  );
}
