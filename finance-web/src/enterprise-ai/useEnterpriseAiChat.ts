import { useCallback, useRef, useState } from 'react';

import { streamEnterpriseAiChat } from './enterpriseAiApi';
import { getEnterpriseAiStageText, sanitizeEnterpriseAiText } from './presentation';
import type {
  EnterpriseAiMessage,
  EnterpriseAiStage,
  EnterpriseAiStageEntry,
  EnterpriseAiStreamEvent,
} from './types';

export interface UseEnterpriseAiChatOptions {
  authToken?: string | null;
}

export interface UseEnterpriseAiChatResult {
  messages: EnterpriseAiMessage[];
  currentAssistantText: string;
  currentStage: EnterpriseAiStage | null;
  stageHistory: EnterpriseAiStageEntry[];
  isLoading: boolean;
  error: string | null;
  chatSessionId: string;
  sendMessage(text: string): Promise<void>;
  retryLastMessage(): Promise<void>;
}

function generateId(prefix: string): string {
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function appendStageEntry(entries: EnterpriseAiStageEntry[], stage: EnterpriseAiStage): EnterpriseAiStageEntry[] {
  const text = getEnterpriseAiStageText(stage);
  const existingIndex = entries.findIndex((entry) => entry.stage === stage);
  const nextEntry = { stage, text, createdAt: new Date() };

  if (existingIndex >= 0) {
    const next = [...entries];
    next[existingIndex] = nextEntry;
    return next;
  }
  return [...entries, nextEntry];
}

export function useEnterpriseAiChat({
  authToken,
}: UseEnterpriseAiChatOptions): UseEnterpriseAiChatResult {
  const [messages, setMessages] = useState<EnterpriseAiMessage[]>([]);
  const [currentAssistantText, setCurrentAssistantText] = useState('');
  const [currentStage, setCurrentStage] = useState<EnterpriseAiStage | null>(null);
  const [stageHistory, setStageHistory] = useState<EnterpriseAiStageEntry[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [chatSessionId] = useState(() => generateId('enterprise-chat'));
  const lastMessageRef = useRef<string | null>(null);
  const assistantMessageIdRef = useRef<string | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);

  const updateAssistantMessage = useCallback((delta: string) => {
    const safeDelta = sanitizeEnterpriseAiText(delta);
    const messageId = assistantMessageIdRef.current ?? generateId('assistant');
    assistantMessageIdRef.current = messageId;
    setCurrentAssistantText((current) => current + safeDelta);
    setMessages((current) => {
      const existingIndex = current.findIndex((message) => message.id === messageId);
      if (existingIndex >= 0) {
        const next = [...current];
        next[existingIndex] = {
          ...next[existingIndex],
          content: next[existingIndex].content + safeDelta,
        };
        return next;
      }
      return [
        ...current,
        {
          id: messageId,
          role: 'assistant',
          content: safeDelta,
          createdAt: new Date(),
        },
      ];
    });
  }, []);

  const handleStreamEvent = useCallback(
    (event: EnterpriseAiStreamEvent) => {
      if (event.type === 'stage' && event.stage) {
        setCurrentStage(event.stage);
        setStageHistory((current) => appendStageEntry(current, event.stage as EnterpriseAiStage));
        return;
      }
      if (event.type === 'assistant_delta' && event.text) {
        updateAssistantMessage(event.text);
        return;
      }
      if (event.type === 'done') {
        setCurrentStage('done');
        setStageHistory((current) => appendStageEntry(current, 'done'));
        setIsLoading(false);
        return;
      }
      if (event.type === 'error') {
        setCurrentStage('error');
        setStageHistory((current) => appendStageEntry(current, 'error'));
        setError(sanitizeEnterpriseAiText(event.message || '分析失败，请稍后重试。'));
        setIsLoading(false);
      }
    },
    [updateAssistantMessage],
  );

  const runMessage = useCallback(
    async (text: string, appendUserMessage: boolean) => {
      const trimmed = text.trim();
      if (!trimmed || isLoading) return;

      if (!authToken) {
        setError('请先登录后使用企业 AI 助手。');
        return;
      }

      abortControllerRef.current?.abort();
      const abortController = new AbortController();
      abortControllerRef.current = abortController;
      assistantMessageIdRef.current = null;
      lastMessageRef.current = trimmed;

      setError(null);
      setCurrentAssistantText('');
      setCurrentStage('understanding');
      setStageHistory([{
        stage: 'understanding',
        text: getEnterpriseAiStageText('understanding'),
        createdAt: new Date(),
      }]);
      setIsLoading(true);

      if (appendUserMessage) {
        setMessages((current) => [
          ...current,
          {
            id: generateId('user'),
            role: 'user',
            content: trimmed,
            createdAt: new Date(),
          },
        ]);
      }

      await streamEnterpriseAiChat({
        authToken,
        chatSessionId,
        message: trimmed,
        signal: abortController.signal,
        onEvent: handleStreamEvent,
        onError: (streamError) => {
          setCurrentStage('error');
          setStageHistory((current) => appendStageEntry(current, 'error'));
          setError(sanitizeEnterpriseAiText(streamError.message || '分析失败，请稍后重试。'));
          setIsLoading(false);
        },
        onDone: () => {
          setIsLoading(false);
        },
      });

      if (!abortController.signal.aborted) {
        setIsLoading(false);
      }
    },
    [authToken, chatSessionId, handleStreamEvent, isLoading],
  );

  const sendMessage = useCallback(
    async (text: string) => {
      await runMessage(text, true);
    },
    [runMessage],
  );

  const retryLastMessage = useCallback(async () => {
    if (!lastMessageRef.current) return;
    await runMessage(lastMessageRef.current, false);
  }, [runMessage]);

  return {
    messages,
    currentAssistantText,
    currentStage,
    stageHistory,
    isLoading,
    error,
    chatSessionId,
    sendMessage,
    retryLastMessage,
  };
}
