import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { BrowserCollectionPolicyFields } from '../../src/components/browserCollection/BrowserCollectionPolicyFields';
import {
  browserCollectionPolicySummary,
  type BrowserCollectionPolicyFormValue,
} from '../../src/components/browserCollectionPolicy';

const VALUE: BrowserCollectionPolicyFormValue = {
  enabled: true,
  lookbackDays: 15,
  forceRecollect: true,
  readyAfter: '11:00',
  windowMinutes: 120,
  retryUntil: '19:00',
  priority: 60,
};

afterEach(cleanup);

describe('BrowserCollectionPolicyFields', () => {
  it('summarizes policy in business language', () => {
    expect(browserCollectionPolicySummary(VALUE)).toBe(
      '每日自动采集；回看 15 天；11:00 后执行；19:00 前允许空结果重试；重新采集历史成功日期',
    );
  });

  it('renders every policy control including priority', () => {
    const onChange = vi.fn();
    render(<BrowserCollectionPolicyFields value={VALUE} onChange={onChange} />);

    expect(screen.getByLabelText('启用每日自动采集')).toBeInTheDocument();
    expect(screen.getByLabelText('最早采集时间')).toBeInTheDocument();
    expect(screen.getByLabelText('空结果重试截止')).toBeInTheDocument();
    expect(screen.getByLabelText('打散窗口分钟')).toBeInTheDocument();
    expect(screen.getByLabelText('回看天数')).toBeInTheDocument();
    expect(screen.getByLabelText('优先级')).toBeInTheDocument();
    expect(screen.getByLabelText('强制重新采集历史成功日期')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('优先级'), { target: { value: '75' } });
    expect(onChange).toHaveBeenCalledWith({ ...VALUE, priority: 75 });
  });
});
