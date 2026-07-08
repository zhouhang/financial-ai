import { useCallback, useEffect, useState } from 'react';
import type { Conversation, Message, MessageAttachment } from '../types';
import { enterpriseAiMetadataArtifactsToAttachments } from '../enterprise-ai/artifactAttachments';
import { sanitizeEnterpriseAiText } from '../enterprise-ai/presentation';

const ENTERPRISE_AI_CONVERSATIONS_API = '/api/enterprise-ai/conversations';

/** 后端返回的会话格式 */
interface ApiConversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  status: string;
  chat_session_id?: string;
  messages?: ApiMessage[];
}

/** 后端返回的消息格式 */
interface ApiMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  created_at: string;
  metadata?: Record<string, unknown>;
}

function getMetadataString(metadata: Record<string, unknown> | undefined, key: string): string {
  const value = metadata?.[key];
  return typeof value === 'string' ? value : '';
}

function hasTableLikeContent(content: string): boolean {
  return /\|[^\n]+\|[^\n]*\n\|[-:\s|]+\|/m.test(content) || /<table[\s\S]*?<\/table>/i.test(content);
}

function deriveEnterpriseAiRenderContext(message: ApiMessage): Message['renderContext'] | undefined {
  const explicitContext =
    getMetadataString(message.metadata, 'renderContext') ||
    getMetadataString(message.metadata, 'render_context') ||
    getMetadataString(message.metadata, 'ui_render_context');
  if (explicitContext === 'enterprise_ai_final_answer') {
    return 'enterprise_ai_final_answer';
  }

  const messageType =
    getMetadataString(message.metadata, 'message_type') ||
    getMetadataString(message.metadata, 'type');
  if (messageType === 'final_answer' || messageType === 'enterprise_ai_final_answer') {
    return 'enterprise_ai_final_answer';
  }

  return message.role === 'assistant' && hasTableLikeContent(message.content)
    ? 'enterprise_ai_final_answer'
    : undefined;
}

function extractFinalAnswerText(content: string): string {
  const markerMatch = content.match(/(?:最终答案|最终结论|结论)\s*[：:]\s*([\s\S]*)$/);
  return markerMatch?.[1]?.trim() || content;
}

function deriveEnterpriseAiMessageContent(
  message: ApiMessage,
  renderContext: Message['renderContext'] | undefined,
): string {
  if (message.role === 'assistant' && renderContext === 'enterprise_ai_final_answer') {
    return sanitizeEnterpriseAiText(extractFinalAnswerText(message.content));
  }
  return message.content;
}

function enterpriseAiMetadataUploadAttachments(
  metadata: Record<string, unknown> | undefined,
): MessageAttachment[] | undefined {
  const raw = metadata?.attachments;
  if (!Array.isArray(raw)) {
    return undefined;
  }
  const attachments = raw
    .filter((item): item is Record<string, unknown> =>
      typeof item === 'object' && item !== null,
    )
    .map((item) => {
      const path = typeof item.path === 'string' ? item.path : '';
      const name = typeof item.name === 'string' && item.name.trim()
        ? item.name.trim()
        : path.split('/').pop() || '上传文件';
      const size = typeof item.size === 'number' ? item.size : Number(item.size || 0);
      return {
        name,
        path,
        size: Number.isFinite(size) ? size : 0,
      };
    })
    .filter((attachment) => attachment.path);
  return attachments.length ? attachments : undefined;
}

function deriveEnterpriseAiAttachments(m: ApiMessage): MessageAttachment[] | undefined {
  return m.role === 'assistant'
    ? enterpriseAiMetadataArtifactsToAttachments(m.metadata)
    : enterpriseAiMetadataUploadAttachments(m.metadata);
}

/** 转换后端会话到前端格式 */
function convertConversation(api: ApiConversation): Conversation {
  const messages: Message[] = (api.messages || []).map((m) => {
    const renderContext = deriveEnterpriseAiRenderContext(m);
    return {
      id: m.id,
      role: m.role,
      content: deriveEnterpriseAiMessageContent(m, renderContext),
      timestamp: new Date(m.created_at),
      renderContext,
      attachments: deriveEnterpriseAiAttachments(m),
    };
  });

  return {
    id: api.id,
    title: api.title || '新对话',
    createdAt: new Date(api.created_at),
    updatedAt: new Date(api.updated_at),
    enterpriseAiChatSessionId: api.chat_session_id,
    messages,
  };
}

interface UseConversationsOptions {
  authToken: string | null;
  onError?: (error: string) => void;
}

