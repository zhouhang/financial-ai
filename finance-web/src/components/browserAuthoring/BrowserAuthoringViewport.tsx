import { Monitor } from 'lucide-react';

import type { BrowserAuthoringConnectionStatus, BrowserAuthoringFrame } from './types';

interface BrowserAuthoringViewportProps {
  frame: BrowserAuthoringFrame | null;
  connectionStatus: BrowserAuthoringConnectionStatus;
}

export function BrowserAuthoringViewport({ frame, connectionStatus }: BrowserAuthoringViewportProps) {
  const source = frame ? `data:${frame.mime};base64,${frame.data}` : '';

  return (
    <div className="relative flex h-full min-h-0 items-center justify-center overflow-hidden bg-neutral-950">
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
