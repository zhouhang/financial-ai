import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import Sidebar from './components/Sidebar';
import ChatArea from './components/ChatArea';
import DataConnectionsPanel from './components/DataConnectionsPanel';
import ReconWorkspace from './components/ReconWorkspace';
import PublicReconDigestPage from './components/PublicReconDigestPage';
import PublicReconRunExceptionsPage from './components/PublicReconRunExceptionsPage';
import { isPublicReconDigestPath } from './components/publicReconDigestRoute';
import { isPublicReconRunExceptionsPath } from './components/publicReconRunExceptionsRoute';
import { streamEnterpriseAiChat } from './enterprise-ai/enterpriseAiApi';
import { enterpriseAiArtifactEventToAttachment } from './enterprise-ai/artifactAttachments';
import { enterpriseAiTraceEventToProgressUpdate } from './enterprise-ai/traceMessages';
import {
  classifyEnterpriseAiDelta,
  formatEnterpriseAiNodeLabel,
  formatEnterpriseAiProgressText,
  getEnterpriseAiStageText,
  isSpecificEnterpriseAiProgressText,
  sanitizeEnterpriseAiText,
} from './enterprise-ai/presentation';
import type { EnterpriseAiStage, EnterpriseAiStreamEvent } from './enterprise-ai/types';
import LoginModal from './components/LoginModal';
import SiteFiling from './components/SiteFiling';
import HandoffPage from './handoff/HandoffPage';
import type { ReconExecutionMode } from './components/recon/ReconConversationBar';
import { useWebSocket } from './hooks/useWebSocket';
import { useConversations } from './hooks/useConversations';
import type {
  AppSection,
  AuthCallbackPayload,
  CollaborationProvider,
  ConnectionStatus,
  Conversation,
  DataConnectionView,
  DataSourceKind,
  Message,
  MessageAttachment,
  ReconWorkspaceMode,
  Task,
  UploadedFile,
  UserTaskRule,
  WsOutgoing,
} from './types';
import { buildConversationTitle } from './utils/conversationTitles';
import { ruleSupportsEntryMode } from './utils/ruleEntryModes';

type MainPanelView = 'conversation' | 'data-connections';

const ENTERPRISE_AI_PROGRESS_NODE = 'enterprise_ai_stage';

function generateId(): string {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
}

function createConversation(taskContext: UserTaskRule | null = null): Conversation {
  return {
    id: generateId(),
    title: '新对话',
    createdAt: new Date(),
    updatedAt: new Date(),
    messages: [],
    taskContext,
  };
}

function isServerConversationId(id: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id);
}

// localStorage 键名
const STORAGE_KEY_ACTIVE_CONV = 'tally_active_conversation_id';
const STORAGE_KEY_IS_NEW_CONV = 'tally_is_new_conversation';
const STORAGE_KEY_GUEST_CONV = 'tally_guest_conversation';
const EMPTY_RECON_RULE: UserTaskRule = {
  id: 0,
  rule_code: '',
  name: '未命名方案',
  rule_type: 'recon',
  task_code: 'recon',
  task_name: '数据对账',
  task_type: 'recon',
};

function parsePanelViewFromLocation(): MainPanelView {
  const path = window.location.pathname.toLowerCase();
  const section = new URLSearchParams(window.location.search).get('section');
  if (section === 'data-connections') {
    return 'data-connections';
  }
  if (path.includes('/data-connections')) {
    return 'data-connections';
  }
  return 'conversation';
}

function parseAuthCallbackPayloadFromLocation(): AuthCallbackPayload | null {
  const path = window.location.pathname.toLowerCase();
  const params = new URLSearchParams(window.location.search);
  const status = params.get('platform_auth_status') || params.get('status');
  const platformCode = params.get('platform_code') || params.get('platform') || '';
  const message = params.get('platform_auth_message') || params.get('message') || '';
  const shopName = params.get('shop_name') || undefined;
  const pendingAuthorizationId = params.get('pending_authorization_id') || undefined;
  const claimCode = params.get('claim_code') || undefined;

  if (!status && !path.includes('auth-callback') && !path.includes('auth_result')) {
    return null;
  }

  return {
    platformCode: platformCode || 'unknown',
    status: status || 'unknown',
    message: message || '授权流程已返回，请检查授权结果。',
    shopName,
    pendingAuthorizationId,
    claimCode,
  };
}

/** 序列化会话用于 localStorage（Date 转为 ISO 字符串） */
function serializeGuestConv(conv: Conversation): string {
  return JSON.stringify({
    id: conv.id,
    title: conv.title,
    createdAt: conv.createdAt.toISOString(),
    updatedAt: conv.updatedAt.toISOString(),
    messages: conv.messages.map((m) => ({
      ...m,
      timestamp: m.timestamp.toISOString(),
    })),
  });
}

/** 从 localStorage 解析游客会话 */
function parseGuestConv(json: string): Conversation | null {
  try {
    const parsed = JSON.parse(json);
    if (!parsed?.id) return null;
    return {
      id: parsed.id,
      title: parsed.title || '新对话',
      createdAt: new Date(parsed.createdAt || Date.now()),
      updatedAt: new Date(parsed.updatedAt || Date.now()),
      messages: (parsed.messages || []).map((m: { timestamp: string; [k: string]: unknown }) => ({
        ...m,
        timestamp: new Date(m.timestamp),
      })),
    };
  } catch {
    return null;
  }
}

function isBlockingBackdrop(element: HTMLElement): boolean {
  const style = window.getComputedStyle(element);
  if (style.position !== 'fixed' || style.pointerEvents === 'none') {
    return false;
  }

  const rect = element.getBoundingClientRect();
  const coversViewport =
    rect.top <= 1 &&
    rect.left <= 1 &&
    rect.width >= window.innerWidth - 1 &&
    rect.height >= window.innerHeight - 1;

  if (!coversViewport) {
    return false;
  }

  const zIndex = Number(style.zIndex);
  const background = style.backgroundColor.replace(/\s+/g, '');
  const isDarkBackdrop = /^rgba?\(0,0,0(?:,[0-9.]+)?\)$/.test(background);

  return Number.isFinite(zIndex) && zIndex >= 40 && isDarkBackdrop;
}

function removeBlockingBackdrop(element: HTMLElement): void {
  element.style.display = 'none';
  element.style.pointerEvents = 'none';
  element.setAttribute('aria-hidden', 'true');
  element.remove();
}

function clearResidualBlockingBackdrops(): void {
  document.body.style.removeProperty('overflow');

  document.querySelectorAll<HTMLElement>('[data-login-modal-backdrop="true"]').forEach((element) => {
    removeBlockingBackdrop(element);
  });

  document.querySelectorAll<HTMLElement>('body *').forEach((element) => {
    if (!isBlockingBackdrop(element)) {
      return;
    }

    removeBlockingBackdrop(element);
  });
}

// 从 localStorage 读取初始会话状态（区分游客/登录）
function getInitialConversationState(): {
  activeId: string;
  isNewConv: boolean;
  conversations: Conversation[];
  pendingNew: Conversation | null;
} {
  const token = localStorage.getItem('tally_auth_token');
  if (!token) {
    // 游客模式：从本地存储恢复
    const guest = localStorage.getItem(STORAGE_KEY_GUEST_CONV);
    const conv = guest ? parseGuestConv(guest) : null;
    if (conv && !isServerConversationId(conv.id)) {
      return { activeId: conv.id, isNewConv: false, conversations: [conv], pendingNew: null };
    }
    if (conv && isServerConversationId(conv.id)) {
      localStorage.removeItem(STORAGE_KEY_GUEST_CONV);
    }
    const newConv = createConversation();
    return { activeId: newConv.id, isNewConv: true, conversations: [], pendingNew: newConv };
  }
  // 已登录
  const savedActiveId = localStorage.getItem(STORAGE_KEY_ACTIVE_CONV);
  if (savedActiveId) {
    return { activeId: savedActiveId, isNewConv: false, conversations: [], pendingNew: null };
  }
  return { activeId: '', isNewConv: false, conversations: [], pendingNew: null };
}

const initialState = getInitialConversationState();

