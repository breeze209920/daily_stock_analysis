import { act, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { AppMessage } from '../Message';
import { ALERT_POPUP_ENABLED_KEY } from '../../../utils/persistedFlag';

const host = () => document.querySelector('[data-global-message-host]');

describe('预警弹窗总开关（AppMessage alert 拦截）', () => {
  beforeEach(() => {
    act(() => AppMessage.destroy());
    window.localStorage.clear();
    document.querySelectorAll('[data-global-message-host]').forEach((node) => node.remove());
  });

  afterEach(() => {
    act(() => AppMessage.destroy());
    window.localStorage.clear();
  });

  it('开关开启时，带 alert 标记的单条与分组预警浮窗正常弹出', async () => {
    act(() => {
      AppMessage.warning({ message: '大盘暴跌', alert: true, duration: 60000 });
      AppMessage.warning({
        message: '离场提醒单条',
        alert: true,
        groupKey: 'exit',
        groupLabel: '🚪 离场提醒',
        groupTitle: 'A (000001)',
        duration: 60000,
      });
    });
    await waitFor(() => {
      expect(host()?.textContent).toContain('大盘暴跌');
      expect(host()?.textContent).toContain('离场提醒');
    });
  });

  it('开关关闭时，带 alert 标记的预警浮窗被静默拦截，普通操作提示不受影响', async () => {
    window.localStorage.setItem(ALERT_POPUP_ENABLED_KEY, 'false');
    act(() => {
      AppMessage.warning({ message: '持仓止盈预警', alert: true, duration: 60000 });
      AppMessage.info({
        message: '目标价单条',
        alert: true,
        groupKey: 'target',
        groupLabel: '🎯 目标价提醒',
        groupTitle: 'B (000002)',
        duration: 60000,
      });
      AppMessage.success({ message: '保存成功', duration: 60000 });
    });
    await waitFor(() => expect(host()?.textContent).toContain('保存成功'));
    expect(host()?.textContent).not.toContain('持仓止盈预警');
    expect(host()?.textContent).not.toContain('目标价提醒');
  });

  it('关闭开关后新推送的同类分组预警也不再出现', async () => {
    act(() => {
      AppMessage.warning({
        message: 'LH 预警',
        alert: true,
        groupKey: 'lh',
        groupLabel: '📐 预测四价 LH 预警',
        groupTitle: 'C (600036)',
        duration: 60000,
      });
    });
    await waitFor(() => expect(host()?.textContent).toContain('预测四价 LH 预警'));

    window.localStorage.setItem(ALERT_POPUP_ENABLED_KEY, 'false');
    act(() => {
      AppMessage.warning({
        message: 'LH 预警 2',
        alert: true,
        groupKey: 'lh',
        groupLabel: '📐 预测四价 LH 预警',
        groupTitle: 'D (600030)',
        duration: 60000,
      });
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    // 已存在的卡片不因后续推送加倍；新一条不会叠加进分组
    expect(host()?.textContent).toContain('预测四价 LH 预警');
    expect(host()?.textContent).not.toContain('D (600030)');
  });

  it('destroyAlerts 清除全部 alert 浮窗（含分组卡）并保留普通操作提示', async () => {
    act(() => {
      AppMessage.warning({
        message: '离场提醒',
        alert: true,
        groupKey: 'exit',
        groupLabel: '🚪 离场提醒',
        groupTitle: 'A (000001)',
        duration: 60000,
      });
      AppMessage.error({ message: '单条风控', alert: true, duration: 60000 });
      AppMessage.success({ message: '保存成功', duration: 60000 });
    });
    await waitFor(() => {
      expect(host()?.textContent).toContain('离场提醒');
      expect(host()?.textContent).toContain('单条风控');
      expect(host()?.textContent).toContain('保存成功');
    });

    act(() => AppMessage.destroyAlerts());
    await waitFor(() => {
      expect(host()?.textContent).toContain('保存成功');
      expect(host()?.textContent).not.toContain('离场提醒');
      expect(host()?.textContent).not.toContain('单条风控');
    });
  });
});
