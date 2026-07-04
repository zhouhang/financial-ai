import { Bot, User } from 'lucide-react';

import type { EnterpriseAiMessage as EnterpriseAiMessageType } from './types';

interface EnterpriseAiMessageProps {
  message: EnterpriseAiMessageType;
}

export default function EnterpriseAiMessage({ message }: EnterpriseAiMessageProps) {
  const isUser = message.role === 'user';

  return (
    <article className={`flex gap-3 ${isUser ? 'justify-end' : 'justify-start'}`}>
      {!isUser && (
        <span className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
          <Bot className="h-4 w-4" />
        </span>
      )}
      <div
        className={`max-w-[min(760px,82%)] rounded-lg px-4 py-3 text-sm leading-6 shadow-sm ${
          isUser
            ? 'bg-blue-600 text-white'
            : 'border border-border bg-surface text-text-primary'
        }`}
      >
        <div className="whitespace-pre-wrap break-words">{message.content}</div>
      </div>
      {isUser && (
        <span className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-surface text-text-secondary">
          <User className="h-4 w-4" />
        </span>
      )}
    </article>
  );
}
