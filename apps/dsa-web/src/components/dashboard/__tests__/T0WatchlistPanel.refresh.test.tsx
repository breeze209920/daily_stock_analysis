/**
 * T+0 矩阵「刷新链路」回归测试（真实 hook + 真实 SWR，只挡 IO）。
 *
 * 背景：T0WatchlistPanel.test.tsx 把 swr 整个 mock 掉（返回静态 data），
 * 于是"行情怎么刷进来的"实际零覆盖——是否订阅 WS、收起后是否停订、
 * 断流时有没有提示、手动刷新是否真的发请求，都没有断言。
 * 断言的是**契约**：矩阵必须走 WS 推送 + 兜底轮询这条链路，而不是自己闷头轮询。
 */

import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { T0WatchlistPanel } from '../T0WatchlistPanel';

const { batchMock, wsSendMock, wsSubscribeMock, listRulesMock, getLockedStocksMock, getEngineSignalsMock } = vi.hoisted(() => ({
  batchMock: vi.fn(),
  wsSendMock: vi.fn(),
  wsSubscribeMock: vi.fn(),
  listRulesMock: vi.fn(),
  getLockedStocksMock: vi.fn(),
  getEngineSignalsMock: vi.fn(),
}));

const t0WatchlistValue: string[] = ['600519'];
let t0CollapsedValue: boolean | null = null;

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: () => ({
    t0Watchlist: t0WatchlistValue,
    toggleT0: vi.fn(),
    t0Collapsed: t0CollapsedValue,
    setT0Collapsed: vi.fn(),
    turnoverAlertPct: null,
    setTurnoverAlertPct: vi.fn(),
    exitAlertPct: null,
    setExitAlertPct: vi.fn(),
    stockExitAlertMap: {},
    setStockExitAlertPct: vi.fn(),
    getStockExitAlertPct: () => 2,
  }),
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getRealtimeQuotesBatch: batchMock },
}));

vi.mock('../../../api/stocks', () => ({
  stocksApi: { getEngineSignals: getEngineSignalsMock },
}));

vi.mock('../../../api/alerts', () => ({
  alertsApi: { listRules: listRulesMock, createRule: vi.fn(), deleteRule: vi.fn() },
}));

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: { getLockedStocks: getLockedStocksMock },
}));

vi.mock('../../../utils/wsClient', () => ({
  wsClient: { send: wsSendMock, subscribe: wsSubscribeMock },
}));

const quote = (over: Record<string, unknown> = {}) => ({
  stockCode: '600519',
  stockName: '贵州茅台',
  price: 1800.5,
  changePct: 1.2,
  prevClose: 1780,
  isTrading: true,
  updatedAt: '2026-10-15T14:30:12.123456',
  ...over,
});

/** WS 推送回调（矩阵用它把行情推给卡片） */
const wsHandler = () => wsSubscribeMock.mock.calls.at(-1)?.[0] as ((msg: unknown) => void) | undefined;

describe('T0 矩阵刷新链路', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    t0WatchlistValue.length = 0;
    t0WatchlistValue.push('600519');
    t0CollapsedValue = null;
    batchMock.mockResolvedValue({ items: [quote()], total: 1, fetchedAt: 'now' });
    listRulesMock.mockResolvedValue({ items: [] });
    getLockedStocksMock.mockResolvedValue({ data: [] });
    getEngineSignalsMock.mockResolvedValue({ items: [] });
    wsSubscribeMock.mockReturnValue(() => {});
  });

  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('订阅 WebSocket 行情（盘中即时性不再靠 HTTP 轮询猜）', async () => {
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    await waitFor(() => {
      expect(wsSendMock).toHaveBeenCalledWith({ type: 'subscribe_stock', codes: ['600519'] });
    });
    // 首次 HTTP 快照照旧要拉（WS 连不上时它不是唯一来源）
    await waitFor(() => expect(batchMock).toHaveBeenCalled());
  });

  it('WS 推送直接更新卡片价格，无需等下一轮轮询', async () => {
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    await waitFor(() => expect(screen.getAllByText('1800.50').length).toBeGreaterThan(0));

    act(() => {
      wsHandler()?.({ type: 'quote', code: '600519', data: quote({ price: 1888.8, changePct: 6.1 }) });
    });

    expect((await screen.findAllByText('1888.80')).length).toBeGreaterThan(0);
  });

  it('矩阵收起时停止订阅与轮询（不白烧请求）', async () => {
    const { rerender } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
    await waitFor(() => expect(wsSendMock).toHaveBeenCalledWith({ type: 'subscribe_stock', codes: ['600519'] }));

    t0CollapsedValue = true;
    rerender(<T0WatchlistPanel onSelectStock={() => {}} />);

    await waitFor(() => {
      expect(wsSendMock).toHaveBeenCalledWith({ type: 'unsubscribe_stock', codes: ['600519'] });
    });
  });

  it('行情断流时给出可见提示，点击可重试', async () => {
    batchMock.mockRejectedValue(new Error('network down'));
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    const retry = await screen.findByLabelText('行情刷新失败，点击重试');
    const before = batchMock.mock.calls.length;

    batchMock.mockResolvedValue({ items: [quote()], total: 1, fetchedAt: 'now' });
    fireEventClick(retry);

    await waitFor(() => expect(batchMock.mock.calls.length).toBeGreaterThan(before));
    await waitFor(() => expect(screen.queryByLabelText('行情刷新失败，点击重试')).not.toBeInTheDocument());
  });

  it('头部「刷新」按钮触发即时拉取，并展示最近一次行情时间', async () => {
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    const refresh = await screen.findByLabelText('立即刷新行情');
    const before = batchMock.mock.calls.length;
    fireEventClick(refresh);

    await waitFor(() => expect(batchMock.mock.calls.length).toBeGreaterThan(before));
    // updatedAt 是裸上海时间 14:30:12 → 展示按上海时区，不被浏览器时区改写
    expect(await screen.findByText('更新 14:30:12')).toBeInTheDocument();
  });
});

/** 小包装，避免测试里到处 import fireEvent */
function fireEventClick(el: Element) {
  act(() => {
    el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  });
}
