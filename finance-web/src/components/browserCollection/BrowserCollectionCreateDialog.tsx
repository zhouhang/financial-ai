import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Loader2,
  Search,
  Settings,
  X,
} from 'lucide-react';

import {
  browserCollectionPoliciesEqual,
  browserCollectionPolicyFromPayload,
  browserCollectionPolicySummary,
  browserCollectionPolicyToRegistrationPayload,
  DEFAULT_BROWSER_COLLECTION_POLICY,
  type BrowserCollectionPolicyFormValue,
} from '../browserCollectionPolicy';
import {
  getBrowserTemplateConfiguration,
  listBrowserCollectionTemplates,
  listEnabledCollaborationChannels,
  registerBrowserCollection,
  searchBrowserHandoffCandidates,
} from './api';
import { BrowserCollectionPolicyFields } from './BrowserCollectionPolicyFields';
import type {
  BrowserCollectionRegistrationResponse,
  BrowserHandoffCandidate,
  BrowserSystemTemplateListItem,
  CollaborationChannel,
} from './types';

interface BrowserCollectionCreateDialogProps {
  authToken: string;
  onClose: () => void;
  onRegistered: (response: BrowserCollectionRegistrationResponse) => void | Promise<void>;
  onOpenCollaborationChannels?: () => void;
}

interface TemplateIdentity {
  templateKey: string;
  version: number;
}

function templateValue(template: BrowserSystemTemplateListItem): string {
  return `${template.template_key}@${template.version}`;
}

function parseTemplateValue(value: string): TemplateIdentity | null {
  const separator = value.lastIndexOf('@');
  if (separator <= 0) return null;
  const version = Number(value.slice(separator + 1));
  if (!Number.isInteger(version) || version <= 0) return null;
  return { templateKey: value.slice(0, separator), version };
}

function createIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `browser-collection-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function groupedTemplates(templates: BrowserSystemTemplateListItem[]) {
  const groups = new Map<string, BrowserSystemTemplateListItem[]>();
  templates.forEach((template) => {
    const platform = template.platform_name || template.platform_code;
    const current = groups.get(platform) || [];
    current.push(template);
    groups.set(platform, current);
  });
  return [...groups.entries()];
}

export function BrowserCollectionCreateDialog({
  authToken,
  onClose,
  onRegistered,
  onOpenCollaborationChannels,
}: BrowserCollectionCreateDialogProps) {
  const idempotencyKeyRef = useRef(createIdempotencyKey());
  const [templates, setTemplates] = useState<BrowserSystemTemplateListItem[]>([]);
  const [channels, setChannels] = useState<CollaborationChannel[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [shopName, setShopName] = useState('');
  const [selectedTemplateValue, setSelectedTemplateValue] = useState('');
  const [selectedTemplate, setSelectedTemplate] = useState<BrowserSystemTemplateListItem | null>(null);
  const [pendingTemplate, setPendingTemplate] = useState<TemplateIdentity | null>(null);
  const [loadingTemplate, setLoadingTemplate] = useState(false);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [policy, setPolicy] = useState<BrowserCollectionPolicyFormValue>({
    ...DEFAULT_BROWSER_COLLECTION_POLICY,
  });
  const [recommendedPolicy, setRecommendedPolicy] = useState<BrowserCollectionPolicyFormValue>({
    ...DEFAULT_BROWSER_COLLECTION_POLICY,
  });
  const [policyExpanded, setPolicyExpanded] = useState(false);
  const [channelId, setChannelId] = useState('');
  const [ownerQuery, setOwnerQuery] = useState('');
  const [owner, setOwner] = useState<BrowserHandoffCandidate | null>(null);
  const [candidates, setCandidates] = useState<BrowserHandoffCandidate[]>([]);
  const [searching, setSearching] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    setLoading(true);
    Promise.all([
      listBrowserCollectionTemplates(authToken),
      listEnabledCollaborationChannels(authToken),
    ])
      .then(([loadedTemplates, loadedChannels]) => {
        if (!active) return;
        setTemplates(loadedTemplates);
        setChannels(loadedChannels);
      })
      .catch((loadFailure) => {
        if (!active) return;
        setLoadError(loadFailure instanceof Error ? loadFailure.message : '新增任务配置加载失败');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [authToken]);

  const templateGroups = useMemo(() => groupedTemplates(templates), [templates]);
  const taskName = `${shopName.trim()}${selectedTemplate?.task_name_suffix || ''}`;
  const policyDirty = !browserCollectionPoliciesEqual(policy, recommendedPolicy);
  const noChannels = !loading && channels.length === 0;
  const canSubmit = Boolean(
    !loading &&
      !loadingTemplate &&
      !submitting &&
      shopName.trim() &&
      selectedTemplate &&
      username.trim() &&
      password &&
      channelId &&
      owner,
  );

  const loadTemplate = async (identity: TemplateIdentity) => {
    setLoadingTemplate(true);
    setError('');
    try {
      const configuration = await getBrowserTemplateConfiguration(
        authToken,
        identity.templateKey,
        identity.version,
      );
      const fallbackTemplate = templates.find(
        (template) =>
          template.template_key === identity.templateKey && template.version === identity.version,
      );
      const nextTemplate = configuration.template || fallbackTemplate;
      if (!nextTemplate) throw new Error('所选系统模板不存在或已停用');
      const nextPolicy = browserCollectionPolicyFromPayload(configuration.recommended_policy);
      setSelectedTemplate(nextTemplate);
      setSelectedTemplateValue(templateValue(nextTemplate));
      setRecommendedPolicy(nextPolicy);
      setPolicy(nextPolicy);
    } catch (templateError) {
      setError(templateError instanceof Error ? templateError.message : '模板配置加载失败');
    } finally {
      setLoadingTemplate(false);
    }
  };

  const requestTemplateChange = (value: string) => {
    const identity = parseTemplateValue(value);
    if (!identity) {
      setSelectedTemplateValue('');
      setSelectedTemplate(null);
      return;
    }
    if (selectedTemplate && policyDirty) {
      setPendingTemplate(identity);
      return;
    }
    void loadTemplate(identity);
  };

  const searchOwner = async () => {
    if (!channelId) {
      setError('请先选择人工协作通道');
      return;
    }
    const query = ownerQuery.trim();
    if (!query) {
      setError('请输入验证码协助人姓名');
      return;
    }
    setSearching(true);
    setError('');
    setCandidates([]);
    try {
      const results = await searchBrowserHandoffCandidates(authToken, channelId, query);
      setCandidates(results);
      if (results.length === 0) setError(`未在所选通道组织中找到“${query}”`);
    } catch (searchError) {
      setError(searchError instanceof Error ? searchError.message : '验证码协助人搜索失败');
    } finally {
      setSearching(false);
    }
  };

  const submit = async () => {
    if (!canSubmit || !selectedTemplate || !owner) return;
    setSubmitting(true);
    setError('');
    try {
      const response = await registerBrowserCollection(authToken, {
        shop_name: shopName.trim(),
        template_key: selectedTemplate.template_key,
        template_version: selectedTemplate.version,
        credentials: { username: username.trim(), password },
        policy: browserCollectionPolicyToRegistrationPayload(policy),
        handoff: {
          channel_config_id: channelId,
          owner: { identifier: owner.identifier, display_name: owner.display_name },
        },
        idempotency_key: idempotencyKeyRef.current,
      });
      if (response.success === false) {
        throw new Error(String(response.detail || response.error || response.message || '浏览器采集任务创建失败'));
      }
      await onRegistered(response);
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : '浏览器采集任务创建失败');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4 py-6">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="browser-collection-create-title"
        className="flex max-h-[92vh] w-full max-w-4xl flex-col rounded-lg border border-border bg-surface shadow-xl"
      >
        <header className="flex items-center justify-between border-b border-border px-5 py-4">
          <h2 id="browser-collection-create-title" className="text-base font-semibold text-text-primary">
            新增浏览器采集
          </h2>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            aria-label="关闭"
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-text-secondary hover:bg-surface-secondary disabled:opacity-60"
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="overflow-y-auto px-5 py-5">
          {loading ? (
            <div className="flex items-center gap-2 py-12 text-sm text-text-secondary">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在加载新增任务配置
            </div>
          ) : (
            <div className="space-y-7">
              <section aria-labelledby="collection-target-title" className="space-y-3">
                <SectionTitle id="collection-target-title" index="1" title="采集对象" />
                <div className="grid gap-3 md:grid-cols-2">
                  <TextField label="店铺名称" value={shopName} onChange={setShopName} />
                  <label className="block text-sm font-medium text-text-primary">
                    系统模板
                    <select
                      aria-label="系统模板"
                      value={selectedTemplateValue}
                      disabled={loadingTemplate}
                      onChange={(event) => requestTemplateChange(event.target.value)}
                      className="mt-2 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300 disabled:opacity-60"
                    >
                      <option value="">请选择系统模板</option>
                      {templateGroups.map(([platform, platformTemplates]) => (
                        <optgroup key={platform} label={platform}>
                          {platformTemplates.map((template) => (
                            <option key={templateValue(template)} value={templateValue(template)}>
                              {template.display_name}
                            </option>
                          ))}
                        </optgroup>
                      ))}
                    </select>
                  </label>
                  <TextField label="任务名称" value={taskName} readOnly />
                  <div className="self-end pb-2 text-xs text-text-secondary">
                    {loadingTemplate ? '正在读取模板配置' : selectedTemplate?.description || '选择模板后显示采集范围'}
                  </div>
                </div>
              </section>

              <section aria-labelledby="login-title" className="space-y-3 border-t border-border pt-5">
                <SectionTitle id="login-title" index="2" title="登录信息" />
                <div className="grid gap-3 md:grid-cols-2">
                  <TextField label="登录账号" value={username} onChange={setUsername} />
                  <TextField label="密码" type="password" value={password} onChange={setPassword} />
                </div>
              </section>

              <section aria-labelledby="handoff-title" className="space-y-3 border-t border-border pt-5">
                <SectionTitle id="handoff-title" index="3" title="验证码人工协作" />
                {noChannels ? (
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
                    <span>请先配置可用的协作通道</span>
                    {onOpenCollaborationChannels && (
                      <button
                        type="button"
                        onClick={onOpenCollaborationChannels}
                        className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-white px-3 py-1.5 font-medium"
                      >
                        <Settings className="h-4 w-4" />
                        配置协作通道
                      </button>
                    )}
                  </div>
                ) : (
                  <div className="grid gap-3 md:grid-cols-2">
                    <label className="block text-sm font-medium text-text-primary">
                      人工协作通道
                      <select
                        aria-label="人工协作通道"
                        value={channelId}
                        onChange={(event) => {
                          setChannelId(event.target.value);
                          setOwner(null);
                          setOwnerQuery('');
                          setCandidates([]);
                        }}
                        className="mt-2 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300"
                      >
                        <option value="">请选择协作通道</option>
                        {channels.map((channel) => (
                          <option key={channel.id} value={channel.id}>
                            {channel.name}
                          </option>
                        ))}
                      </select>
                    </label>
                    <div>
                      <label className="block text-sm font-medium text-text-primary" htmlFor="browser-handoff-owner">
                        验证码协助人
                      </label>
                      <div className="mt-2 flex gap-2">
                        <input
                          id="browser-handoff-owner"
                          aria-label="验证码协助人"
                          value={ownerQuery}
                          disabled={!channelId}
                          onChange={(event) => {
                            setOwnerQuery(event.target.value);
                            setOwner(null);
                            setCandidates([]);
                          }}
                          onKeyDown={(event) => {
                            if (event.key === 'Enter') {
                              event.preventDefault();
                              void searchOwner();
                            }
                          }}
                          className="min-w-0 flex-1 rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300 disabled:opacity-60"
                        />
                        <button
                          type="button"
                          aria-label="搜索协助人"
                          onClick={() => void searchOwner()}
                          disabled={!channelId || searching}
                          className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border text-text-secondary hover:bg-surface-secondary disabled:opacity-60"
                        >
                          {searching ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                        </button>
                      </div>
                      {owner && (
                        <div className="mt-2 flex items-center gap-1 text-xs font-medium text-emerald-700">
                          <CheckCircle2 className="h-4 w-4" />
                          已选择：{owner.display_name}
                        </div>
                      )}
                      {candidates.length > 0 && !owner && (
                        <div className="mt-2 divide-y divide-border rounded-lg border border-border">
                          {candidates.map((candidate) => (
                            <button
                              key={candidate.identifier}
                              type="button"
                              aria-label={`选择 ${candidate.display_name}`}
                              onClick={() => {
                                setOwner(candidate);
                                setOwnerQuery(candidate.display_name);
                                setCandidates([]);
                              }}
                              className="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm hover:bg-surface-secondary"
                            >
                              <span className="font-medium text-text-primary">{candidate.display_name}</span>
                              <span className="text-xs text-text-secondary">{candidate.disambiguation_label}</span>
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </section>

              <section aria-labelledby="policy-title" className="space-y-3 border-t border-border pt-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <SectionTitle id="policy-title" index="4" title="采集策略" />
                  <button
                    type="button"
                    onClick={() => setPolicyExpanded((current) => !current)}
                    className="inline-flex items-center gap-1 text-sm font-medium text-blue-600 hover:text-blue-500"
                  >
                    {policyExpanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                    {policyExpanded ? '收起策略' : '调整策略'}
                  </button>
                </div>
                <p className="text-sm text-text-secondary">{browserCollectionPolicySummary(policy)}</p>
                {policyExpanded && (
                  <BrowserCollectionPolicyFields value={policy} onChange={setPolicy} disabled={submitting} />
                )}
              </section>

              {(loadError || error) && (
                <div className="flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-600">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{loadError || error}</span>
                </div>
              )}
            </div>
          )}
        </div>

        <footer className="flex justify-end gap-2 border-t border-border px-5 py-4">
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-lg border border-border bg-surface px-4 py-2 text-sm font-medium text-text-primary hover:bg-surface-secondary disabled:opacity-60"
          >
            取消
          </button>
          <button
            type="button"
            onClick={() => void submit()}
            disabled={!canSubmit || noChannels}
            className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-500 disabled:opacity-60"
          >
            {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
            创建并验证
          </button>
        </footer>
      </div>

      {pendingTemplate && (
        <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/30 px-4">
          <div
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="browser-template-change-title"
            className="w-full max-w-md rounded-lg border border-border bg-surface p-5 shadow-xl"
          >
            <h3 id="browser-template-change-title" className="text-base font-semibold text-text-primary">
              切换系统模板
            </h3>
            <p className="mt-2 text-sm text-text-secondary">
              切换模板会覆盖当前已调整的采集策略，是否继续？
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setPendingTemplate(null)}
                className="rounded-lg border border-border px-3 py-2 text-sm font-medium text-text-primary"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => {
                  const next = pendingTemplate;
                  setPendingTemplate(null);
                  void loadTemplate(next);
                }}
                className="rounded-lg bg-blue-600 px-3 py-2 text-sm font-medium text-white"
              >
                继续切换
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function SectionTitle({ id, index, title }: { id: string; index: string; title: string }) {
  return (
    <h3 id={id} className="flex items-center gap-2 text-sm font-semibold text-text-primary">
      <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-blue-50 text-xs text-blue-600">
        {index}
      </span>
      {title}
    </h3>
  );
}

function TextField({
  label,
  value,
  type = 'text',
  readOnly = false,
  onChange,
}: {
  label: string;
  value: string;
  type?: 'text' | 'password';
  readOnly?: boolean;
  onChange?: (value: string) => void;
}) {
  return (
    <label className="block text-sm font-medium text-text-primary">
      {label}
      <input
        aria-label={label}
        type={type}
        value={value}
        readOnly={readOnly}
        onChange={(event) => onChange?.(event.target.value)}
        className="mt-2 w-full rounded-lg border border-border bg-surface px-3 py-2 text-sm text-text-primary outline-none focus:border-blue-300 read-only:bg-surface-secondary"
      />
    </label>
  );
}
