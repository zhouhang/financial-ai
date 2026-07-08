import { describe, expect, it } from 'vitest';

import {
  classifyEnterpriseAiDelta,
  formatEnterpriseAiNodeLabel,
  formatEnterpriseAiProgressText,
  getEnterpriseAiStageText,
  isSpecificEnterpriseAiProgressText,
  sanitizeEnterpriseAiText,
} from '../presentation';

describe('enterprise AI presentation helpers', () => {
  it('uses server stage text when provided', () => {
    expect(getEnterpriseAiStageText('querying', '正在按公司读取数据')).toBe('按公司读取数据');
    expect(getEnterpriseAiStageText('querying', '正在读取当前公司的只读数据')).toBe('查询当前公司的经营数据');
  });

  it('hides provider and internal artifact wording from boss-facing answers', () => {
    const text = sanitizeEnterpriseAiText(
      'DeepSeek 通过 SQL 计算。\n计算结果已保存至 results/dataset_count.json。\n结论：1177 个。',
    );

    expect(text).toContain('助手服务');
    expect(text).toContain('数据查询');
    expect(text).toContain('结论：1177 个。');
    expect(text).not.toContain('results/dataset_count.json');
  });

  it('removes low-level runtime details from boss-facing text', () => {
    const text = sanitizeEnterpriseAiText(
      [
        '我会读取 enterprise_ai.browser_collection_records 数据表。',
        '接下来在 scripts/analyze.py 里计算。',
        '正在读取环境文件和上下文文件。',
        '采集任务 browser-123 覆盖了订单。',
        '结论：当前可见数据收入 100 元。',
      ].join('\n'),
    );

    expect(text).toContain('结论：当前可见数据收入 100 元。');
    expect(text).not.toContain('enterprise_ai');
    expect(text).not.toContain('数据表');
    expect(text).not.toContain('scripts');
    expect(text).not.toContain('环境文件');
    expect(text).not.toContain('上下文文件');
    expect(text).not.toContain('采集任务');
  });

  it('rewrites execution environment wording in streamed progress', () => {
    const classified = classifyEnterpriseAiDelta('过程：开始核对6月收入差异。先读取执行环境。');

    expect(classified).toEqual({
      kind: 'progress',
      text: '开始核对6月收入差异。先确认可用数据范围。',
    });
  });

  it('removes raw markdown emphasis markers from final text', () => {
    const text = sanitizeEnterpriseAiText('最终答案：**本月收入**为 **100 元**。');

    expect(text).toBe('最终答案：本月收入为 100 元。');
  });

  it('formats running node labels without duplicating the loading prefix', () => {
    expect(formatEnterpriseAiNodeLabel('正在计算并校验数据')).toBe('计算并校验数据');
    expect(formatEnterpriseAiNodeLabel('查询经营数据')).toBe('查询经营数据');
  });

  it('formats progress text without the stiff running prefix', () => {
    expect(formatEnterpriseAiProgressText('正在查询博宽订单覆盖情况。')).toBe('查询博宽订单覆盖情况。');
    expect(formatEnterpriseAiProgressText('正在计算商品毛利。')).toBe('计算商品毛利。');
    expect(formatEnterpriseAiProgressText('理解业务问题')).toBe('理解业务问题');
  });

  it('classifies concrete progress updates separately from final answers', () => {
    expect(classifyEnterpriseAiDelta('过程：我先检查收入、退款和费用覆盖情况。')).toEqual({
      kind: 'progress',
      text: '我先检查收入、退款和费用覆盖情况。',
    });
    expect(classifyEnterpriseAiDelta('正在查询博宽订单覆盖情况。')).toEqual({
      kind: 'progress',
      text: '正在查询博宽订单覆盖情况。',
    });
    expect(classifyEnterpriseAiDelta('最终答案：本月已接入口径收入 100 元。')).toEqual({
      kind: 'answer',
      text: '本月已接入口径收入 100 元。',
    });
  });

  it('distinguishes real operation progress from generic stage wording', () => {
    expect(isSpecificEnterpriseAiProgressText('正在查询博宽订单覆盖情况。')).toBe(true);
    expect(isSpecificEnterpriseAiProgressText('正在计算商品毛利。')).toBe(true);
    expect(isSpecificEnterpriseAiProgressText('正在理解业务问题')).toBe(false);
    expect(isSpecificEnterpriseAiProgressText('正在整理本轮问题需要的数据。')).toBe(false);
    expect(isSpecificEnterpriseAiProgressText('正在整理业务结论')).toBe(false);
  });

  it('removes internal view columns from markdown tables', () => {
    const text = sanitizeEnterpriseAiText([
      '| 指标 | 视图 | 金额 |',
      '| --- | --- | --- |',
      '| 收入 | enterprise_ai.browser_collection_records | 100 |',
    ].join('\n'));

    expect(text).toContain('| 指标 | 金额 |');
    expect(text).toContain('| 收入 | 100 |');
    expect(text).not.toContain('视图');
    expect(text).not.toContain('enterprise_ai');
  });

  it('removes internal view rows and markdown emphasis from boss-facing tables', () => {
    const text = sanitizeEnterpriseAiText([
      '| 视图 | enterprise_ai.browser_collection_records |',
      '| --- | --- |',
      '| **店铺** | **收入** |',
      '| 旗舰店 | **100 元** |',
    ].join('\n'));

    expect(text).toContain('| 店铺 | 收入 |');
    expect(text).toContain('| 旗舰店 | 100 元 |');
    expect(text).not.toContain('视图');
    expect(text).not.toContain('enterprise_ai');
    expect(text).not.toContain('**');
  });
});
