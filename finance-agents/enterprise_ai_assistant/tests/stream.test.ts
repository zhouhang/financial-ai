import { describe, expect, it } from 'vitest';

import {
  createNdjsonStreamWriter,
  setNdjsonHeaders,
  writeNdjson,
  type ResponseLike,
} from '../src/events/stream.js';

class MemoryResponse implements ResponseLike {
  public headers: Record<string, string> = {};
  public chunks: string[] = [];

  setHeader(name: string, value: string): void {
    this.headers[name.toLowerCase()] = value;
  }

  write(chunk: string): void {
    this.chunks.push(chunk);
  }
}

describe('NDJSON stream helpers', () => {
  it('sets streaming headers', () => {
    const res = new MemoryResponse();

    setNdjsonHeaders(res);

    expect(res.headers).toMatchObject({
      'content-type': 'application/x-ndjson; charset=utf-8',
      'cache-control': 'no-cache, no-transform',
      'x-accel-buffering': 'no',
    });
  });

  it('writes events as parseable NDJSON lines', () => {
    const res = new MemoryResponse();

    writeNdjson(res, { type: 'stage', stage: 'understanding', text: '正在理解问题和时间范围' });
    writeNdjson(res, { type: 'assistant_delta', text: 'hello' });

    const lines = res.chunks.join('').trim().split('\n').map((line) => JSON.parse(line));
    expect(lines).toEqual([
      { type: 'stage', stage: 'understanding', text: '正在理解问题和时间范围' },
      { type: 'assistant_delta', text: 'hello' },
    ]);
  });

  it('deduplicates repeated stage events through the stream controller', () => {
    const res = new MemoryResponse();
    const writer = createNdjsonStreamWriter(res);

    writer.stage({ stage: 'understanding', text: '正在理解问题和时间范围' });
    writer.stage({ stage: 'understanding', text: '正在理解问题和时间范围' });
    writer.stage({ stage: 'planning', text: '正在确定需要的数据和分析步骤' });

    const lines = res.chunks.join('').trim().split('\n').map((line) => JSON.parse(line));
    expect(lines).toEqual([
      { type: 'stage', stage: 'understanding', text: '正在理解问题和时间范围' },
      { type: 'stage', stage: 'planning', text: '正在确定需要的数据和分析步骤' },
    ]);
  });
});
