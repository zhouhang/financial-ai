import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import Sidebar from '../../src/components/Sidebar';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('侧栏选择任务入口', () => {
  it('只保留对账中心入口，不再展示整理数据和数据对账分组', () => {
    const handleSelectReconEntry = vi.fn();
    vi.stubGlobal('matchMedia', vi.fn(() => ({
      matches: false,
      media: '',
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })));
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(JSON.stringify({ success: true, tasks: [] }), {
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );

    render(
      <Sidebar
        conversations={[]}
        activeConversationId={null}
        activeSection="chat"
        connectionStatus="connected"
        onNewConversation={vi.fn()}
        onSelectConversation={vi.fn()}
        authToken="test-token"
        selectedReconEntry="upload"
        onSelectReconEntry={handleSelectReconEntry}
      />,
    );

    expect(screen.getByText('选择任务')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /对账中心/ })).toBeInTheDocument();
    expect(screen.queryByText('整理数据')).not.toBeInTheDocument();
    expect(screen.queryByText('数据对账')).not.toBeInTheDocument();
    expect(screen.queryByText('上传文件对账')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /对账中心/ }));

    expect(handleSelectReconEntry).toHaveBeenCalledWith('center');
  });
});