interface UseConversationsResult {
  /** 从服务器加载的会话列表 */
  serverConversations: Conversation[];
  /** 是否正在加载 */
  isLoading: boolean;
  /** 加载会话列表 */
  loadConversations: () => Promise<void>;
  /** 加载单个会话（包含消息） */
  loadConversation: (id: string) => Promise<Conversation | null>;
  /** 删除会话 */
  deleteConversation: (id: string) => Promise<boolean>;
  /** 清空本地缓存 */
  clearCache: () => void;
}

export function useConversations({
  authToken,
  onError,
}: UseConversationsOptions): UseConversationsResult {
  const [serverConversations, setServerConversations] = useState<Conversation[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(() => Boolean(authToken));

  /** 加载会话列表 */
  const loadConversations = useCallback(async () => {
    if (!authToken) {
      setServerConversations([]);
      return;
    }

    setIsLoading(true);
    try {
      const response = await fetch(ENTERPRISE_AI_CONVERSATIONS_API, {
        headers: {
          Authorization: `Bearer ${authToken}`,
        },
      });

      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.detail || '加载会话列表失败');
      }

      const data = await response.json();
      if (data.success && Array.isArray(data.conversations)) {
        const converted = data.conversations.map(convertConversation);
        setServerConversations(converted);
      }
    } catch (err) {
      console.error('加载会话列表失败:', err);
      onError?.(err instanceof Error ? err.message : '加载会话列表失败');
    } finally {
      setIsLoading(false);
    }
  }, [authToken, onError]);

  /** 加载单个会话（包含消息） */
  const loadConversation = useCallback(
    async (id: string): Promise<Conversation | null> => {
      if (!authToken) return null;

      try {
        const response = await fetch(`${ENTERPRISE_AI_CONVERSATIONS_API}/${id}`, {
          headers: {
            Authorization: `Bearer ${authToken}`,
          },
        });

        if (!response.ok) {
          const error = await response.json().catch(() => ({}));
          console.error('[loadConversation] 请求失败:', error);
          throw new Error(error.detail || '加载会话失败');
        }

        const data = await response.json();
        if (data.success && data.conversation) {
          const converted = convertConversation(data.conversation);
          return converted;
        }
        return null;
      } catch (err) {
        console.error('加载会话失败:', err);
        onError?.(err instanceof Error ? err.message : '加载会话失败');
        return null;
      }
    },
    [authToken, onError]
  );

  /** 删除会话 */
  const deleteConversation = useCallback(
    async (id: string): Promise<boolean> => {
      if (!authToken) return false;

      try {
        const response = await fetch(`${ENTERPRISE_AI_CONVERSATIONS_API}/${id}`, {
          method: 'DELETE',
          headers: {
            Authorization: `Bearer ${authToken}`,
          },
        });

        if (!response.ok) {
          const error = await response.json().catch(() => ({}));
          throw new Error(error.detail || '删除会话失败');
        }

        // 从本地列表中移除
        setServerConversations((prev) => prev.filter((c) => c.id !== id));
        return true;
      } catch (err) {
        console.error('删除会话失败:', err);
        onError?.(err instanceof Error ? err.message : '删除会话失败');
        return false;
      }
    },
    [authToken, onError]
  );

  /** 清空本地缓存 */
  const clearCache = useCallback(() => {
    setServerConversations([]);
  }, []);

  // 当 authToken 变化时自动加载会话列表
  // 注意：直接在 effect 内部实现加载逻辑，避免依赖 useCallback 导致的潜在问题
  useEffect(() => {
    if (!authToken) {
      setServerConversations([]);
      return;
    }

    let cancelled = false;

    const doLoad = async () => {
      setIsLoading(true);
      try {
        const response = await fetch(ENTERPRISE_AI_CONVERSATIONS_API, {
          headers: {
            Authorization: `Bearer ${authToken}`,
          },
        });

        if (cancelled) return;

        if (!response.ok) {
          const error = await response.json().catch(() => ({}));
          throw new Error(error.detail || '加载会话列表失败');
        }

        const data = await response.json();
        if (!cancelled && data.success && Array.isArray(data.conversations)) {
          const converted = data.conversations.map(convertConversation);
          setServerConversations(converted);
        }
      } catch (err) {
        if (!cancelled) {
          console.error('加载会话列表失败:', err);
          onError?.(err instanceof Error ? err.message : '加载会话列表失败');
        }
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    };

    doLoad();

    return () => {
      cancelled = true;
    };
  }, [authToken, onError]);

  return {
    serverConversations,
    isLoading,
    loadConversations,
    loadConversation,
    deleteConversation,
    clearCache,
  };
}
