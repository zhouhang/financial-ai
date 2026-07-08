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
    expect(screen.getByText('确认口径')).toBeTruthy();
    expect(screen.getByText('查询数据')).toBeTruthy();
  });

  it('shows the current stage as a loading status instead of a card grid', () => {
    render(
      <EnterpriseAiStageTimeline
        currentStage="running"
        stages={[
          { stage: 'querying', text: '正在查询经营数据', createdAt: new Date() },
          { stage: 'running', text: '正在计算并校验数据', createdAt: new Date() },
        ]}
      />,
    );

    expect(screen.getByRole('status').textContent).toContain('计算并校验数据');
    expect(screen.getByLabelText('分析阶段')).toBeTruthy();
  });
});
