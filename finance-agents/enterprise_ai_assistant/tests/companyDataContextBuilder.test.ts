import { describe, expect, it } from 'vitest';

import { buildCompanyDataContextPack } from '../src/context/companyDataContextBuilder.js';
import type { CompanyDataContextSnapshot } from '../src/context/companyDataContextDataRepository.js';

function snapshot(): CompanyDataContextSnapshot {
  return {
    datasets: [
      {
        id: 'dataset-1',
        data_source_id: 'source-1',
        resource_key: 'orders',
        dataset_code: 'orders',
        dataset_name: '订单明细',
        business_domain: 'ecommerce',
        business_object_type: 'sold_orders',
        grain: 'order',
        publish_status: 'published',
        health_status: 'healthy',
        search_text: '订单 收入 店铺',
        schema_summary: {
          columns: [
            { name: '店铺名称', data_type: 'string' },
            { name: '订单实际金额', data_type: 'decimal' },
            { name: '订单编号', data_type: 'string' },
          ],
        },
        meta: {
          semantic_profile: {
            business_name: '店铺订单',
            business_description: '订单收入数据',
            key_fields: ['订单编号'],
            field_label_map: { 店铺名称: '店铺名称', 订单实际金额: '收入金额' },
            fields: [
              {
                raw_name: '店铺名称',
                semantic_type: 'dimension',
                business_role: 'name',
                confidence: 0.95,
                confirmed_by_user: true,
              },
              {
                raw_name: '订单实际金额',
                semantic_type: 'amount',
                business_role: 'amount',
                confidence: 0.8,
                confirmed_by_user: false,
              },
              {
                raw_name: '订单编号',
                semantic_type: 'identifier',
                business_role: 'identifier',
                confidence: 0.9,
                confirmed_by_user: true,
              },
            ],
            low_confidence_fields: ['订单实际金额'],
          },
        },
        updated_at: '2026-07-03T04:00:00.000Z',
      },
    ],
    datasetStatsByDatasetId: new Map(),
    browserStatsByDatasetId: new Map([
      [
        'dataset-1',
        {
          dataset_id: 'dataset-1',
          row_count: '88',
          active_count: '87',
          biz_date_count: '3',
          min_biz_date: '2026-07-01',
          max_biz_date: '2026-07-03',
          data_cutoff: '2026-07-03T04:00:00.000Z',
        },
      ],
    ]),
    bindingUsage: [
      {
        data_source_id: 'source-1',
        resource_key: 'orders',
        used_by_recon_count: '1',
        used_by_proc_count: '0',
        used_by_generic_count: '0',
        used_by_execution_count: '2',
      },
    ],
    rollupUpdatedAt: '2026-07-03T03:00:00.000Z',
  };
}

