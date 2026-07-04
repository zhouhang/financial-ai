import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { RotateCcw, Send, Sparkles } from 'lucide-react';

import EnterpriseAiMessage from './EnterpriseAiMessage';
import EnterpriseAiStageTimeline from './EnterpriseAiStageTimeline';
import { useEnterpriseAiChat } from './useEnterpriseAiChat';

interface EnterpriseAiChatPageProps {
  authToken?: string | null;
  currentUser?: Record<string, unknown> | null;
}

const STARTER_QUESTIONS = [
  '这个月利润多少？',
  '收入、退款、平台费分别是多少？',
  '按店铺拆一下',
  '为什么比上个月下降？',
];

export default function EnterpriseAiChatPage({
  authToken,
  currentUser,
}: EnterpriseAiChatPageProps) {
  const [input, setInput] = useState('');
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const {
    messages,
    currentStage,
    stageHistory,
    isLoading,
    error,
    sendMessage,
    retryLastMessage,
  } = useEnterpriseAiChat({ authToken });
  const displayName = typeof currentUser?.username === 'string' ? currentUser.username : '';

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView?.({ block: 'end' });
  }, [messages, stageHistory, error]);

  const submitMessage = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || isLoading) return;
    setInput('');
    await sendMessage(trimmed);
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void submitMessage(input);
  };

  return (
    <section className="flex min-h-0 flex-1 flex-col bg-surface-secondary">
      <header className="flex min-h-16 items-center justify-between border-b border-border bg-surface px-5">
        <div className="flex min-w-0 items-center gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
            <Sparkles className="h-4.5 w-4.5" />
          </span>
          <div className="min-w-0">
            <h2 className="truncate text-base font-semibold text-text-primary">企业 AI 助手</h2>
            {displayName && (
              <p className="truncate text-xs text-text-secondary">{displayName}</p>
            )}
          </div>
        </div>
      </header>

      <div className="flex min-h-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5">
          <div className="mx-auto flex w-full max-w-5xl flex-col gap-4">
            {messages.length === 0 && (
              <div className="grid gap-2 sm:grid-cols-2">
                {STARTER_QUESTIONS.map((question) => (
                  <button
                    key={question}
                    type="button"
                    onClick={() => void submitMessage(question)}
                    disabled={isLoading}
                    className="min-h-11 rounded-lg border border-border bg-surface px-3 py-2 text-left text-sm font-medium text-text-primary transition-colors hover:border-blue-200 hover:bg-blue-50 disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    {question}
                  </button>
                ))}
              </div>
            )}

            {messages.map((message) => (
              <EnterpriseAiMessage key={message.id} message={message} />
            ))}

            {(isLoading || error) && stageHistory.length > 0 && (
              <EnterpriseAiStageTimeline currentStage={currentStage} stages={stageHistory} />
            )}

            {error && (
              <div className="flex items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
                <span className="min-w-0 flex-1">{error}</span>
                <button
                  type="button"
                  onClick={() => void retryLastMessage()}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-red-200 bg-white px-2.5 py-1.5 text-sm font-medium text-red-700 hover:bg-red-100"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  重试
                </button>
              </div>
            )}
            <div ref={messagesEndRef} />
          </div>
        </div>

        <form onSubmit={handleSubmit} className="border-t border-border bg-surface px-5 py-4">
          <div className="mx-auto flex max-w-5xl items-end gap-3">
            <label htmlFor="enterprise-ai-input" className="sr-only">
              输入业务问题
            </label>
            <textarea
              id="enterprise-ai-input"
              value={input}
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault();
                  void submitMessage(input);
                }
              }}
              disabled={isLoading}
              rows={1}
              placeholder={authToken ? '输入业务问题' : '登录后可使用企业 AI 助手'}
              className="max-h-32 min-h-11 flex-1 resize-none rounded-lg border border-border bg-surface-secondary px-3 py-2.5 text-sm leading-6 text-text-primary outline-none transition-colors placeholder:text-text-muted focus:border-blue-300 focus:bg-surface disabled:cursor-not-allowed disabled:opacity-70"
              aria-label="输入业务问题"
            />
            <button
              type="submit"
              disabled={!input.trim() || isLoading}
              className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-blue-600 text-white transition-colors hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-surface-tertiary disabled:text-text-muted"
              aria-label="发送"
            >
              <Send className="h-4 w-4" />
            </button>
          </div>
        </form>
      </div>
    </section>
  );
}