function AppShell() {
  // ── 会话状态 ──────────────────────────────────────────────
  const [conversations, setConversations] = useState<Conversation[]>(initialState.conversations);
  const [activeConvId, setActiveConvId] = useState<string>(initialState.activeId);
  
  // ── 当前会话 ──────────────────────────────────────────────
  // 追踪"待确认"的新会话（用户点击新建或刷新页面时，还没发消息）
  const pendingNewConvRef = useRef<Conversation | null>(initialState.pendingNew);
  
  // ── 会话加载状态 ──────────────────────────────────────────
  const [isLoadingConversation, setIsLoadingConversation] = useState(false);
  
  const activeConv = conversations.find((c) => c.id === activeConvId) 
    || (pendingNewConvRef.current?.id === activeConvId ? pendingNewConvRef.current : undefined);
  const messages = activeConv?.messages || [];
  const selectedTask = activeConv?.taskContext ?? null;

  // ── 认证状态 ────────────────────────────────────────────────
  const [authToken, setAuthToken] = useState<string | null>(() => {
    return localStorage.getItem('tally_auth_token');
  });
  const [currentUser, setCurrentUser] = useState<Record<string, unknown> | null>(() => {
    const saved = localStorage.getItem('tally_current_user');
    return saved ? JSON.parse(saved) : null;
  });
  const [isLoginModalOpen, setIsLoginModalOpen] = useState(false);
  /** 登录框标题提示，如「登录后使用完整功能」；为空时显示默认「登录」/「注册」 */
  const [loginModalTitleHint, setLoginModalTitleHint] = useState<string | null>(null);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [panelView, setPanelView] = useState<MainPanelView>(() => parsePanelViewFromLocation());
  const [selectedDataConnectionView, setSelectedDataConnectionView] = useState<DataConnectionView>('data_sources');
  const [selectedDataSourceKind, setSelectedDataSourceKind] = useState<DataSourceKind>('platform_oauth');
  const [selectedCollaborationProvider, setSelectedCollaborationProvider] = useState<CollaborationProvider>('dingtalk_dws');
  const [procRules, setProcRules] = useState<UserTaskRule[]>([]);
  const [reconRules, setReconRules] = useState<UserTaskRule[]>([]);
  const [rulesVersion, setRulesVersion] = useState(0);
  const [reconExecutionMode, setReconExecutionMode] = useState<ReconExecutionMode>('upload');
  const [reconWorkspaceMode, setReconWorkspaceMode] = useState<ReconWorkspaceMode>('upload');
  const [hiddenConversationIds, setHiddenConversationIds] = useState<string[]>([]);
  const [authCallbackPayload] = useState<AuthCallbackPayload | null>(() =>
    parseAuthCallbackPayloadFromLocation(),
  );

  const isGuest = !authToken;

  useEffect(() => {
    if (!authToken) return;
    setIsLoginModalOpen(false);
    setLoginModalTitleHint(null);
  }, [authToken]);

  useEffect(() => {
    let aborted = false;

    if (!authToken) {
      setProcRules([]);
      setReconRules([]);
      return undefined;
    }

    const loadTaskRules = async () => {
      try {
        const response = await fetch('/api/proc/list_user_tasks', {
          headers: { Authorization: `Bearer ${authToken}` },
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
          throw new Error(String(data?.detail || data?.message || '加载任务规则失败'));
        }

        const tasks = Array.isArray(data?.tasks) ? data.tasks : [];
        const allRules = tasks
          .flatMap((task: {
            task_code?: string;
            task_name?: string;
            task_type?: string;
            rules?: Array<Record<string, unknown>>;
          }) =>
            (task.rules || []).map((rule) => ({
              id: Number(rule.id || 0),
              user_id: typeof rule.user_id === 'string' ? rule.user_id : null,
              task_id: typeof rule.task_id === 'number' ? rule.task_id : null,
              rule_code: String(rule.rule_code || ''),
              name: String(rule.name || ''),
              rule_type: String(rule.rule_type || ''),
              remark: typeof rule.remark === 'string' ? rule.remark : '',
              task_code: String(task.task_code || ''),
              task_name: String(task.task_name || ''),
              task_type: String(task.task_type || 'recon'),
              file_rule_code:
                typeof rule.file_rule_code === 'string' ? rule.file_rule_code : undefined,
              supported_entry_modes: Array.isArray(rule.supported_entry_modes)
                ? (rule.supported_entry_modes as unknown[])
                    .filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
                    .map((item) => item.trim().toLowerCase())
                : undefined,
            })),
          )
          .filter((rule: UserTaskRule) => rule.rule_code);

        if (!aborted) {
          setProcRules(allRules.filter((rule: UserTaskRule) => rule.task_type === 'proc'));
          setReconRules(allRules.filter((rule: UserTaskRule) => rule.task_type === 'recon'));
        }
      } catch (error) {
        if (!aborted) {
          console.error('加载任务规则失败:', error);
          setProcRules([]);
          setReconRules([]);
        }
      }
    };

    void loadTaskRules();
    return () => {
      aborted = true;
    };
  }, [authToken, rulesVersion]);

  const uploadProcRules = useMemo(
    () => procRules.filter((rule) => ruleSupportsEntryMode(rule, 'upload')),
    [procRules],
  );
  const uploadReconRules = useMemo(
    () => reconRules.filter((rule) => ruleSupportsEntryMode(rule, 'upload')),
    [reconRules],
  );
  const datasetReconRules = useMemo(
    () => reconRules.filter((rule) => ruleSupportsEntryMode(rule, 'dataset')),
    [reconRules],
  );

  useEffect(() => {
    if (authToken) return;
    if (panelView !== 'data-connections') return;
    if (authCallbackPayload) return;
    setPanelView('conversation');
  }, [panelView, authToken, authCallbackPayload]);

  useEffect(() => {
    const url = new URL(window.location.href);
    if (panelView === 'data-connections') {
      url.searchParams.set('section', 'data-connections');
    } else {
      url.searchParams.delete('section');
      [
        'platform_auth_status',
        'platform_code',
        'platform_auth_message',
        'status',
        'platform',
        'message',
        'shop_name',
        'pending_authorization_id',
        'claim_code',
      ].forEach((key) => url.searchParams.delete(key));
    }
    window.history.replaceState({}, '', `${url.pathname}${url.search}${url.hash}`);
  }, [panelView]);

  useEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: 'auto' });
  }, [panelView, selectedTask?.rule_code, activeConvId]);

  useLayoutEffect(() => {
    if (isLoginModalOpen) {
      return;
    }

    const clearStaleBackdrop = () => {
      clearResidualBlockingBackdrops();
    };

    clearStaleBackdrop();
    const rafId = window.requestAnimationFrame(clearStaleBackdrop);
    const timerId = window.setTimeout(clearStaleBackdrop, 120);
    const laterTimerId = window.setTimeout(clearStaleBackdrop, 600);

    const handlePageShow = () => {
      clearStaleBackdrop();
    };
    window.addEventListener('pageshow', handlePageShow);

    return () => {
      window.cancelAnimationFrame(rafId);
      window.clearTimeout(timerId);
      window.clearTimeout(laterTimerId);
      window.removeEventListener('pageshow', handlePageShow);
    };
  }, [isLoginModalOpen, authToken, currentUser]);

  // 保存当前会话状态到 localStorage（游客用 guest 存储，已登录用 active/id）
  useEffect(() => {
    if (isGuest) {
      const conv = conversations.find((c) => c.id === activeConvId)
        || (pendingNewConvRef.current?.id === activeConvId ? pendingNewConvRef.current : null);
      if (conv) {
        localStorage.setItem(STORAGE_KEY_GUEST_CONV, serializeGuestConv(conv));
        console.log('[localStorage] 保存游客对话:', activeConvId);
      }
    } else {
      const isNewConv = pendingNewConvRef.current?.id === activeConvId;
      console.log('[localStorage] 检查保存条件:', {
        isNewConv,
        activeConvId,
        pendingNewConvId: pendingNewConvRef.current?.id,
      });
      if (isNewConv) {
        localStorage.setItem(STORAGE_KEY_IS_NEW_CONV, 'true');
        localStorage.removeItem(STORAGE_KEY_ACTIVE_CONV);
        console.log('[localStorage] 标记为新对话，不保存 activeConvId');
      } else if (activeConvId) {
        localStorage.setItem(STORAGE_KEY_ACTIVE_CONV, activeConvId);
        localStorage.setItem(STORAGE_KEY_IS_NEW_CONV, 'false');
        console.log('[localStorage] ✅ 保存 activeConvId:', activeConvId);
      }
    }
  }, [isGuest, activeConvId, conversations]);

  // ── 服务器会话管理（需在 handleLoginSuccess 之前，供其使用）──────────────────────────────────────────
  const {
    serverConversations,
    isLoading: isLoadingConversations,
    loadConversations,
    loadConversation,
    deleteConversation: deleteServerConversation,
    clearCache: clearConversationsCache,
  } = useConversations({ authToken });

  const convIdMapRef = useRef<Map<string, string>>(new Map());

  // ── 登录成功处理 ──────────────────────────────────────────────
  const handleLoginSuccess = useCallback(async (user: { username: string; userId: string }) => {
    const newToken = localStorage.getItem('tally_auth_token') || localStorage.getItem('finflux_auth_token');
    if (newToken) {
      setAuthToken(newToken);
    }
    setCurrentUser({ username: user.username, id: user.userId });

    localStorage.removeItem('pending_rule_name');
    localStorage.removeItem('pending_source_rule_id');
    localStorage.removeItem('pending_rule_id');
    localStorage.removeItem(STORAGE_KEY_GUEST_CONV);
    localStorage.removeItem(STORAGE_KEY_ACTIVE_CONV);
    localStorage.removeItem(STORAGE_KEY_IS_NEW_CONV);

    setIsLoginModalOpen(false);
    // 清除游客对话缓存，不保存为登录后会话
    clearConversationsCache();
    localStorage.removeItem(STORAGE_KEY_GUEST_CONV);
    convIdMapRef.current.clear();
    setConversations([]);
    setIsLoading(false);
    setTasks([]);
    setUploadedFiles([]);
    setTaskResult(null);
    setWaitingForFileUpload(false);
    if (authCallbackPayload) {
      setSelectedDataConnectionView('data_sources');
      setSelectedDataSourceKind('platform_oauth');
      setPanelView('data-connections');
    }
    // 标记刚登录，加载会话列表后选择最近会话
    hasLoadedInitialConvRef.current = false;
    justLoggedInRef.current = true;
    void loadConversations();
  }, [authCallbackPayload, clearConversationsCache, loadConversations]);

  // 追踪对账任务状态（用于在任务完成时删除"任务启动"消息）
  const taskStartedRef = useRef<Map<string, boolean>>(new Map());
  
  // 追踪是否刚刚登录（用于在会话列表加载后自动选择最新会话）
  const justLoggedInRef = useRef(false);
  // 追踪登录时的会话ID（本地ID和服务器ID，用于登录成功后清除）
  const loginConvIdRef = useRef<{ localId: string | null; serverId: string | null }>({ localId: null, serverId: null });
  // 追踪是否已加载初始会话（用于防止刷新时重复加载）
  const hasLoadedInitialConvRef = useRef<boolean>(false);

  const resetToGuestWorkspace = useCallback(() => {
    const newConv = createConversation();

    clearConversationsCache();
    convIdMapRef.current.clear();
    loginConvIdRef.current = { localId: null, serverId: null };
    justLoggedInRef.current = false;
    hasLoadedInitialConvRef.current = false;
    taskStartedRef.current.clear();
    nodeStatusMessageIdsRef.current.clear();
    pendingConvIdRef.current = null;
    pendingSendConvRef.current = null;
    pendingNewConvRef.current = newConv;

    localStorage.removeItem(STORAGE_KEY_ACTIVE_CONV);
    localStorage.removeItem(STORAGE_KEY_IS_NEW_CONV);
    localStorage.setItem(STORAGE_KEY_GUEST_CONV, serializeGuestConv(newConv));

    setConversations([]);
    setActiveConvId(newConv.id);
    setIsLoadingConversation(false);
    setIsLoading(false);
    setWaitingForFileUpload(false);
    streamingMessageIdRef.current = null;
    setStreamingMessageId(null);
    setTasks([]);
    setUploadedFiles([]);
    setTaskResult(null);
    setHiddenConversationIds([]);
    setPanelView('conversation');
    setReconWorkspaceMode('upload');
    setReconExecutionMode('upload');
  }, [clearConversationsCache]);

  // 登录成功后，等会话列表加载完成，选中最近对话（不创建新对话）
  useEffect(() => {
    console.log('[登录选择对话] effect触发', {
      authToken: !!authToken,
      justLoggedIn: justLoggedInRef.current,
      isLoadingConversations,
      serverConversationsLength: serverConversations.length,
    });
    // 未登录时不处理
    if (!authToken) return;
    // 未标记刚登录时不处理
    if (!justLoggedInRef.current) return;
    
    // 等待会话列表加载完成：
    // 1. 如果正在加载，等待
    // 2. 如果刚登录但还未开始加载（serverConversations为空），也等待
    if (isLoadingConversations || serverConversations.length === 0) return;

    console.log('[登录选择对话] 准备加载对话, serverConversations=', serverConversations);
    if (serverConversations.length > 0) {
      justLoggedInRef.current = false;
      pendingNewConvRef.current = null;
      const latestConv = serverConversations[0];
      console.log('[登录选择对话] 加载最近对话:', latestConv.id, latestConv.title);
      setIsLoadingConversation(true);
      loadConversation(latestConv.id).then((conv) => {
        if (conv) {
          setConversations([conv]);
          setActiveConvId(conv.id);
        } else {
          setActiveConvId(latestConv.id);
        }
        setIsLoadingConversation(false);
      });
    } else {
      // 无历史对话时才创建新对话（有历史时始终选中最近一个）
      console.log('[登录选择对话] 无历史对话，创建新对话');
      justLoggedInRef.current = false;
      const newConv = createConversation();
      pendingNewConvRef.current = newConv;
      setActiveConvId(newConv.id);
      loginConvIdRef.current = { localId: null, serverId: null };
    }
  }, [authToken, serverConversations, isLoadingConversations, loadConversation]);
  
  // 刷新页面时：优先恢复已保存会话；否则选最近历史；仅在完全没有历史时创建新对话
  useEffect(() => {
    console.log('[刷新加载] effect触发', {
      hasLoaded: hasLoadedInitialConvRef.current,
      authToken: !!authToken,
      activeId: initialState.activeId,
      serverConversationsCount: serverConversations.length,
      isLoadingConversations,
    });

    if (hasLoadedInitialConvRef.current) {
      console.log('[刷新加载] 跳过：已加载过');
      return;
    }

    if (!authToken || isLoadingConversations) {
      console.log('[刷新加载] 跳过：等待认证或列表加载完成');
      return;
    }

    if (serverConversations.length === 0) {
      console.log('[刷新加载] 无历史对话，创建新对话');
      hasLoadedInitialConvRef.current = true;
      const newConv = createConversation();
      pendingNewConvRef.current = newConv;
      setActiveConvId(newConv.id);
      return;
    }

    const savedConvId = initialState.activeId;
    if (!savedConvId) {
      console.log('[刷新加载] 未保存活动会话，切换到最近对话');
      hasLoadedInitialConvRef.current = true;
      pendingNewConvRef.current = null;
      setActiveConvId(serverConversations[0].id);
      return;
    }

    const savedConvExists = serverConversations.some((c) => c.id === savedConvId);
    console.log('[刷新加载] savedConvExists:', savedConvExists, 'activeId:', savedConvId);

    if (savedConvExists) {
      console.log('[刷新加载] 开始加载对话:', savedConvId);
      hasLoadedInitialConvRef.current = true;
      pendingNewConvRef.current = null;
      setActiveConvId(savedConvId);

      setIsLoadingConversation(true);
      loadConversation(savedConvId)
        .then((conv) => {
          console.log('[刷新加载] 加载完成，消息数:', conv?.messages.length || 0);
          if (conv) {
            setConversations((prev) => {
              const existing = prev.find((c) => c.id === savedConvId);
              if (existing) {
                return prev.map((c) =>
                  c.id === savedConvId
                    ? { ...c, ...conv, taskContext: conv.taskContext ?? null }
                    : c
                );
              } else {
                return [conv, ...prev];
              }
            });
          }
          setIsLoadingConversation(false);
        })
        .catch((err) => {
          console.error('[刷新加载] 加载对话失败:', err);
          setIsLoadingConversation(false);
          if (serverConversations.length > 0) {
            console.log('[刷新加载] 降级到第一个对话:', serverConversations[0].id);
            setActiveConvId(serverConversations[0].id);
          }
        });
    } else {
      console.log('[刷新加载] savedConvId不存在，切换到最新对话');
      hasLoadedInitialConvRef.current = true;
      pendingNewConvRef.current = null;
      const latestConv = serverConversations[0];
      if (latestConv) {
        console.log('[刷新加载] 切换到:', latestConv.id);
        setActiveConvId(latestConv.id);
      }
    }
  }, [
    serverConversations,
    loadConversation,
    authToken,
    isLoadingConversations,
  ]);

  // ── 加载和中断状态 ────────────────────────────────────────
  const [isLoading, setIsLoading] = useState(false);
  const [, setWaitingForFileUpload] = useState(false);

  // 运行中的会话集合（按会话隔离 loading 状态）。全局 isLoading 无法区分是哪个
  // 会话在跑：切走后输入框仍显示"运行中"、切回后 spinner 又消失、不同会话状态互相串。
  // 显示层一律用 runningConvIds.has(activeConvId) 派生当前会话是否在运行。
  const [runningConvIds, setRunningConvIds] = useState<ReadonlySet<string>>(() => new Set());
  const markConversationRunning = useCallback((conversationId: string, running: boolean) => {
    setRunningConvIds((prev) => {
      if (running === prev.has(conversationId)) return prev;
      const next = new Set(prev);
      if (running) next.add(conversationId);
      else next.delete(conversationId);
      return next;
    });
  }, []);

  // ── 流式输出状态 ──────────────────────────────────────────
  const [streamingMessageId, setStreamingMessageId] = useState<string | null>(null);
  const streamingMessageIdRef = useRef<string | null>(null);
  const nodeStatusMessageIdsRef = useRef<Map<string, string>>(new Map());
  const enterpriseAiChatSessionIdsRef = useRef<Map<string, string>>(new Map());
  const enterpriseAiAnswerBuffersRef = useRef<Map<string, string>>(new Map());
  const enterpriseAiAbortControllersRef = useRef<Map<string, AbortController>>(new Map());
  const enterpriseAiCurrentStageRef = useRef<Map<string, {
    nodeName: string;
    stage: EnterpriseAiStage;
    text: string;
    label: string;
    hasSpecificProgress: boolean;
  }>>(new Map());
  const enterpriseAiStageCounterRef = useRef(0);

  // ── 响应目标会话追踪 ───────────────────────────────────────
  const pendingConvIdRef = useRef<string | null>(null);
  /** 无对话时发送的第一条消息：暂存会话，供 conversation_created 早于 state 更新时使用 */
  const pendingSendConvRef = useRef<{ threadId: string; conv: Conversation } | null>(null);

  // ── 任务和文件 ────────────────────────────────────────────
  // TODO: 这些状态变量用于任务面板功能，目前仅使用 setter
  const [tasks, setTasks] = useState<Task[]>([]);
  const [uploadedFiles, setUploadedFiles] = useState<UploadedFile[]>([]);
  const [taskResult, setTaskResult] = useState<Record<string, unknown> | null>(
    null
  );
  void tasks; void uploadedFiles; void taskResult;

  // ── 辅助函数：追加消息 ───────────────────────────────────
  const appendMessage = useCallback(
    (msg: Message) => {
      setConversations((prev) =>
        prev.map((c) =>
          c.id === activeConvId
            ? {
                ...c,
                messages: [...c.messages, msg],
                updatedAt: new Date(),
                title:
                  c.messages.length === 0 && msg.role === 'user'
                    ? buildConversationTitle({
                        text: msg.content,
                        attachments: msg.attachments,
                        taskContext: c.taskContext ?? null,
                        date: msg.timestamp,
                      })
                    : c.title,
              }
            : c
        )
      );
    },
    [activeConvId]
  );

  const makeNodeStatusKey = useCallback((conversationId: string, nodeName: string) => {
    return `${conversationId}::${nodeName}`;
  }, []);

  const upsertRunningNodeMessage = useCallback((
    conversationId: string,
    nodeName: string,
    label: string,
    detail?: string,
  ) => {
    const key = makeNodeStatusKey(conversationId, nodeName);
    const existingId = nodeStatusMessageIdsRef.current.get(key);
    const messageId = existingId || generateId();

    nodeStatusMessageIdsRef.current.set(key, messageId);

    setConversations((prev) =>
      prev.map((conversation) => {
        if (conversation.id !== conversationId) return conversation;

        const existingIndex = conversation.messages.findIndex((message) => message.id === messageId);
        const nextMessage: Message = {
          id: messageId,
          role: 'assistant',
          content: '',
          timestamp: new Date(),
          nodeName,
          nodeStatus: 'running',
          nodeLabel: label,
          nodeDetail: detail,
        };

        if (existingIndex >= 0) {
          const updated = [...conversation.messages];
          updated[existingIndex] = {
            ...updated[existingIndex],
            ...nextMessage,
            timestamp: updated[existingIndex].timestamp,
          };
          return { ...conversation, messages: updated, updatedAt: new Date() };
        }

        return {
          ...conversation,
          messages: [...conversation.messages, nextMessage],
          updatedAt: new Date(),
        };
      }),
    );
  }, [makeNodeStatusKey]);

  const completeNodeMessage = useCallback((
    conversationId: string,
    nodeName: string,
    content: string,
    label?: string,
  ) => {
    const key = makeNodeStatusKey(conversationId, nodeName);
    const existingId = nodeStatusMessageIdsRef.current.get(key);
    if (existingId) {
      nodeStatusMessageIdsRef.current.delete(key);
    }

    const resolvedId = existingId || generateId();

    setConversations((prev) =>
      prev.map((conversation) => {
        if (conversation.id !== conversationId) return conversation;

        const existingIndex = conversation.messages.findIndex((message) => message.id === resolvedId);
        const nextMessage: Message = {
          id: resolvedId,
          role: 'assistant',
          content,
          timestamp: new Date(),
          nodeName,
          nodeStatus: 'completed',
          nodeLabel: label,
        };

        if (existingIndex >= 0) {
          const updated = [...conversation.messages];
          updated[existingIndex] = {
            ...updated[existingIndex],
            ...nextMessage,
          };
          return { ...conversation, messages: updated, updatedAt: new Date() };
        }

        return {
          ...conversation,
          messages: [...conversation.messages, nextMessage],
          updatedAt: new Date(),
        };
      }),
    );
  }, [makeNodeStatusKey]);

  const clearRunningNodeMessages = useCallback((conversationId: string) => {
    setConversations((prev) =>
      prev.map((conversation) => {
        if (conversation.id !== conversationId) return conversation;
        return {
          ...conversation,
          messages: conversation.messages.map((message) =>
            message.nodeStatus === 'running'
              ? { ...message, nodeStatus: 'completed', content: message.content || `已结束：${message.nodeLabel || '当前步骤'}` }
              : message,
          ),
          updatedAt: new Date(),
        };
      }),
    );

    Array.from(nodeStatusMessageIdsRef.current.keys())
      .filter((key) => key.startsWith(`${conversationId}::`))
      .forEach((key) => nodeStatusMessageIdsRef.current.delete(key));
  }, []);

  const appendEnterpriseAiAssistantMessage = useCallback((
    conversationId: string,
    text: string,
    renderContext?: Message['renderContext'],
    attachments?: MessageAttachment[],
  ) => {
    const safeText = sanitizeEnterpriseAiText(text);
    if (!safeText && !attachments?.length) return;
    setConversations((prev) =>
      prev.map((conversation) =>
        conversation.id === conversationId
          ? {
              ...conversation,
              messages: [
                ...conversation.messages,
                {
                  id: generateId(),
                  role: 'assistant',
                  content: safeText,
                  timestamp: new Date(),
                  renderContext,
                  attachments,
                },
              ],
              updatedAt: new Date(),
            }
          : conversation,
      ),
    );
  }, []);

  const removeNodeMessage = useCallback((conversationId: string, nodeName: string) => {
    const key = makeNodeStatusKey(conversationId, nodeName);
    const existingId = nodeStatusMessageIdsRef.current.get(key);
    if (!existingId) return;

    nodeStatusMessageIdsRef.current.delete(key);
    setConversations((prev) =>
      prev.map((conversation) =>
        conversation.id === conversationId
          ? {
              ...conversation,
              messages: conversation.messages.filter((message) => message.id !== existingId),
              updatedAt: new Date(),
            }
          : conversation,
      ),
    );
  }, [makeNodeStatusKey]);

  const getEnterpriseAiChatSessionId = useCallback((conversationId: string): string => {
    const existing = enterpriseAiChatSessionIdsRef.current.get(conversationId);
    if (existing) return existing;

    const conversation = conversations.find((item) => item.id === conversationId)
      || (pendingNewConvRef.current?.id === conversationId ? pendingNewConvRef.current : null);
    const sessionId = conversation?.enterpriseAiChatSessionId || `chat-${conversationId}`.slice(0, 128);
    enterpriseAiChatSessionIdsRef.current.set(conversationId, sessionId);
    return sessionId;
  }, [conversations]);

  const clearEnterpriseAiCurrentStage = useCallback((conversationId: string) => {
    const current = enterpriseAiCurrentStageRef.current.get(conversationId);
    if (!current) return;

    enterpriseAiCurrentStageRef.current.delete(conversationId);
    removeNodeMessage(conversationId, current.nodeName);
  }, [removeNodeMessage]);

  const completeEnterpriseAiCurrentStage = useCallback((conversationId: string, content?: string) => {
    const current = enterpriseAiCurrentStageRef.current.get(conversationId);
    if (!current) return;

    enterpriseAiCurrentStageRef.current.delete(conversationId);
    if (!current.hasSpecificProgress && !content?.trim()) {
      removeNodeMessage(conversationId, current.nodeName);
      return;
    }

    completeNodeMessage(
      conversationId,
      current.nodeName,
      content?.trim() || current.text,
      current.label,
    );
  }, [completeNodeMessage, removeNodeMessage]);

  const appendEnterpriseAiProgressMessage = useCallback((conversationId: string, text: string) => {
    const safeText = sanitizeEnterpriseAiText(text);
    if (!safeText) return;

    const current = enterpriseAiCurrentStageRef.current.get(conversationId);
    if (current) {
      const isSpecific = isSpecificEnterpriseAiProgressText(safeText);
      if (current.hasSpecificProgress && !isSpecific) {
        return;
      }
      const displayText = formatEnterpriseAiProgressText(safeText);
      const label = formatEnterpriseAiNodeLabel(displayText);
      upsertRunningNodeMessage(
        conversationId,
        current.nodeName,
        label,
        '',
      );
      enterpriseAiCurrentStageRef.current.set(conversationId, {
        ...current,
        text: displayText,
        label,
        hasSpecificProgress: current.hasSpecificProgress || isSpecific,
      });
      return;
    }

    appendEnterpriseAiAssistantMessage(conversationId, safeText);
  }, [
    appendEnterpriseAiAssistantMessage,
    upsertRunningNodeMessage,
  ]);

  const finishEnterpriseAiRun = useCallback((conversationId: string) => {
    completeEnterpriseAiCurrentStage(conversationId);
    const finalAnswer = enterpriseAiAnswerBuffersRef.current.get(conversationId) || '';
    enterpriseAiAnswerBuffersRef.current.delete(conversationId);
    appendEnterpriseAiAssistantMessage(conversationId, finalAnswer, 'enterprise_ai_final_answer');
    markConversationRunning(conversationId, false);
    setIsLoading(false);
    setWaitingForFileUpload(false);
    streamingMessageIdRef.current = null;
    setStreamingMessageId(null);
    pendingConvIdRef.current = null;
    pendingSendConvRef.current = null;
  }, [
    appendEnterpriseAiAssistantMessage,
    completeEnterpriseAiCurrentStage,
    markConversationRunning,
  ]);

  const remapNodeStatusConversationId = useCallback((fromConversationId: string, toConversationId: string) => {
    if (!fromConversationId || !toConversationId || fromConversationId === toConversationId) {
      return;
    }

    const remapped = new Map<string, string>();
    nodeStatusMessageIdsRef.current.forEach((messageId, key) => {
      if (key.startsWith(`${fromConversationId}::`)) {
        remapped.set(key.replace(`${fromConversationId}::`, `${toConversationId}::`), messageId);
        return;
      }
      remapped.set(key, messageId);
    });
    nodeStatusMessageIdsRef.current = remapped;
  }, []);

  const promoteEnterpriseAiConversation = useCallback((
    fromConversationId: string,
    toConversationId: string,
    chatSessionId: string,
  ) => {
    if (!toConversationId || fromConversationId === toConversationId) {
      if (chatSessionId) {
        enterpriseAiChatSessionIdsRef.current.set(fromConversationId, chatSessionId);
      }
      return;
    }

    if (chatSessionId) {
      enterpriseAiChatSessionIdsRef.current.set(toConversationId, chatSessionId);
    }
    remapNodeStatusConversationId(fromConversationId, toConversationId);
    setConversations((prev) => {
      const source = prev.find((conversation) => conversation.id === fromConversationId);
      if (!source) {
        return prev.map((conversation) =>
          conversation.id === toConversationId
            ? { ...conversation, enterpriseAiChatSessionId: chatSessionId || conversation.enterpriseAiChatSessionId }
            : conversation,
        );
      }

      return [
        {
          ...source,
          id: toConversationId,
          enterpriseAiChatSessionId: chatSessionId || source.enterpriseAiChatSessionId,
        },
        ...prev.filter((conversation) =>
          conversation.id !== fromConversationId && conversation.id !== toConversationId
        ),
      ];
    });
    setHiddenConversationIds((prev) => prev.filter((id) => id !== toConversationId));
    setActiveConvId((current) => current === fromConversationId ? toConversationId : current);
    if (pendingNewConvRef.current?.id === fromConversationId) {
      pendingNewConvRef.current = {
        ...pendingNewConvRef.current,
        id: toConversationId,
        enterpriseAiChatSessionId: chatSessionId,
      };
    }
    if (pendingConvIdRef.current === fromConversationId) {
      pendingConvIdRef.current = toConversationId;
    }
  }, [remapNodeStatusConversationId]);

  const handleEnterpriseAiStreamEvent = useCallback((
    conversationId: string,
    event: EnterpriseAiStreamEvent,
  ) => {
    if (event.type === 'stage' && event.stage) {
      const stage = event.stage as EnterpriseAiStage;
      if (stage === 'done') {
        finishEnterpriseAiRun(conversationId);
        return;
      }
      const current = enterpriseAiCurrentStageRef.current.get(conversationId);
      if (current?.stage === stage) {
        return;
      }
      completeEnterpriseAiCurrentStage(conversationId);
      const stageText = getEnterpriseAiStageText(stage, event.text);
      const nodeName = `${ENTERPRISE_AI_PROGRESS_NODE}_${stage}_${enterpriseAiStageCounterRef.current++}`;
      const label = formatEnterpriseAiNodeLabel(stageText);
      upsertRunningNodeMessage(
        conversationId,
        nodeName,
        label,
        '',
      );
      enterpriseAiCurrentStageRef.current.set(conversationId, {
        nodeName,
        stage,
        text: stageText,
        label,
        hasSpecificProgress: false,
      });
      return;
    }

    if (event.type === 'assistant_delta' && event.text) {
      const classified = classifyEnterpriseAiDelta(event.text);
      if (!classified) return;
      if (classified.kind === 'progress') {
        appendEnterpriseAiProgressMessage(conversationId, classified.text);
      } else {
        enterpriseAiAnswerBuffersRef.current.set(
          conversationId,
          (enterpriseAiAnswerBuffersRef.current.get(conversationId) || '') + classified.text,
        );
      }
      return;
    }

    if (event.type === 'artifact') {
      const attachment = enterpriseAiArtifactEventToAttachment(event);
      if (attachment) {
        appendEnterpriseAiAssistantMessage(
          conversationId,
          '文件已生成，可下载。',
          undefined,
          [attachment],
        );
      }
      return;
    }

    if (event.type === 'trace') {
      const progressUpdate = enterpriseAiTraceEventToProgressUpdate(event);
      const current = enterpriseAiCurrentStageRef.current.get(conversationId);
      if (progressUpdate && current) {
        if (current.hasSpecificProgress && !progressUpdate.specific) {
          return;
        }
        upsertRunningNodeMessage(
          conversationId,
          current.nodeName,
          progressUpdate.label,
          progressUpdate.detail,
        );
        enterpriseAiCurrentStageRef.current.set(conversationId, {
          ...current,
          text: progressUpdate.detail,
          label: progressUpdate.label,
          hasSpecificProgress: current.hasSpecificProgress || progressUpdate.specific,
        });
      }
      return;
    }

    if (event.type === 'done') {
      finishEnterpriseAiRun(conversationId);
      if (event.session_id) {
        promoteEnterpriseAiConversation(
          conversationId,
          event.session_id,
          event.chat_session_id || getEnterpriseAiChatSessionId(conversationId),
        );
      }
      void loadConversations();
      return;
    }

    if (event.type === 'error') {
      clearEnterpriseAiCurrentStage(conversationId);
      enterpriseAiAnswerBuffersRef.current.delete(conversationId);
      markConversationRunning(conversationId, false);
      setIsLoading(false);
      streamingMessageIdRef.current = null;
      setStreamingMessageId(null);
      setConversations((prev) =>
        prev.map((conversation) =>
          conversation.id === conversationId
            ? {
                ...conversation,
                messages: [
                  ...conversation.messages,
                  {
                    id: generateId(),
                    role: 'system',
                    content: sanitizeEnterpriseAiText(event.message || '企业 AI 助手执行失败，请稍后重试。'),
                    timestamp: new Date(),
                    action: 'info',
                    actionDetail: '处理出错',
                    actionDone: true,
                  },
                ],
                updatedAt: new Date(),
              }
            : conversation,
        ),
      );
    }
  }, [
    appendEnterpriseAiProgressMessage,
    clearEnterpriseAiCurrentStage,
    completeEnterpriseAiCurrentStage,
    enterpriseAiTraceEventToProgressUpdate,
    finishEnterpriseAiRun,
    getEnterpriseAiChatSessionId,
    loadConversations,
    markConversationRunning,
    promoteEnterpriseAiConversation,
    upsertRunningNodeMessage,
  ]);

  const runEnterpriseAiMessage = useCallback(async (
    conversationId: string,
    text: string,
    attachments?: MessageAttachment[],
  ) => {
    if (!authToken) {
      setLoginModalTitleHint('登录后使用老板问数');
      setIsLoginModalOpen(true);
      setIsLoading(false);
      return;
    }

    // 同一会话若已有在跑的 run，先中止旧的再起新的：否则旧 stream 不会停，
    // 它的 done 仍会追加一次最终答案，叠加新 run 的答案 → 同一问题出现两次答案。
    enterpriseAiAbortControllersRef.current.get(conversationId)?.abort();
    const abortController = new AbortController();
    enterpriseAiAbortControllersRef.current.set(conversationId, abortController);
    markConversationRunning(conversationId, true);
    pendingConvIdRef.current = conversationId;
    clearEnterpriseAiCurrentStage(conversationId);
    enterpriseAiAnswerBuffersRef.current.set(conversationId, '');
    streamingMessageIdRef.current = null;
    setStreamingMessageId(null);
    setIsLoading(true);

    try {
      await streamEnterpriseAiChat({
        authToken,
        chatSessionId: getEnterpriseAiChatSessionId(conversationId),
        message: text,
        attachments,
        signal: abortController.signal,
        onEvent: (event) => handleEnterpriseAiStreamEvent(conversationId, event),
        onError: (error) => {
          handleEnterpriseAiStreamEvent(conversationId, {
            type: 'error',
            message: error.message,
          });
        },
        onDone: () => {
          if (
            enterpriseAiAnswerBuffersRef.current.has(conversationId) ||
            enterpriseAiCurrentStageRef.current.has(conversationId)
          ) {
            finishEnterpriseAiRun(conversationId);
            void loadConversations();
          }
        },
      });
    } catch (error) {
      handleEnterpriseAiStreamEvent(conversationId, {
        type: 'error',
        message: error instanceof Error ? error.message : '企业 AI 助手执行失败，请稍后重试。',
      });
    } finally {
      // 只有仍是"当前 run"时才清 loading：被停止(条目已删)或被新 run 替换时，
      // loading 状态归属已转移，这里不能动，否则会清掉新 run 的 spinner。
      if (enterpriseAiAbortControllersRef.current.get(conversationId) === abortController) {
        enterpriseAiAbortControllersRef.current.delete(conversationId);
        markConversationRunning(conversationId, false);
        setIsLoading(false);
      }
    }
  }, [
    authToken,
    getEnterpriseAiChatSessionId,
    clearEnterpriseAiCurrentStage,
    finishEnterpriseAiRun,
    handleEnterpriseAiStreamEvent,
    loadConversations,
    markConversationRunning,
  ]);

  // 停止当前会话正在运行的企业 AI 分析（发送闸门的逃生通道：
  // 上一条还在跑时用户可以停止它再发新消息，而不是被静默丢弃）。
  const stopEnterpriseAiRun = useCallback((conversationId: string) => {
    const controller = enterpriseAiAbortControllersRef.current.get(conversationId);
    if (!controller) {
      return;
    }
    controller.abort();
    enterpriseAiAbortControllersRef.current.delete(conversationId);
    markConversationRunning(conversationId, false);
    clearEnterpriseAiCurrentStage(conversationId);
    enterpriseAiAnswerBuffersRef.current.delete(conversationId);
    setIsLoading(false);
    setConversations((prev) =>
      prev.map((conversation) =>
        conversation.id === conversationId
          ? {
              ...conversation,
              messages: [
                ...conversation.messages,
                {
                  id: generateId(),
                  role: 'system' as const,
                  content: '已停止本次分析。',
                  timestamp: new Date(),
                  action: 'info' as const,
                  actionDetail: '已停止',
                  actionDone: true,
                },
              ],
              updatedAt: new Date(),
            }
          : conversation,
      ),
    );
  }, [clearEnterpriseAiCurrentStage, markConversationRunning]);

  // ── WebSocket ─────────────────────────────────────────────
  const handleWsMessage = useCallback(
    (data: WsOutgoing) => {
      const targetConvId = pendingConvIdRef.current || activeConvId;
      switch (data.type) {
        case 'node_status':
          setIsLoading(false);
          streamingMessageIdRef.current = null;
          setStreamingMessageId(null);
          if (data.node && data.status === 'running') {
            upsertRunningNodeMessage(
              targetConvId,
              data.node,
              data.label || data.content || '处理中',
              data.detail,
            );
          } else if (data.node && data.status === 'completed') {
            completeNodeMessage(
              targetConvId,
              data.node,
              data.content || '当前节点已完成',
              data.label,
            );
          }
          break;

        case 'stream':
          // 流式输出：逐步更新消息内容
          setIsLoading(false);
          {
            const streamMessageId = streamingMessageIdRef.current || generateId();
            if (streamingMessageIdRef.current !== streamMessageId) {
              streamingMessageIdRef.current = streamMessageId;
              setStreamingMessageId(streamMessageId);
            }

            setConversations((prev) =>
              prev.map((c) => {
                if (c.id !== targetConvId) return c;

                // 查找或创建流式消息
                const existingMsgIndex = c.messages.findIndex(
                  (m) => m.id === streamMessageId
                );

                if (existingMsgIndex >= 0) {
                  // 累积内容
                  const updatedMessages = [...c.messages];
                  updatedMessages[existingMsgIndex] = {
                    ...updatedMessages[existingMsgIndex],
                    content: updatedMessages[existingMsgIndex].content + (data.content || ''),
                  };
                  return {
                    ...c,
                    messages: updatedMessages,
                    updatedAt: new Date(),
                  };
                } else {
                  // 创建新的流式消息
                  return {
                    ...c,
                    messages: [
                      ...c.messages,
                      {
                        id: streamMessageId,
                        role: 'assistant' as const,
                        content: data.content || '',
                        timestamp: new Date(),
                      },
                    ],
                    updatedAt: new Date(),
                  };
                }
              })
            );
          }
          break;
        
        case 'message': {
          setIsLoading(false);
          const currentStreamingId = streamingMessageIdRef.current;
          streamingMessageIdRef.current = null;
          setStreamingMessageId(null); // 完整消息，清除流式状态
          const newContent = data.content || '';
          
          // 检测是否是对账任务启动消息
          const isTaskStarted = /^🚀 对账任务已启动/.test(newContent);
          
          setConversations((prev) =>
            prev.map((c) => {
              if (c.id !== targetConvId) return c;
              
              let filteredMessages = c.messages;
              
              // 如果之前有任务启动消息标记，现在收到新消息时删除启动消息
              // 但如果是自己刚收到的任务启动消息，则不删除
              if (taskStartedRef.current.get(targetConvId) && !isTaskStarted) {
                filteredMessages = c.messages.filter(
                  (m) => !(m.role === 'assistant' && /^🚀 对账任务已启动/.test(m.content))
                );
                taskStartedRef.current.delete(targetConvId);
              }
              
              // 如果当前消息是任务启动消息，设置标记（下次收到新消息时删除）
              if (isTaskStarted) {
                taskStartedRef.current.set(targetConvId, true);
              }
              
              // 检查是否有正在流式输出的消息，如果有则更新它而不是创建新消息
              if (currentStreamingId) {
                const streamingIndex = filteredMessages.findIndex((m) => m.id === currentStreamingId);
                if (streamingIndex >= 0) {
                  // 更新现有的流式消息
                  const updatedMessages = [...filteredMessages];
                  updatedMessages[streamingIndex] = {
                    ...updatedMessages[streamingIndex],
                    content: newContent,
                  };
                  return { ...c, messages: updatedMessages, updatedAt: new Date() };
                }
              }
              
              const lastMsg = filteredMessages[filteredMessages.length - 1];
              const isLastSaving =
                lastMsg?.role === 'assistant' &&
                /^正在保存\.*$/.test(String(lastMsg.content || '').trim());
              const messages = isLastSaving
                ? [...filteredMessages.slice(0, -1), { id: generateId(), role: 'assistant' as const, content: newContent, timestamp: new Date() }]
                : [...filteredMessages, { id: generateId(), role: 'assistant' as const, content: newContent, timestamp: new Date() }];
              return { ...c, messages, updatedAt: new Date() };
            })
          );

          // 尝试从 AI 消息中解析任务
          parseTasksFromMessage(newContent);
          break;
        }

        case 'interrupt': {
          setIsLoading(false);
          const payload = data.payload || {};
          const question = (payload.question as string) || '';
          const hint = (payload.hint as string) || '';
          const step = (payload.step as string) || '';
          
          // 只在创建规则流程（有step字段）时显示 interrupt 消息
          // 使用已有规则时（无step字段）不显示，避免重复提示
          if (step && question) {
            let content = question;
            if (hint) {
              content += `\n\n${hint}`;
            }
            
            setConversations((prev) =>
              prev.map((c) =>
                c.id === targetConvId
                  ? {
                      ...c,
                      messages: [
                        ...c.messages,
                        {
                          id: generateId(),
                          role: 'assistant' as const,
                          content,
                          timestamp: new Date(),
                        },
                      ],
                      updatedAt: new Date(),
                    }
                  : c
              )
            );
          }
          
          // 标记等待用户回复
          setWaitingForFileUpload(true);
          pendingConvIdRef.current = null;
          break;
        }

        case 'done':
          setIsLoading(false);
          setWaitingForFileUpload(false);
          streamingMessageIdRef.current = null;
          setStreamingMessageId(null); // 清除流式状态
          clearRunningNodeMessages(targetConvId);
          pendingConvIdRef.current = null;
          pendingSendConvRef.current = null; // 响应完成，清除无对话发送的暂存
          break;

        case 'auth':
          // 登录/注册成功，保存 token
          if (data.token) {
            setAuthToken(data.token);
            localStorage.setItem('tally_auth_token', data.token);
            if (data.user) {
              setCurrentUser(data.user);
              localStorage.setItem('tally_current_user', JSON.stringify(data.user));
            }
            // 记录登录时的会话ID（本地ID），标记需要在会话列表加载后选择最新会话
            loginConvIdRef.current = { 
              localId: activeConvId, 
              serverId: convIdMapRef.current.get(activeConvId) || null 
            };
            justLoggedInRef.current = true;
          }
          break;

        case 'auth_verify':
          // 认证验证响应（WebSocket连接建立后验证现有token）
          if (data.success) {
            // token 仍然有效，同步用户信息（如果返回了）
            if (data.user) {
              setCurrentUser(data.user);
              localStorage.setItem('tally_current_user', JSON.stringify(data.user));
            }
            console.log('Auth token verified successfully');
          } else {
            const reason =
              data.payload && typeof data.payload.reason === 'string'
                ? data.payload.reason
                : 'unknown';

            if (reason === 'invalid_token') {
              // token 已过期或无效，清除本地凭证
              console.log('Auth token invalid, clearing stored credentials');
              setAuthToken(null);
              setCurrentUser(null);
              localStorage.removeItem('tally_auth_token');
              localStorage.removeItem('tally_current_user');
              resetToGuestWorkspace();
            } else {
              console.warn('Auth verification skipped due to transient backend issue:', data.payload);
            }
          }
          break;

        case 'conversation_created':
          // 服务器创建了新会话，记录映射关系；保留当前消息并切换为服务器 ID（避免闪屏）
          if (data.conversation_id && data.thread_id) {
            console.log('[conversation_created] 本地ID:', data.thread_id, '→ 服务器ID:', data.conversation_id);
            convIdMapRef.current.set(data.thread_id, data.conversation_id);
            setHiddenConversationIds((prev) => {
              if (!prev.includes(data.thread_id as string)) return prev;
              if (prev.includes(data.conversation_id as string)) return prev;
              return [...prev, data.conversation_id as string];
            });
            remapNodeStatusConversationId(data.thread_id, data.conversation_id);
            // 如果是登录会话，更新服务器ID
            if (loginConvIdRef.current.localId === data.thread_id) {
              loginConvIdRef.current.serverId = data.conversation_id;
            }
            setConversations((prev) => {
              const current = prev.find((c) => c.id === data.thread_id);
              const rest = prev.filter((c) => c.id !== data.thread_id);
              if (current) {
                return [{ ...current, id: data.conversation_id as string }, ...rest];
              }
              // conversation_created 可能早于 handleSendMessage 的 state 更新，使用暂存的会话
              const pending = pendingSendConvRef.current;
              if (pending && pending.threadId === data.thread_id) {
                pendingSendConvRef.current = null;
                const convWithServerId: Conversation = { ...pending.conv, id: data.conversation_id as string };
                return [convWithServerId, ...rest];
              }
              return rest;
            });
            loadConversations();
            if (activeConvId === data.thread_id) {
              pendingConvIdRef.current = data.conversation_id;
              setActiveConvId(data.conversation_id);
            }
          }
          break;

        case 'error':
          setIsLoading(false);
          clearRunningNodeMessages(targetConvId);
          setConversations((prev) =>
            prev.map((c) =>
              c.id === targetConvId
                ? {
                    ...c,
                    messages: [
                      ...c.messages,
                      {
                        id: generateId(),
                        role: 'system' as const,
                        content: data.content || '发生错误',
                        timestamp: new Date(),
                        action: 'info',
                        actionDetail: '处理出错',
                        actionDone: true,
                      },
                    ],
                    updatedAt: new Date(),
                  }
                : c
            )
          );
          break;
      }
    },
    [
      activeConvId,
      clearRunningNodeMessages,
      completeNodeMessage,
      loadConversations,
      pendingConvIdRef,
      remapNodeStatusConversationId,
      resetToGuestWorkspace,
      upsertRunningNodeMessage,
    ]
  );

  useWebSocket({
    onMessage: handleWsMessage,
    autoReconnect: false,
    enabled: false,
  });

  // ── 从 AI 消息中提取任务列表 ──────────────────────────────
  const parseTasksFromMessage = (content: string) => {
    // 解析阶段性消息来更新任务
    const phaseKeywords: { keyword: string; title: string }[] = [
      { keyword: '文件分析', title: '加载并解析数据文件' },
      { keyword: '数据清洗', title: '数据清洗和预处理' },
      { keyword: '字段映射', title: '字段映射分析' },
      { keyword: '规则配置', title: '对账规则配置' },
      { keyword: '预览', title: '验证预览' },
      { keyword: '保存', title: '保存对账规则' },
      { keyword: '对账完成', title: '生成对账结果' },
    ];

    setTasks((prev) => {
      // 初始化默认任务列表（如果为空）
      if (prev.length === 0) {
        return phaseKeywords.map((p, i) => ({
          id: `task-${i}`,
          title: p.title,
          status: 'pending' as const,
        }));
      }

      // 根据内容更新任务状态
      const updated = [...prev];
      for (const phase of phaseKeywords) {
        if (content.includes(phase.keyword)) {
          const task = updated.find((t) => t.title === phase.title);
          if (task) {
            task.status = content.includes('完成') || content.includes('确认')
              ? 'completed'
              : 'running';
          }
        }
      }
      return updated;
    });

    // 解析对账结果
    if (content.includes('对账完成') && content.includes('业务记录数')) {
      try {
        const summary: Record<string, string> = {};
        const lines = content.split('\n');
        for (const line of lines) {
          const match = line.match(/•\s*(.+?)：(.+)/);
          if (match) {
            summary[match[1].trim()] = match[2].trim();
          }
        }
        if (Object.keys(summary).length > 0) {
          setTaskResult({ summary });
        }
      } catch {
        // ignore parse errors
      }
    }
  };

  // ── 发送消息 ──────────────────────────────────────────────
  const handleSendMessage = useCallback(
    (text: string, attachments?: import('./types').MessageAttachment[], silent = false) => {
      // 游客：仅当本地对话数大于 1 时弹出登录框（保持 1 个对话可正常使用）
      if (isGuest) {
        const totalConvs = conversations.length + (pendingNewConvRef.current ? 1 : 0);
        if (totalConvs > 1) {
          setLoginModalTitleHint('登录后使用完整功能');
          setIsLoginModalOpen(true);
          return;
        }
      }

      if (!authToken) {
        setLoginModalTitleHint('登录后使用老板问数');
        setIsLoginModalOpen(true);
        return;
      }

      // 如果正在流式输出，中断当前流式输出
      if (streamingMessageId) {
        streamingMessageIdRef.current = null;
        setStreamingMessageId(null);
      }
      
      // 无对话或当前活动会话不在列表中时：先创建对话（含用户消息），再发送，确保 AI 回复前对话已存在
      const activeConvInList = conversations.some((c) => c.id === activeConvId);
      const isNewConvFirstMessage = !activeConvInList && activeConvId;
      if (isNewConvFirstMessage && !silent) {
        const baseConv = pendingNewConvRef.current?.id === activeConvId
          ? pendingNewConvRef.current
          : createConversation();
        const userMsg: Message = {
          id: generateId(),
          role: 'user',
          content: text,
          timestamp: new Date(),
          attachments,
        };
        const newConv: Conversation = {
          ...baseConv,
          id: activeConvId,
          title: buildConversationTitle({
            text,
            attachments,
            taskContext: baseConv.taskContext ?? null,
            date: userMsg.timestamp,
          }),
          messages: [userMsg],
        };
        pendingSendConvRef.current = { threadId: newConv.id, conv: newConv };
        setConversations((prev) => [newConv, ...prev]);
        pendingNewConvRef.current = null;
      } else if (isNewConvFirstMessage && silent) {
        const baseConv = pendingNewConvRef.current?.id === activeConvId
          ? pendingNewConvRef.current
          : createConversation();
        const createdAt = new Date();
        const newConv: Conversation = {
          ...baseConv,
          id: activeConvId,
          title: buildConversationTitle({
            text,
            attachments,
            taskContext: baseConv.taskContext ?? null,
            date: createdAt,
          }),
          createdAt,
          updatedAt: createdAt,
        };
        setConversations((prev) => [newConv, ...prev]);
        pendingNewConvRef.current = null;
      } else if (!silent) {
        appendMessage({
          id: generateId(),
          role: 'user',
          content: text,
          timestamp: new Date(),
          attachments,
        });
      }

      pendingConvIdRef.current = activeConvId;
      setIsLoading(true);
      setWaitingForFileUpload(false);
      void runEnterpriseAiMessage(activeConvId, text, attachments);
    },
    [isGuest, conversations, appendMessage, activeConvId, authToken, streamingMessageId, runEnterpriseAiMessage]
  );

  // ── 文件上传回调 ──────────────────────────────────────────
  const handleFileUploaded = useCallback((file: UploadedFile) => {
    setUploadedFiles((prev) => [...prev, file]);

    // 不再显示"WRITE 已完成"消息，用户可以在附件卡片中看到上传的文件
  }, []);

  // ── 登出 ────────────────────────────────────────────────────
  const handleLogout = useCallback(() => {
    console.log('Logging out...');
    // 清除认证状态
    setAuthToken(null);
    setCurrentUser(null);
    localStorage.removeItem('tally_auth_token');
    localStorage.removeItem('tally_current_user');
    resetToGuestWorkspace();
  }, [resetToGuestWorkspace]);

  // ── 启动时校验 token 有效性 ──────────────────────────────────
  // 旧 WebSocket 的 auth_verify 流程已停用（useWebSocket enabled:false），
  // 过期 token 若不在这里校验，刷新页面会一直渲染已登录 UI 而所有请求 401。
  useEffect(() => {
    if (!authToken) return undefined;
    let cancelled = false;

    (async () => {
      try {
        const resp = await fetch('/api/auth/me', {
          headers: { Authorization: `Bearer ${authToken}` },
        });
        if (cancelled) return;
        if (resp.status === 401) {
          console.log('Auth token invalid on startup check, clearing credentials');
          handleLogout();
          return;
        }
        if (resp.ok) {
          const data = await resp.json().catch(() => null);
          if (!cancelled && data?.user) {
            setCurrentUser(data.user);
            localStorage.setItem('tally_current_user', JSON.stringify(data.user));
          }
        }
        // 5xx／网络异常视为暂时性故障，不登出，避免后端抖动把用户踢下线
      } catch {
        // 网络失败不登出
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [authToken, handleLogout]);

  // ── 新建会话 ──────────────────────────────────────────────
  const handleNewConversation = useCallback(() => {
    // 如果正在加载中，不允许创建新会话（避免消息显示错乱）
    if (isLoading) return;
    setPanelView('conversation');
    setReconWorkspaceMode('upload');
    setReconExecutionMode('upload');
    const conv = createConversation();
    pendingNewConvRef.current = conv;
    setActiveConvId(conv.id);
    setTasks([]);
    setUploadedFiles([]);
    setTaskResult(null);
    // 游客模式：不清除已有本地对话，保持始终可使用一个对话
  }, [isLoading]);

  // ── 切换会话 ──────────────────────────────────────────────
  const handleSelectConversation = useCallback(async (id: string) => {
    if (panelView !== 'conversation') {
      setPanelView('conversation');
    }
    setReconWorkspaceMode('upload');
    // 切换到其他会话时，清除待确认的新会话
    pendingNewConvRef.current = null;
    setConversations((prev) =>
      prev.map((conversation) =>
        conversation.id === id && conversation.taskContext
          ? {
              ...conversation,
              taskContext: null,
            }
          : conversation,
      ),
    );
    setActiveConvId(id);
    setIsLoading(false);
    
    // 如果是服务器会话且本地没有消息，从服务器加载
    const localConv = conversations.find((c) => c.id === id);
    const isServerConv = serverConversations.some((c) => c.id === id);
    
    if (isServerConv && (!localConv || localConv.messages.length === 0)) {
      // 显示加载状态
      setIsLoadingConversation(true);
      const serverConv = await loadConversation(id);
      setIsLoadingConversation(false);
      if (serverConv && serverConv.messages.length > 0) {
        setConversations((prev) => {
          const existing = prev.find((c) => c.id === id);
          if (existing) {
            // 服务端会话以服务端返回为准，避免残留本地 taskContext
            return prev.map((c) =>
              c.id === id
                ? { ...c, ...serverConv, taskContext: serverConv.taskContext ?? null }
                : c
            );
          } else {
            // 添加新会话
            return [serverConv, ...prev];
          }
        });
      }
    }
  }, [conversations, serverConversations, loadConversation, panelView]);

  // ── 删除会话 ──────────────────────────────────────────────
  const handleDeleteConversation = useCallback(async (id: string) => {
    console.log('handleDeleteConversation called, id:', id);
    
    // 检查是否是服务器会话 ID（UUID 格式）
    const isServerId = isServerConversationId(id);
    
    // 如果是服务器会话，调用删除 API
    if (isServerId) {
      await deleteServerConversation(id);
    }
    
    // 无论服务器删除成功与否，都从本地列表中移除
    setConversations((prev) => prev.filter((c) => c.id !== id));
    setHiddenConversationIds((prev) => prev.filter((item) => item !== id));
    
    // 如果删除的是当前活动会话，切换到其他会话
    if (activeConvId === id) {
      // 合并后的列表（排除被删除的）
      const remaining = [...conversations, ...serverConversations].filter((c: import('./types').Conversation) => c.id !== id);
      if (remaining.length > 0) {
        setActiveConvId(remaining[0].id);
      } else {
        // 没有其他会话时，自动创建新对话，保持对话框可用
        const newConv = createConversation();
        pendingNewConvRef.current = newConv;
        setActiveConvId(newConv.id);
      }
    }
  }, [activeConvId, conversations, serverConversations, deleteServerConversation]);

  const updateConversationTaskContext = useCallback((conversationId: string, task: UserTaskRule | null) => {
    if (!conversationId) return;

    if (pendingNewConvRef.current?.id === conversationId) {
      pendingNewConvRef.current = {
        ...pendingNewConvRef.current,
        taskContext: task,
      };
    }

    setConversations((prev) =>
      prev.map((conversation) =>
        conversation.id === conversationId
          ? {
              ...conversation,
              taskContext: task,
            }
          : conversation,
      ),
    );
  }, []);

  // ── 选择任务 ────────────────────────────────────────────────
  const handleSelectTask = useCallback((task: UserTaskRule) => {
    setPanelView('conversation');
    setReconWorkspaceMode('upload');
    setReconExecutionMode('upload');
    const conversation = createConversation(task);
    pendingNewConvRef.current = conversation;
    setActiveConvId(conversation.id);
    setTasks([]);
    setUploadedFiles([]);
    setTaskResult(null);
    setWaitingForFileUpload(false);
    setIsLoading(false);
    console.log('选中规则:', task.task_type, '-', task.task_name, '-', task.name);
  }, []);

  const handleSelectReconEntry = useCallback((entry: ReconWorkspaceMode) => {
    setPanelView('conversation');
    setReconWorkspaceMode(entry);
    setReconExecutionMode('upload');

    if (entry === 'center') {
      return;
    }

    const targetRule =
      selectedTask?.task_type === 'recon' && ruleSupportsEntryMode(selectedTask, 'upload')
        ? selectedTask
        : uploadReconRules[0] ?? null;

    if (!targetRule) {
      if (entry === 'upload') {
        window.alert('暂无可用的数据对账规则，请先创建对账方案。');
      }
      return;
    }

    handleSelectTask(targetRule);
    setReconWorkspaceMode(entry);
  }, [handleSelectTask, selectedTask, uploadReconRules]);

  const handleOpenTask = useCallback((task: { task_type?: string; task_name?: string }) => {
    setPanelView('conversation');
    console.log('打开任务工作台:', task.task_type, '-', task.task_name);
  }, []);

  const handleSelectSection = useCallback((section: AppSection) => {
    if (section === 'data-connections') {
      setPanelView('data-connections');
      return;
    }
    setPanelView('conversation');
  }, []);

  const handleBackToChat = useCallback(() => {
    setPanelView('conversation');
  }, []);

  const handleOpenCollaborationChannels = useCallback((provider?: CollaborationProvider) => {
    setSelectedDataConnectionView('collaboration_channels');
    if (provider) {
      setSelectedCollaborationProvider(provider);
    }
    setPanelView('data-connections');
  }, []);

  const availableReconRules = useMemo(() => {
    if (selectedTask?.task_type === 'recon' && ruleSupportsEntryMode(selectedTask, 'upload')) {
      if (uploadReconRules.some((rule) => rule.rule_code === selectedTask.rule_code)) {
        return uploadReconRules;
      }
      return [...uploadReconRules, selectedTask];
    }
    return uploadReconRules;
  }, [selectedTask, uploadReconRules]);

  const availableProcRules = useMemo(() => {
    if (selectedTask?.task_type === 'proc' && ruleSupportsEntryMode(selectedTask, 'upload')) {
      if (uploadProcRules.some((rule) => rule.rule_code === selectedTask.rule_code)) {
        return uploadProcRules;
      }
      return [...uploadProcRules, selectedTask];
    }
    return uploadProcRules;
  }, [selectedTask, uploadProcRules]);

  const handleSelectReconRule = useCallback(
    (ruleCode: string) => {
      const rule = availableReconRules.find((item) => item.rule_code === ruleCode);
      if (!rule) return;
      updateConversationTaskContext(activeConvId, rule);
    },
    [activeConvId, availableReconRules, updateConversationTaskContext],
  );

  const handleSelectProcRule = useCallback(
    (ruleCode: string) => {
      const rule = availableProcRules.find((item) => item.rule_code === ruleCode);
      if (!rule) return;
      updateConversationTaskContext(activeConvId, rule);
    },
    [activeConvId, availableProcRules, updateConversationTaskContext],
  );

  // ── 合并本地和服务器会话 ────────────────────────────────────
  // 本地有消息的同 ID 会话优先保留展示标题，服务端会话补充历史列表。
  // 空草稿不进入历史列表；刚登录时排除登录会话。
  const mergedConversations = useCallback(() => {
    const loginLocalId = loginConvIdRef.current.localId;
    const loginServerId = loginConvIdRef.current.serverId;

    const serverIds = new Set(serverConversations.map((c) => c.id));

    const localDisplayConversations = new Map(
      conversations
        .filter(
          (conversation) =>
            conversation.messages.length > 0 &&
            conversation.id !== loginLocalId &&
            !hiddenConversationIds.includes(conversation.id),
        )
        .map((conversation) => [conversation.id, conversation] as const),
    );

    // 本地会话中不在服务器列表中的（新创建的、未保存的），排除登录会话
    const localOnly = Array.from(localDisplayConversations.values()).filter(
      (c) =>
        !serverIds.has(c.id) &&
        !hiddenConversationIds.includes(c.id),
    );

    // 服务器会话，如果刚登录则排除登录会话
    const serverFiltered = justLoggedInRef.current && loginServerId
      ? serverConversations.filter((c) => c.id !== loginServerId)
      : serverConversations;

    const serverDisplay = serverFiltered
      .filter((c) => !hiddenConversationIds.includes(c.id))
      .map((conversation) => localDisplayConversations.get(conversation.id) ?? conversation);

    return [...localOnly, ...serverDisplay];
  }, [conversations, serverConversations, hiddenConversationIds]);

  const displayConversations = mergedConversations();
  const activeSection: AppSection =
    panelView === 'data-connections'
      ? 'data-connections'
      : 'chat';
  const reconWorkspaceRule =
    datasetReconRules.find((rule) => rule.rule_code === selectedTask?.rule_code) ??
    datasetReconRules[0] ??
    EMPTY_RECON_RULE;
  const isReconWorkspace =
    panelView !== 'data-connections' &&
    reconWorkspaceMode === 'center';
  // 企业 AI 通过 HTTP 流式请求通信，遗留的 WebSocket 已禁用(enabled:false)，
  // 这个连接指示灯不再反映真实 WS 状态。此前用 authToken 冒充连接态，导致
  // 未登录时露出"未连接"红灯。请求失败会以错误消息呈现，这里与登录解耦，
  // 统一显示已连接。
  const chatConnectionStatus: ConnectionStatus = 'connected';
  const chatAreaNode = (
    <ChatArea
      onToggleSidebar={() => setSidebarCollapsed((v) => !v)}
      sidebarCollapsed={sidebarCollapsed}
      messages={messages}
      isLoading={runningConvIds.has(activeConvId)}
      isLoadingConversation={isLoadingConversation}
      connectionStatus={chatConnectionStatus}
      onSendMessage={handleSendMessage}
      onStopGeneration={() => stopEnterpriseAiRun(activeConvId)}
      onFileUploaded={handleFileUploaded}
      threadId={activeConvId}
      showInput={!!activeConvId}
      currentUser={currentUser}
      conversationTitle={activeConv?.title}
      authToken={authToken}
      onLogin={() => {
        setLoginModalTitleHint(null);
        setIsLoginModalOpen(true);
      }}
      streamingMessageId={streamingMessageId}
      selectedTask={selectedTask ?? null}
      taskRules={selectedTask?.task_type === 'proc' ? availableProcRules : []}
      selectedRuleCode={selectedTask?.task_type === 'proc' ? selectedTask.rule_code : null}
      onSelectTaskRule={handleSelectProcRule}
      reconRules={selectedTask?.task_type === 'recon' ? availableReconRules : []}
      selectedReconRuleCode={selectedTask?.task_type === 'recon' ? selectedTask.rule_code : null}
      reconExecutionMode={reconExecutionMode}
      onSelectReconRule={handleSelectReconRule}
      onChangeReconExecutionMode={setReconExecutionMode}
      onOpenDataConnections={() => setPanelView('data-connections')}
      hideHeader={isReconWorkspace}
    />
  );

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-surface-secondary text-text-primary">
      <Sidebar
        collapsed={sidebarCollapsed}
        conversations={displayConversations}
        activeConversationId={activeConvId}
        activeSection={activeSection}
        connectionStatus={chatConnectionStatus}
        onNewConversation={handleNewConversation}
        onSelectSection={handleSelectSection}
        onSelectConversation={handleSelectConversation}
        onDeleteConversation={currentUser ? handleDeleteConversation : undefined}
        currentUser={currentUser}
        onLogout={handleLogout}
        onSelectRule={handleSelectTask}
        onOpenTask={handleOpenTask}
        selectedRuleCode={selectedTask?.rule_code}
        authToken={authToken}
        selectedDataConnectionView={selectedDataConnectionView}
        onSelectDataConnectionView={setSelectedDataConnectionView}
        selectedDataSourceKind={selectedDataSourceKind}
        onSelectDataSourceKind={setSelectedDataSourceKind}
        selectedCollaborationProvider={selectedCollaborationProvider}
        onSelectCollaborationProvider={setSelectedCollaborationProvider}
        selectedReconEntry={reconWorkspaceMode}
        onSelectReconEntry={handleSelectReconEntry}
        rulesVersion={rulesVersion}
      />
      <main className="site-main-column flex min-w-0 flex-1 flex-col bg-surface-secondary">
        <div className="min-h-0 flex flex-1 overflow-hidden">
          {panelView !== 'data-connections' ? (
            isReconWorkspace ? (
              <ReconWorkspace
                selectedTask={reconWorkspaceRule}
                mode={reconWorkspaceMode}
                availableRules={datasetReconRules}
                selectedRuleCode={selectedTask?.task_type === 'recon' ? selectedTask.rule_code : null}
                executionMode={reconExecutionMode}
                authToken={authToken}
                onSelectRule={handleSelectReconRule}
                onChangeExecutionMode={setReconExecutionMode}
                onOpenDataConnections={() => setPanelView('data-connections')}
                onOpenCollaborationChannels={handleOpenCollaborationChannels}
                onSchemeCreated={() => setRulesVersion((v) => v + 1)}
              >
                {chatAreaNode}
              </ReconWorkspace>
            ) : (
              chatAreaNode
            )
          ) : (
            <DataConnectionsPanel
              authToken={authToken}
              initialCallback={authCallbackPayload}
              onBackToChat={handleBackToChat}
              onLoginRequired={() => {
                setLoginModalTitleHint('登录后查看支付宝授权结果');
                setIsLoginModalOpen(true);
              }}
              selectedConnectionView={selectedDataConnectionView}
              selectedSourceKind={selectedDataSourceKind}
              selectedCollaborationProvider={selectedCollaborationProvider}
            />
          )}
        </div>
        <SiteFiling className="site-filing--main" />
      </main>
      {!authToken && isLoginModalOpen && (
        <LoginModal
          isOpen={isLoginModalOpen}
          onClose={() => {
            setIsLoginModalOpen(false);
            setLoginModalTitleHint(null);
          }}
          onLoginSuccess={handleLoginSuccess}
          titleHint={loginModalTitleHint}
        />
      )}
    </div>
  );
}

export default function App() {
  if (window.location.pathname.toLowerCase() === '/handoff') {
    return (
      <div className="site-shell h-dvh w-screen overflow-hidden bg-neutral-100 text-neutral-950">
        <div className="site-shell-content overflow-hidden">
          <HandoffPage />
        </div>
        <SiteFiling className="site-filing--handoff" />
      </div>
    );
  }

  if (isPublicReconDigestPath()) {
    return (
      <div className="site-shell h-dvh w-screen overflow-hidden bg-surface-secondary text-text-primary">
        <div className="site-shell-content overflow-hidden">
          <PublicReconDigestPage />
        </div>
        <SiteFiling />
      </div>
    );
  }

  if (isPublicReconRunExceptionsPath()) {
    return (
      <div className="site-shell h-dvh w-screen overflow-hidden bg-surface-secondary text-text-primary">
        <div className="site-shell-content overflow-hidden">
          <PublicReconRunExceptionsPage />
        </div>
        <SiteFiling />
      </div>
    );
  }
  return <AppShell />;
}
