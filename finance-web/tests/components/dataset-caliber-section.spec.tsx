import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import DatasetCaliberSection from '../../src/components/dataConnections/DatasetCaliberSection';

describe('DatasetCaliberSection', () => {
  it('renders metrics with source badges and informational knowledge', () => {
    render(
      <DatasetCaliberSection
        semanticProfile={{
          metrics: [
            { metric_code: 'revenue', field: '用户实付金额(元)', agg: 'SUM', row_filter: null, date_field: 'biz_date', status: 'platform_template', template_version: 1 },
            { metric_code: 'cogs', field: 'tax_sale_amount', agg: 'SUM', row_filter: "order_type = '供货'", date_field: 'biz_date', status: 'manual_confirmed' },
          ],
          date_semantics: { boundary_field: '订单成交时间', settlement_lag: 'T+14', note: '' },
          status_filter: { field: '订单状态', invalid: ['交易关闭'], valid: [], note: '' },
        }}
      />,
    );

    expect(screen.getByText(/收入 = 用户实付金额\(元\) 求和/)).toBeInTheDocument();
    expect(screen.getByText('内置模板 v1')).toBeInTheDocument();
    expect(screen.getByText('已人工确认')).toBeInTheDocument();
    expect(screen.getByText(/成本 = tax_sale_amount 求和（仅 order_type = '供货' 行）/)).toBeInTheDocument();
    expect(screen.getByText(/按 订单成交时间 归属/)).toBeInTheDocument();
    expect(screen.getByText(/剔除 交易关闭/)).toBeInTheDocument();
  });

  it('renders empty state when no caliber exists', () => {
    render(<DatasetCaliberSection semanticProfile={{}} />);
    expect(screen.getByText(/暂无可信口径/)).toBeInTheDocument();
    expect(screen.getByText(/AI 不会用此数据集计算金额/)).toBeInTheDocument();
  });

  it('renders status filter note fallback when invalid list is empty (douyin case)', () => {
    render(
      <DatasetCaliberSection
        semanticProfile={{
          metrics: [
            { metric_code: 'revenue', field: '商家收入', agg: 'SUM', row_filter: null, status: 'manual_confirmed' },
          ],
          status_filter: {
            field: '订单状态',
            invalid: [],
            valid: [],
            note: '完结状态因商品类型而异（电子卡=已使用，实物=已完成），不能用统一状态值判断',
          },
        }}
      />,
    );

    expect(
      screen.getByText(/有效行提示: 订单状态：完结状态因商品类型而异（电子卡=已使用，实物=已完成），不能用统一状态值判断/),
    ).toBeInTheDocument();
  });

  it('renders date semantics note fallback when boundary field and settlement lag are absent', () => {
    render(
      <DatasetCaliberSection
        semanticProfile={{
          metrics: [],
          date_semantics: { boundary_field: null, settlement_lag: null, note: '账期口径因商品类型而异，暂未统一归属字段' },
        }}
      />,
    );

    expect(screen.getByText(/账期口径: 账期口径因商品类型而异，暂未统一归属字段/)).toBeInTheDocument();
  });

  it('shows a distinct green badge for manual_updated metrics', () => {
    render(
      <DatasetCaliberSection
        semanticProfile={{
          metrics: [
            { metric_code: 'revenue', field: '买家实付金额', agg: 'SUM', row_filter: null, status: 'manual_updated' },
          ],
        }}
      />,
    );

    expect(screen.getByText('已人工修改')).toBeInTheDocument();
  });
});