describe('buildCompanyDataContextPack', () => {
  it('builds pack from schema summary and preserves generic roles with separate business meanings', () => {
    const pack = buildCompanyDataContextPack({
      companyId: 'company-1',
      snapshot: snapshot(),
      generatedAt: '2026-07-03T05:00:00.000Z',
    });

    expect(pack.packType).toBe('company_data_context');
    expect(pack.datasets).toHaveLength(1);
    expect(pack.datasets[0].businessName).toBe('店铺订单');
    expect(pack.datasets[0].columns[0]).toMatchObject({
      name: '店铺名称',
      semanticType: 'dimension',
      businessRole: 'name',
      businessMeanings: ['shop'],
    });
    expect(pack.datasets[0].columns[1]).toMatchObject({
      name: '订单实际金额',
      displayName: '收入金额',
      semanticType: 'amount',
      businessRole: 'amount',
      businessMeanings: ['revenue'],
      confidence: 0.8,
      confirmedByUser: false,
    });
    expect(pack.datasets[0].columns[2]).toMatchObject({
      businessRole: 'identifier',
      businessMeanings: ['order_id'],
    });
    expect(pack.datasets[0].stats.rowCount).toBe(88);
    expect(pack.datasets[0].usage.usedByReconCount).toBe(1);
    expect(pack.datasets[0].usage.usedByExecutionCount).toBe(2);
    expect(pack.availableAnalysis).toContain('收入分析');
    expect(pack.queryExamples.some((item) => item.intent.includes('收入'))).toBe(true);
    expect(pack.dataGaps.some((gap) => gap.metric === '完整成本')).toBe(true);
  });

  it('does not treat unknown health as a hard data gap', () => {
    const nextSnapshot = snapshot();
    nextSnapshot.datasets[0].health_status = 'unknown';

    const pack = buildCompanyDataContextPack({
      companyId: 'company-1',
      snapshot: nextSnapshot,
      generatedAt: '2026-07-03T05:00:00.000Z',
    });

    expect(pack.dataGaps.some((gap) => gap.type === 'data_health')).toBe(false);
    expect(pack.coverageNotes?.some((note) => note.includes('健康状态未检查'))).toBe(true);
  });

  it('adds hard health gaps only for error auth_expired or disabled datasets', () => {
    const nextSnapshot = snapshot();
    nextSnapshot.datasets[0].health_status = 'auth_expired';

    const pack = buildCompanyDataContextPack({
      companyId: 'company-1',
      snapshot: nextSnapshot,
      generatedAt: '2026-07-03T05:00:00.000Z',
    });

    expect(pack.dataGaps.some((gap) => gap.type === 'data_health')).toBe(true);
  });

  it('changes source hash when semantic metadata changes', () => {
    const first = buildCompanyDataContextPack({
      companyId: 'company-1',
      snapshot: snapshot(),
      generatedAt: '2026-07-03T05:00:00.000Z',
    });
    const nextSnapshot = snapshot();
    const semanticProfile = nextSnapshot.datasets[0].meta.semantic_profile as {
      field_label_map: Record<string, string>;
    };
    semanticProfile.field_label_map.订单实际金额 = '实收收入';
    const second = buildCompanyDataContextPack({
      companyId: 'company-1',
      snapshot: nextSnapshot,
      generatedAt: '2026-07-03T05:00:00.000Z',
    });

    expect(second.sourceHash).not.toBe(first.sourceHash);
  });

  it('marks common bill and order fields with revenue and date口径 meanings', () => {
    const nextSnapshot = snapshot();
    nextSnapshot.datasets[0].schema_summary = {
      columns: [
        { name: '买家实付金额', data_type: 'decimal' },
        { name: '订单实际金额（元）', data_type: 'decimal' },
        { name: '账期', data_type: 'string' },
        { name: '打款时间', data_type: 'datetime' },
        { name: '下单时间', data_type: 'datetime' },
      ],
    };
    nextSnapshot.datasets[0].meta = {
      semantic_profile: {
        fields: [
          { raw_name: '买家实付金额', semantic_type: 'amount', business_role: 'amount' },
          { raw_name: '订单实际金额（元）', semantic_type: 'amount', business_role: 'amount' },
          { raw_name: '账期', semantic_type: 'time', business_role: 'time' },
          { raw_name: '打款时间', semantic_type: 'time', business_role: 'time' },
          { raw_name: '下单时间', semantic_type: 'time', business_role: 'time' },
        ],
      },
    };

    const pack = buildCompanyDataContextPack({
      companyId: 'company-1',
      snapshot: nextSnapshot,
      generatedAt: '2026-07-03T05:00:00.000Z',
    });
    const meaningsByName = new Map(
      pack.datasets[0].columns.map((column) => [column.name, column.businessMeanings]),
    );

    expect(meaningsByName.get('买家实付金额')).toContain('revenue');
    expect(meaningsByName.get('订单实际金额（元）')).toContain('revenue');
    expect(meaningsByName.get('账期')).toEqual(expect.arrayContaining(['date', 'settlement_date']));
    expect(meaningsByName.get('打款时间')).toEqual(expect.arrayContaining(['date', 'settlement_date']));
    expect(meaningsByName.get('下单时间')).toEqual(expect.arrayContaining(['date', 'order_date']));
  });

  it('reads and validates metric bindings from meta.semantic_profile.metrics', () => {
    const nextSnapshot = snapshot();
    nextSnapshot.datasets[0].schema_summary = {
      columns: [
        { name: 'tax_sale_amount', data_type: 'decimal' },
        { name: 'order_type', data_type: 'string' },
        { name: 'biz_date', data_type: 'date' },
      ],
    };
    nextSnapshot.datasets[0].meta = {
      semantic_profile: {
        metrics: [
          {
            metric_code: 'cogs',
            field: 'tax_sale_amount',
            agg: 'SUM',
            row_filter: "order_type = '供货'",
            date_field: 'biz_date',
            status: 'manual_confirmed',
          },
          {
            metric_code: 'revenue',
            field: 'not_a_real_column',
            agg: 'SUM',
            date_field: 'biz_date',
            status: 'manual_confirmed',
          },
        ],
      },
    };

    const pack = buildCompanyDataContextPack({
      companyId: 'company-1',
      snapshot: nextSnapshot,
      generatedAt: '2026-07-03T05:00:00.000Z',
    });

    expect(pack.datasets[0].metrics).toEqual([
      {
        metricCode: 'cogs',
        field: 'tax_sale_amount',
        agg: 'SUM',
        rowFilter: "order_type = '供货'",
        dateField: 'biz_date',
        status: 'manual_confirmed',
      },
    ]);
  });

  it('sets metrics to an empty array when semantic_profile has no metrics', () => {
    const pack = buildCompanyDataContextPack({
      companyId: 'company-1',
      snapshot: snapshot(),
      generatedAt: '2026-07-03T05:00:00.000Z',
    });

    expect(pack.datasets[0].metrics).toEqual([]);
  });
});
