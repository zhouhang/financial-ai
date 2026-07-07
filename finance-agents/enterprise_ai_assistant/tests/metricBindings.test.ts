import { describe, it, expect } from 'vitest';
import { parseRowFilter, validateBinding } from '../src/answerTrust/metricBindings.js';

describe('parseRowFilter', () => {
  it('解析等值', () => {
    expect(parseRowFilter("order_type = '供货'")).toEqual([{ column: 'order_type', op: '=', values: ['供货'] }]);
  });
  it('解析 IN 与 AND', () => {
    expect(parseRowFilter("order_type = '供货' AND form_type IN ('正向交易','退款')")).toEqual([
      { column: 'order_type', op: '=', values: ['供货'] },
      { column: 'form_type', op: 'IN', values: ['正向交易', '退款'] },
    ]);
  });
  it('拒绝非法表达式(子查询/函数/OR)', () => {
    expect(parseRowFilter('order_type = foo()')).toBeNull();
    expect(parseRowFilter("a='1' OR b='2'")).toBeNull();
    expect(parseRowFilter('1=1; DROP TABLE x')).toBeNull();
  });
  it('空过滤返回空数组', () => {
    expect(parseRowFilter(null)).toEqual([]);
  });
});

describe('validateBinding', () => {
  const cols = ['tax_sale_amount', 'order_type', 'biz_date'];
  it('接受合法绑定', () => {
    const r = validateBinding(
      { metric_code: 'cogs', field: 'tax_sale_amount', agg: 'SUM', row_filter: "order_type = '供货'", date_field: 'biz_date', status: 'manual_confirmed' },
      cols,
    );
    expect(r.ok).toBe(true);
  });
  it('拒绝非 canonical 指标', () => {
    const r = validateBinding({ metric_code: 'gross_profit', field: 'tax_sale_amount', agg: 'SUM', row_filter: null, date_field: 'biz_date' }, cols);
    expect(r).toEqual({ ok: false, reason: expect.stringContaining('canonical') });
  });
  it('拒绝引用不存在的列', () => {
    const r = validateBinding({ metric_code: 'cogs', field: 'not_a_col', agg: 'SUM', row_filter: null, date_field: 'biz_date' }, cols);
    expect(r.ok).toBe(false);
  });
  it('拒绝 row_filter 引用不存在的列', () => {
    const r = validateBinding({ metric_code: 'cogs', field: 'tax_sale_amount', agg: 'SUM', row_filter: "ghost = '1'", date_field: 'biz_date' }, cols);
    expect(r.ok).toBe(false);
  });
  it('拒绝缺失 date_field', () => {
    const r = validateBinding({ metric_code: 'cogs', field: 'tax_sale_amount', agg: 'SUM', row_filter: null }, cols);
    expect(r.ok).toBe(false);
  });
  it('date_field=biz_date 是运行时列，payload 列里没有也必须接受（与 Python 种子校验对齐）', () => {
    // 真实数据集的 schema_summary.columns 只有业务字段，不含采集记录层的 biz_date。
    const payloadOnlyCols = ['tax_sale_amount', 'order_type'];
    const r = validateBinding(
      { metric_code: 'cogs', field: 'tax_sale_amount', agg: 'SUM', row_filter: "order_type = '供货'", date_field: 'biz_date', status: 'manual_confirmed' },
      payloadOnlyCols,
    );
    expect(r.ok).toBe(true);
  });
  it('biz_date 例外仅限 date_field，不放行 field 或 row_filter 引用', () => {
    const payloadOnlyCols = ['tax_sale_amount', 'order_type'];
    const r = validateBinding(
      { metric_code: 'cogs', field: 'biz_date', agg: 'SUM', row_filter: null, date_field: 'biz_date' },
      payloadOnlyCols,
    );
    expect(r.ok).toBe(false);
  });
});
