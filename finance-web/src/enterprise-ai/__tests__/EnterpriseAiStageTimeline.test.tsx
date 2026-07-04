import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import EnterpriseAiStageTimeline from '../EnterpriseAiStageTimeline';

afterEach(() => {
  cleanup();
});

describe('EnterpriseAiStageTimeline', () => {
  it('renders business-facing stage labels', () => {
    render(
      <EnterpriseAiStageTimeline
        currentStage="querying"
        stages={['understanding', 'planning', 'querying']}
      />,
    );

    expect(screen.getByText('理解问题')).toBeTruthy();
    expect(screen.getByText('确定分析步骤')).toBeTruthy();
    expect(screen.getByText('读取数据')).toBeTruthy();
  });

  it('shows the current stage as a loading status instead of a card grid', () => {
    render(
      <EnterpriseAiStageTimeline
        currentStage="running"
        stages={[
          { stage: 'querying', text: '正在读取经营数据', createdAt: new Date() },
          { stage: 'running', text: '正在执行计算并校验关键数字', createdAt: new Date() },
        ]}
      />,
    );

    expect(screen.getByRole('status').textContent).toContain('正在执行计算并校验关键数字');
    expect(screen.getByLabelText('分析阶段')).toBeTruthy();
  });
});
