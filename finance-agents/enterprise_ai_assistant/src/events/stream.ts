import type { EnterpriseAiStage, StreamEvent } from '../types.js';

export interface ResponseLike {
  setHeader(name: string, value: string): void;
  write(chunk: string): void;
  flushHeaders?(): void;
}

export function setNdjsonHeaders(res: ResponseLike): void {
  res.setHeader('content-type', 'application/x-ndjson; charset=utf-8');
  res.setHeader('cache-control', 'no-cache, no-transform');
  res.setHeader('x-accel-buffering', 'no');
  res.flushHeaders?.();
}

export function writeNdjson(res: ResponseLike, event: StreamEvent): void {
  res.write(`${JSON.stringify(event)}\n`);
}

export function createNdjsonStreamWriter(res: ResponseLike): {
  write(event: StreamEvent): void;
  stage(event: { stage: EnterpriseAiStage; text: string }): void;
} {
  let lastStage: EnterpriseAiStage | null = null;

  return {
    write(event: StreamEvent): void {
      writeNdjson(res, event);
    },
    stage(event: { stage: EnterpriseAiStage; text: string }): void {
      if (event.stage === lastStage) {
        return;
      }
      lastStage = event.stage;
      writeNdjson(res, {
        type: 'stage',
        stage: event.stage,
        text: event.text,
      });
    },
  };
}
