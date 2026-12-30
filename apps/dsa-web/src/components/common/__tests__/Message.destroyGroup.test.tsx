import { act, fireEvent, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { AppMessage } from '../Message';

describe('AppMessage.destroyGroup', () => {
  beforeEach(() => {
    act(() => AppMessage.destroy());
    window.localStorage.clear();
    document.querySelectorAll('[data-global-message-host]').forEach((node) => node.remove());
  });

  afterEach(() => {
    act(() => AppMessage.destroy());
    window.localStorage.clear();
  });

  it('按 groupKey 移除整组聚合浮窗，保留其他浮窗', async () => {
    act(() => {
      AppMessage.warning({ message: 'LH1', groupKey: 'lh', groupLabel: '预测四价 LH 预警', duration: 60000 });
      AppMessage.warning({ message: 'LH2', groupKey: 'lh', groupLabel: '预测四价 LH 预警', duration: 60000 });
      AppMessage.info({ message: '其他提醒', duration: 60000 });
    });

    const host = () => document.querySelector('[data-global-message-host]');
    await waitFor(() => expect(host()?.children.length).toBe(2)); // LH 聚合卡 1 张 + 单条 1 张

    act(() => AppMessage.destroyGroup('lh'));
    await waitFor(() => expect(host()?.children.length).toBe(1));
    expect(host()?.textContent).toContain('其他提醒');
    expect(host()?.textContent).not.toContain('预测四价 LH 预警');
  });

  it('不存在的 groupKey 不抛错也不影响现有浮窗', async () => {
    act(() => AppMessage.info({ message: '保留我', duration: 60000 }));
    await waitFor(() => expect(document.querySelector('[data-global-message-host]')?.textContent).toContain('保留我'));
    expect(() => AppMessage.destroyGroup('not-exist')).not.toThrow();
    await waitFor(() => expect(document.querySelector('[data-global-message-host]')?.textContent).toContain('保留我'));
  });

  it('浮层容器固定在左下角而不是右上角，避免遮挡页头与吸顶页签条', async () => {
    act(() => AppMessage.info({ message: '底部浮层', duration: 60000 }));
    const host = document.querySelector('[data-global-message-host]') as HTMLElement;
    await waitFor(() => expect(host?.textContent).toContain('底部浮层'));
    expect(host.className).toContain('bottom-20');
    expect(host.className).toContain('md:left-4');
    expect(host.className).toContain('md:bottom-4');
    expect(host.className).not.toContain('top-4');
  });

  it('分组内条目按严重度排序，折叠时只显示最严重的一条', async () => {
    act(() => {
      AppMessage.warning({ message: 'W', groupKey: 'exit', groupLabel: '🚪 离场提醒', groupTitle: 'A (000001)', duration: 60000 });
      AppMessage.error({ message: 'E', groupKey: 'exit', groupLabel: '🚪 离场提醒', groupTitle: 'B (000002)', duration: 60000 });
    });
    const host = document.querySelector('[data-global-message-host]') as HTMLElement;
    await waitFor(() => expect(host.textContent).toContain('🚪 离场提醒'));

    // 默认折叠：只露最严重的 error 条目，warning 条目收在展开区
    expect(within(host).getByRole('button', { name: '直达「B (000002)」控制台详情' })).toBeInTheDocument();
    expect(within(host).queryByRole('button', { name: '直达「A (000001)」控制台详情' })).not.toBeInTheDocument();

    fireEvent.click(within(host).getByRole('button', { name: /展开全部/ }));
    const labels = within(host)
      .getAllByRole('button')
      .map((button) => button.getAttribute('aria-label'))
      .filter((label): label is string => Boolean(label?.startsWith('直达')));
    expect(labels[0]).toBe('直达「B (000002)」控制台详情');
    expect(labels[1]).toBe('直达「A (000001)」控制台详情');
  });

  it('点击「今日不再提示」移除该组，且当天同组提醒不再弹出', async () => {
    act(() => {
      AppMessage.warning({ message: 'LH1', groupKey: 'lh', groupLabel: '预测四价 LH 预警', duration: 60000 });
    });
    const host = document.querySelector('[data-global-message-host]') as HTMLElement;
    await waitFor(() => expect(host.textContent).toContain('预测四价 LH 预警'));

    fireEvent.click(within(host).getByTestId('notice-group-mute-today'));
    await waitFor(() => expect(host.textContent).not.toContain('预测四价 LH 预警'));

    // 当天再次推送同组提醒：直接忽略，不重新弹出
    act(() => {
      AppMessage.warning({ message: 'LH2', groupKey: 'lh', groupLabel: '预测四价 LH 预警', duration: 60000 });
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(host.textContent).not.toContain('预测四价 LH 预警');
  });
});
