import { describe, expect, it } from 'vitest';

import {
  classifyAssistantDeltaForFinalAnswer,
  sanitizeEnterpriseAiAnswerText,
} from '../src/presentation/finalAnswer.js';

describe('enterprise AI final answer presentation', () => {
  it('removes low-level environment file progress from streamed deltas', () => {
    expect(classifyAssistantDeltaForFinalAnswer('过程：开始读取环境文件和上下文文件。')).toBeNull();
  });

  it('removes low-level environment file wording from final text', () => {
    const text = sanitizeEnterpriseAiAnswerText([
      '读取环境文件完成。',
      '结论：收入差异 5.07 元。',
    ].join('\n'));

    expect(text).toBe('结论：收入差异 5.07 元。');
  });

  it('rewrites low-level execution environment wording in progress text', () => {
    expect(
      classifyAssistantDeltaForFinalAnswer('过程：开始核对6月收入差异。先读取执行环境。'),
    ).toEqual({
      kind: 'progress',
      text: '开始核对6月收入差异。先确认可用数据范围。',
    });
  });

  it('keeps concrete "正在" updates in the live progress stream', () => {
    expect(classifyAssistantDeltaForFinalAnswer('正在查询博宽订单覆盖情况。')).toEqual({
      kind: 'progress',
      text: '正在查询博宽订单覆盖情况。',
    });
  });
});
