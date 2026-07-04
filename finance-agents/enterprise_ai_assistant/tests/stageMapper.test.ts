import { describe, expect, it } from 'vitest';

import { createStageEventController, mapRuntimeEventToStage } from '../src/events/stageMapper.js';

describe('mapRuntimeEventToStage', () => {
  it.each([
    [{ type: 'prompt_accepted' }, 'understanding', '正在理解问题和时间范围'],
    [{ type: 'thinking', text: 'plan' }, 'planning', '正在确定需要的数据和分析步骤'],
    [
      { type: 'tool_use', name: 'query', input: { sql: 'select 1' } },
      'querying',
      '正在读取当前公司的只读数据',
    ],
    [
      { type: 'file_write', path: 'scripts/monthly-profit.py' },
      'coding',
      '正在生成统计脚本',
    ],
    [{ type: 'bash', command: 'python scripts/monthly-profit.py' }, 'running', '正在执行统计并校验关键数字'],
    [{ type: 'assistant_delta', text: '结论' }, 'summarizing', '正在整理结论、口径和数据缺口'],
  ] as const)('maps %j to %s', (event, stage, text) => {
    expect(mapRuntimeEventToStage(event)).toEqual({ stage, text });
  });

  it('returns null for unknown events', () => {
    expect(mapRuntimeEventToStage({ type: 'unrelated' })).toBeNull();
  });

  it('maps nested Claude Agent tool use events to visible stages', () => {
    expect(
      mapRuntimeEventToStage({
        type: 'assistant',
        message: {
          content: [
            {
              type: 'tool_use',
              name: 'Bash',
              input: { command: 'node tools/query.mjs --sql "select count(*) from v"' },
            },
          ],
        },
      }),
    ).toEqual({ stage: 'querying', text: '正在读取当前公司的只读数据' });

    expect(
      mapRuntimeEventToStage({
        type: 'assistant',
        message: {
          content: [
            {
              type: 'tool_use',
              name: 'Bash',
              input: { command: 'python scripts/analyze.py' },
            },
          ],
        },
      }),
    ).toEqual({ stage: 'running', text: '正在执行统计并校验关键数字' });
  });
});

describe('createStageEventController', () => {
  it('deduplicates repeated stages', () => {
    const controller = createStageEventController();

    const first = controller.next({ type: 'prompt_accepted' });
    const repeated = controller.next({ type: 'prompt_accepted' });
    const next = controller.next({ type: 'thinking' });

    expect(first?.stage).toBe('understanding');
    expect(repeated).toBeNull();
    expect(next?.stage).toBe('planning');
  });
});
