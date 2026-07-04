import { describe, expect, it } from 'vitest';

import {
  classifyEnterpriseAiDelta,
  formatEnterpriseAiNodeLabel,
  getEnterpriseAiStageText,
  sanitizeEnterpriseAiText,
} from '../presentation';

describe('enterprise AI presentation helpers', () => {
  it('uses server stage text when provided', () => {
    expect(getEnterpriseAiStageText('querying', '正在按公司读取数据')).toBe('正在按公司读取数据');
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
    expect(formatEnterpriseAiNodeLabel('正在执行计算并校验关键数字')).toBe('执行计算并校验关键数字');
    expect(formatEnterpriseAiNodeLabel('读取经营数据')).toBe('读取经营数据');
  });

  it('classifies concrete progress updates separately from final answers', () => {
    expect(classifyEnterpriseAiDelta('过程：我先检查收入、退款和费用覆盖情况。')).toEqual({
      kind: 'progress',
      text: '我先检查收入、退款和费用覆盖情况。',
    });
    expect(classifyEnterpriseAiDelta('最终答案：本月已接入口径收入 100 元。')).toEqual({
      kind: 'answer',
      text: '本月已接入口径收入 100 元。',
    });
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
