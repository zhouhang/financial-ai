import { Monitor } from 'lucide-react';

import type { BrowserAuthoringConnectionStatus, BrowserAuthoringFrame } from './types';

interface BrowserAuthoringViewportProps {
  frame: BrowserAuthoringFrame | null;
  connectionStatus: BrowserAuthoringConnectionStatus;
  interactive?: boolean;
  onInput?: (input: Record<string, unknown>) => void;
}

export function BrowserAuthoringViewport({ frame, connectionStatus, interactive = false, onInput }: BrowserAuthoringViewportProps) {
  const source = frame ? `data:${frame.mime};base64,${frame.data}` : '';

  return (
    <div
      className={`relative flex h-full min-h-0 items-center justify-center overflow-hidden bg-neutral-950 ${interactive ? 'cursor-default outline-none ring-inset focus:ring-2 focus:ring-blue-500' : ''}`}
      tabIndex={interactive ? 0 : -1}
      onClick={(event) => {
        if (!interactive || !frame || !onInput) return;
        const rect = event.currentTarget.getBoundingClientRect();
        const scale = Math.min(rect.width / frame.width, rect.height / frame.height);
        const renderedWidth = frame.width * scale;
        const renderedHeight = frame.height * scale;
        const x = (event.clientX - rect.left - (rect.width - renderedWidth) / 2) / scale;
        const y = (event.clientY - rect.top - (rect.height - renderedHeight) / 2) / scale;
        if (x >= 0 && y >= 0 && x <= frame.width && y <= frame.height) onInput({ kind: 'click', x, y, button: 'left' });
        event.currentTarget.focus();
      }}
      onWheel={(event) => {
        if (!interactive || !onInput) return;
        event.preventDefault();
        onInput({ kind: 'wheel', delta_x: event.deltaX, delta_y: event.deltaY });
      }}
      onKeyDown={(event) => {
        if (!interactive || !onInput) return;
        if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'v') return;
        event.preventDefault();
        if (event.key.length === 1 && !event.metaKey && !event.ctrlKey) onInput({ kind: 'type', text: event.key });
        else onInput({ kind: 'key', key: event.key });
      }}
      onPaste={(event) => {
        if (!interactive || !onInput) return;
        event.preventDefault();
        const text = event.clipboardData.getData('text');
        if (text) onInput({ kind: 'type', text });
      }}
    >
      {source ? (
        <img
          alt="实时浏览器画面"
          src={source}
          draggable={false}
          className="h-full w-full select-none object-contain"
        />
      ) : (
        <div className="flex flex-col items-center gap-3 text-neutral-400">
          <span className="flex h-12 w-12 items-center justify-center rounded-lg border border-neutral-700 bg-neutral-900">
            <Monitor className="h-5 w-5" />
          </span>
          <span className="text-sm">
            {connectionStatus === 'reconnecting' ? '正在恢复实时画面' : '等待 browser-agent 画面'}
          </span>
        </div>
      )}
      <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-white/10" />
    </div>
  );
}
