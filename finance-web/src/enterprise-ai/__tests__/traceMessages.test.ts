import { describe, expect, it } from 'vitest';

import {
  appendOrUpdateEnterpriseAiTraceMessage,
  enterpriseAiTraceEventToProgressUpdate,
  enterpriseAiTraceEventToMessage,
  finalizeEnterpriseAiTraceMessages,
} from '../traceMessages';

describe('enterprise AI trace messages', () => {
  it('does not create visible messages for tool calls or tool results', () => {
    expect(
      enterpriseAiTraceEventToMessage({
        type: 'trace',
        trace_id: 'trace-1',
        trace_type: 'tool_call',
        title: '执行命令',
        detail: 'node tools/query.mjs --sql "select 1"',
        status: 'completed',
        tool_name: 'Bash',
      }),
    ).toBeNull();
    expect(
      enterpriseAiTraceEventToMessage({
        type: 'trace',
        trace_id: 'trace-2',
        trace_type: 'tool_result',
        title: '工具返回结果',
        detail: '{"rows":[]}',
        status: 'completed',
        tool_name: 'Bash',
      }),
    ).toBeNull();
  });

  it('turns query tool calls into specific running progress text', () => {
    expect(
      enterpriseAiTraceEventToProgressUpdate({
        type: 'trace',
        trace_id: 'trace-1',
        trace_type: 'tool_call',
        title: '执行命令',
        detail: 'node tools/query.mjs "SELECT payload->>\'商品名称\' AS 商品名称, COUNT(*) AS 订单数 FROM enterprise_ai.browser_collection_records WHERE dataset_name = \'博宽订单\' GROUP BY 1"',
        status: 'running',
        tool_name: 'Bash',
      }),
    ).toEqual({
      label: '查询博宽订单',
      detail: '查询博宽订单相关的订单数、商品。',
      specific: true,
    });
  });

  it('turns calculation tool calls into specific running progress text', () => {
    expect(
      enterpriseAiTraceEventToProgressUpdate({
        type: 'trace',
        trace_id: 'trace-2',
        trace_type: 'tool_call',
        title: '执行命令',
        detail: 'python scripts/monthly_profit.py',
        status: 'running',
        tool_name: 'Bash',
      }),
    ).toEqual({
      label: '计算利润指标',
      detail: '计算利润指标。',
      specific: true,
    });
  });

  it('marks generic tool calls as fallback progress only', () => {
    expect(
      enterpriseAiTraceEventToProgressUpdate({
        type: 'trace',
        trace_id: 'trace-generic',
        trace_type: 'tool_call',
        title: '执行命令',
        detail: 'node tools/query.mjs "SELECT count(*) FROM enterprise_ai.browser_collection_records"',
        status: 'running',
        tool_name: 'Bash',
      }),
    ).toEqual({
      label: '查询经营数据',
      detail: '查询本轮问题需要的数据。',
      specific: false,
    });
  });

  it('turns data rows returned by tools into specific progress text', () => {
    expect(
      enterpriseAiTraceEventToProgressUpdate({
        type: 'trace',
        trace_id: 'trace-result',
        trace_type: 'tool_result',
        title: '工具返回结果',
        detail: JSON.stringify({
          columns: ['dataset_name', '商品名称', '订单数'],
          rows: [{ dataset_name: '博宽订单', 商品名称: '猫砂', 订单数: '12' }],
          rowCount: 1,
        }),
        status: 'completed',
        tool_name: 'Bash',
      }),
    ).toEqual({
      label: '读取博宽订单',
      detail: '已读取博宽订单的商品名称、订单数，共 1 条结果。',
      specific: true,
    });
  });

  it('turns stage trace events into ordinal progress messages', () => {
    const understanding = enterpriseAiTraceEventToMessage({
      type: 'trace',
      trace_id: 'trace-stage-1',
      trace_type: 'stage',
      title: '正在理解问题和时间范围',
      status: 'running',
      payload: { stage: 'understanding' },
      run_id: 'run-1',
    });
    const summarizing = enterpriseAiTraceEventToMessage({
      type: 'trace',
      trace_id: 'trace-stage-2',
      trace_type: 'stage',
      title: '正在整理结论、口径和数据缺口',
      status: 'running',
      payload: { stage: 'summarizing' },
      run_id: 'run-1',
    });

    const updated = appendOrUpdateEnterpriseAiTraceMessage(
      understanding ? [understanding] : [],
      summarizing,
    );

    expect(updated[0].trace?.status).toBe('info');
    expect(updated[0].trace?.title).toBe('理解业务问题');
    expect(updated[1].trace?.status).toBe('info');
    expect(updated[1].trace?.title).toBe('整理业务结论');
  });

  it('leaves stage traces unmarked on done', () => {
    const messages = [
      enterpriseAiTraceEventToMessage({
        type: 'trace',
        trace_id: 'trace-stage-1',
        trace_type: 'stage',
        title: '正在整理结论、口径和数据缺口',
        status: 'running',
        payload: { stage: 'summarizing' },
        run_id: 'run-1',
      }),
    ].filter((message): message is NonNullable<typeof message> => Boolean(message));

    const finalized = finalizeEnterpriseAiTraceMessages(messages);

    expect(finalized[0].trace?.status).toBe('info');
  });
});
