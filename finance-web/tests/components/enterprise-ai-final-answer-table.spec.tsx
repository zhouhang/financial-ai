import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import MessageBubble from '../../src/components/MessageBubble';
import type { Message } from '../../src/types';

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('Enterprise AI final answer tables', () => {
  it('renders the result table without low-level table controls', () => {
    const message = {
      id: 'enterprise-ai-answer-1',
      role: 'assistant',
      content: [
        '结果如下：',
        '',
        '| 视图 | 字段名 | schema | 内部表 | 商品 | 销售额 |',
        '| --- | --- | --- | --- | --- | ---: |',
        '| internal_view | order_id | public | dw_order | A | 100 |',
      ].join('\n'),
      timestamp: new Date('2026-07-03T10:00:00.000Z'),
      renderContext: 'enterprise_ai_final_answer',
    } as Message & { renderContext: 'enterprise_ai_final_answer' };

    render(<MessageBubble message={message} />);

    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.queryByText('视图')).not.toBeInTheDocument();
    expect(screen.queryByText('字段名')).not.toBeInTheDocument();
    expect(screen.queryByText('schema')).not.toBeInTheDocument();
    expect(screen.queryByText('内部表')).not.toBeInTheDocument();
    expect(screen.queryByText('internal_view')).not.toBeInTheDocument();
    expect(screen.queryByText('order_id')).not.toBeInTheDocument();
    expect(screen.queryByText('dw_order')).not.toBeInTheDocument();
    expect(screen.getByText('销售额')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '紧凑' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '标准' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '展开' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /列/ })).not.toBeInTheDocument();
  });

  it('keeps table controls for normal assistant markdown tables', () => {
    const message: Message = {
      id: 'normal-answer-1',
      role: 'assistant',
      content: [
        '结果如下：',
        '',
        '| 商品 | 销售额 |',
        '| --- | ---: |',
        '| A | 100 |',
      ].join('\n'),
      timestamp: new Date('2026-07-03T10:00:00.000Z'),
    };

    render(<MessageBubble message={message} />);

    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.getByText('视图:')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '紧凑' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '标准' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '展开' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /列/ })).toBeInTheDocument();
  });

  it('renders assistant html tables as safe tables without raw html injection', () => {
    const message = {
      id: 'enterprise-ai-answer-html',
      role: 'assistant',
      content: [
        '结果如下：',
        '<table onclick="window.__xss=1">',
        '<tr><th>商品</th><th>销售额</th></tr>',
        '<tr><td><img src=x onerror="window.__xss=1">A</td><td>100</td></tr>',
        '</table>',
      ].join('\n'),
      timestamp: new Date('2026-07-03T10:00:00.000Z'),
      renderContext: 'enterprise_ai_final_answer',
    } as Message & { renderContext: 'enterprise_ai_final_answer' };

    const { container } = render(<MessageBubble message={message} />);

    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.getByText('A')).toBeInTheDocument();
    expect(screen.getByText('100')).toBeInTheDocument();
    expect(screen.queryByText('视图:')).not.toBeInTheDocument();
    expect(container.innerHTML).not.toContain('onclick');
    expect(container.innerHTML).not.toContain('onerror');
    expect(container.innerHTML).not.toContain('<img');
  });

  it('renders html auth forms safely and submits collected fields', () => {
    const onFormSubmit = vi.fn();
    const message: Message = {
      id: 'auth-form-1',
      role: 'assistant',
      content: [
        '<form id="login-form" onsubmit="window.__xss=1">',
        '<h3><img src=x onerror="window.__xss=1">登录</h3>',
        '<input type="hidden" name="csrf" value="token-1">',
        '<label for="username">账号</label><input id="username" name="username" type="text">',
        '<label for="password">密码</label><input id="password" name="password" type="password">',
        '<button type="submit"><script>window.__xss=1</script>登录</button>',
        '</form>',
      ].join(''),
      timestamp: new Date('2026-07-03T10:00:00.000Z'),
    };

    const { container } = render(<MessageBubble message={message} onFormSubmit={onFormSubmit} />);

    fireEvent.change(screen.getByLabelText('账号'), { target: { value: 'kevin' } });
    fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'secret' } });
    fireEvent.submit(screen.getByRole('button', { name: '登录' }).closest('form') as HTMLFormElement);

    expect(onFormSubmit).toHaveBeenCalledWith({
      form_type: 'login',
      csrf: 'token-1',
      username: 'kevin',
      password: 'secret',
    });
    expect(container.innerHTML).not.toContain('onsubmit');
    expect(container.innerHTML).not.toContain('onerror');
    expect(container.innerHTML).not.toContain('<script');
    expect(container.innerHTML).not.toContain('<img');
  });
});
