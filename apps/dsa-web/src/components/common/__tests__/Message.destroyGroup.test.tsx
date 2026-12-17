import { act, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { AppMessage } from '../Message';

describe('AppMessage.destroyGroup', () => {
  beforeEach(() => {
    act(() => AppMessage.destroy());
    document.querySelectorAll('[data-global-message-host]').forEach((node) => node.remove());
  });

  afterEach(() => {
    act(() => AppMessage.destroy());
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
});
