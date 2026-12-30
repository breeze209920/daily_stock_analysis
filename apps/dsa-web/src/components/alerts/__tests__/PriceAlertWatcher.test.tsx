import { act, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ALERT_POPUP_ENABLED_KEY, ALERT_POPUPS_CLEARED_EVENT } from '../../../utils/persistedFlag';
import { PriceAlertWatcher } from '../PriceAlertWatcher';

const { listTriggersMock } = vi.hoisted(() => ({ listTriggersMock: vi.fn() }));

vi.mock('../../../api/alerts', () => ({
  alertsApi: { listTriggers: listTriggersMock },
}));

const trigger = (overrides: Record<string, unknown> = {}) => ({
  id: 11,
  ruleId: 3,
  target: '300450',
  observedValue: 36.73,
  threshold: 37.1,
  reason: '先导智能（300450）现价 36.73 元进入低位区间 36.50~37.10。较昨收 -1.20%；位于今日 36.60~37.50 区间的 14% 分位',
  dataSource: 'realtime_quote',
  dataTimestamp: '2026-10-13T13:31:00+08:00',
  triggeredAt: '2026-10-13T13:31:05+08:00',
  status: 'triggered',
  ...overrides,
});

const respond = (items: unknown[]) =>
  listTriggersMock.mockResolvedValue({ items, total: items.length, page: 1, pageSize: 20 });

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe('PriceAlertWatcher 智能提醒弹窗', () => {
  it('首屏只对齐游标不弹历史，之后的新触发以醒目弹窗推出（含名称/现价/信号/参考/趋势）', async () => {
    respond([trigger({ id: 10 })]);
    render(<PriceAlertWatcher pollMs={20} />);

    // 首轮：历史触发只用来对齐游标，不该弹
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByTestId('price-alert-popup')).toBeNull();

    respond([trigger({ id: 10 }), trigger({ id: 11 })]);
    const popup = await screen.findByTestId('price-alert-popup');

    expect(popup.textContent).toContain('先导智能 300450');
    expect(popup.textContent).toContain('现价 36.73');
    expect(popup.textContent).toContain('参考 37.10');
    expect(popup.textContent).toContain('进入低位区间 36.50~37.10');
    expect(popup.textContent).toContain('较昨收 -1.20%');
  });

  it('同一条触发只弹一次（按 id 去重），非实时价类信号不弹', async () => {
    respond([]);
    render(<PriceAlertWatcher pollMs={20} />);
    await act(async () => {
      await Promise.resolve();
    });

    // 组合风控类信号（data_source=portfolio_risk）不弹
    respond([trigger({ id: 12, dataSource: 'portfolio_risk', reason: '组合回撤超限' })]);
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByTestId('price-alert-popup')).toBeNull();

    respond([trigger({ id: 12, dataSource: 'portfolio_risk' }), trigger({ id: 13 })]);
    const popup = await screen.findByTestId('price-alert-popup');
    expect(popup.textContent).toContain('36.73');

    // 同一批再拉一次：id 未前进 → 不再重复弹
    respond([trigger({ id: 13 })]);
    await act(async () => {
      await Promise.resolve();
    });
    await waitFor(() => expect(screen.getAllByTestId('price-alert-popup')).toHaveLength(1));
    expect(screen.getAllByRole('alert')).toHaveLength(1);
  });

  it('点「知道了」立即收起，点「静音 30 分钟」后不再弹新提醒', async () => {
    respond([]);
    render(<PriceAlertWatcher pollMs={20} />);
    await act(async () => {
      await Promise.resolve();
    });

    respond([trigger({ id: 21 })]);
    const popup = await screen.findByTestId('price-alert-popup');
    screen.getByRole('button', { name: /知道了/ }).click();
    await waitFor(() => expect(screen.queryByTestId('price-alert-popup')).toBeNull());

    respond([trigger({ id: 21 }), trigger({ id: 22 })]);
    await screen.findByTestId('price-alert-popup');
    screen.getByRole('button', { name: /静音 30 分钟/ }).click();
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());

    respond([trigger({ id: 22 }), trigger({ id: 23 })]);
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByRole('alert')).toBeNull();
    expect(popup).toBeTruthy();
  });

  it('预警弹窗总开关关闭时不弹新提醒，广播关闭事件立即收起已展示卡片', async () => {
    respond([]);
    render(<PriceAlertWatcher pollMs={20} />);
    await act(async () => {
      await Promise.resolve();
    });

    respond([trigger({ id: 31 })]);
    await screen.findByTestId('price-alert-popup');

    window.localStorage.setItem(ALERT_POPUP_ENABLED_KEY, 'false');
    act(() => {
      window.dispatchEvent(new Event(ALERT_POPUPS_CLEARED_EVENT));
    });
    await waitFor(() => expect(screen.queryByTestId('price-alert-popup')).toBeNull());

    respond([trigger({ id: 31 }), trigger({ id: 32 })]);
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByTestId('price-alert-popup')).toBeNull();
  });
});
