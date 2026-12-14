import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { SWRConfig } from 'swr';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useHoldingsOverview } from '../useHoldingsOverview';
import type { RealtimeQuote } from '../../api/kline';

const { getAccount, listPositions, listRules, listTriggers, getLockedStocks } = vi.hoisted(() => ({
  getAccount: vi.fn(),
  listPositions: vi.fn(),
  listRules: vi.fn(),
  listTriggers: vi.fn(),
  getLockedStocks: vi.fn(),
}));

const { quotesRef } = vi.hoisted(() => ({ quotesRef: { current: new Map<string, RealtimeQuote>() } }));

vi.mock('../../api/sim', () => ({
  simApi: { getAccount, listPositions },
}));

vi.mock('../../api/alerts', () => ({
  alertsApi: { listRules, listTriggers },
}));

vi.mock('../../api/lockedStocks', () => ({
  lockedStocksApi: { getLockedStocks },
}));

vi.mock('../useRealtimeQuote', () => ({
  useRealtimeQuotesBatch: () => ({ quotes: quotesRef.current, isLoading: false, error: null, refresh: vi.fn() }),
}));

function wrapper({ children }: { children: ReactNode }) {
  return (
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      {children}
    </SWRConfig>
  );
}

const position = (overrides: Record<string, unknown>) => ({
  id: 1,
  accountId: 7,
  symbol: '600519',
  name: '贵州茅台',
  market: 'cn',
  quantity: 200,
  availableQuantity: 200,
  frozenQuantity: 0,
  avgCost: 10,
  lastPrice: 10,
  marketValue: 2000,
  unrealizedPnl: 200,
  pnlPct: 5,
  realizedPnl: 0,
  updatedAt: '2026-11-11T10:00:00',
  ...overrides,
});

describe('useHoldingsOverview', () => {
  beforeEach(() => {
    getAccount.mockReset().mockResolvedValue({ id: 7, cashAvailable: 5000 });
    listPositions.mockReset().mockResolvedValue([]);
    listRules.mockReset().mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 100 });
    listTriggers.mockReset().mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 50 });
    getLockedStocks.mockReset().mockResolvedValue({ data: [] });
    quotesRef.current = new Map();
  });

  it('把持仓、行情与阈值规则 join 成统一视图（含代码归一化与阈值状态）', async () => {
    listPositions.mockResolvedValue([
      position({
        symbol: '600519',
        avgCost: 10,
        pnlPct: 12.5,
        lastPrice: 11.2,
      }),
      position({
        id: 2,
        symbol: '00700.HK',
        name: '腾讯控股',
        quantity: 100,
        availableQuantity: 100,
        avgCost: 300,
        lastPrice: 290,
        marketValue: 29000,
        pnlPct: -3.33,
      }),
    ]);
    listRules.mockResolvedValue({
      items: [
        {
          id: 11,
          name: '持仓止损-600519',
          targetScope: 'single_symbol',
          target: '600519',
          alertType: 'price_cross',
          parameters: { direction: 'below', price: 10.9 },
          severity: 'critical',
          enabled: true,
          source: 'api',
        },
        {
          id: 12,
          name: '持仓止盈-600519',
          targetScope: 'single_symbol',
          target: '600519',
          alertType: 'price_cross',
          parameters: { direction: 'above', price: 13 },
          severity: 'critical',
          enabled: false,
          source: 'api',
        },
      ],
      total: 2,
      page: 1,
      pageSize: 100,
    });
    quotesRef.current = new Map([
      ['600519', { stockCode: '600519', price: 11.2, prevClose: 11, changePct: 1.82, isTrading: true, updatedAt: '' }],
      ['00700', { stockCode: '00700', price: 290, prevClose: 300, changePct: -3.33, isTrading: true, updatedAt: '' }],
    ]);

    const { result } = renderHook(() => useHoldingsOverview(7), { wrapper });

    await waitFor(() => expect(result.current.holdings).toHaveLength(2));

    const maotai = result.current.byCode.get('600519');
    expect(maotai).toMatchObject({
      name: '贵州茅台',
      price: 11.2,
      dayChangePct: 1.82,
      pnlPct: 12.5,
      stopLoss: 10.9,
      stopRuleId: 11,
      // 止盈规则已停用：不下发阈值，但保留 id 以便重新启用
      takeProfit: null,
      takeRuleId: 12,
      stopState: 'near',
      alertState: 'near',
    });

    const tencent = result.current.byCode.get('00700');
    expect(tencent).toMatchObject({ price: 290, dayChangePct: -3.33, pnlPct: -3.33 });

    expect(result.current.summary.count).toBe(2);
    expect(result.current.summary.alertCount).toBe(1);
    expect(result.current.accountId).toBe(7);
  });

  it('行情缺失时回落到持仓表 lastPrice，且不伪造涨跌', async () => {
    listPositions.mockResolvedValue([position({ lastPrice: 10.4, pnlPct: 4 })]);
    const { result } = renderHook(() => useHoldingsOverview(7), { wrapper });
    await waitFor(() => expect(result.current.holdings).toHaveLength(1));
    expect(result.current.holdings[0].price).toBe(10.4);
    expect(result.current.holdings[0].dayChangePct).toBeNull();
  });

  it('多个面板同时挂载时命中同一份缓存，持仓/规则只请求一次', async () => {
    listPositions.mockResolvedValue([position({ lastPrice: 10.4, pnlPct: 4 })]);
    const { result } = renderHook(
      () => ({ a: useHoldingsOverview(7), b: useHoldingsOverview() }),
      { wrapper },
    );

    await waitFor(() => expect(result.current.a.holdings).toHaveLength(1));
    await waitFor(() => expect(result.current.b.holdings).toHaveLength(1));

    // 同一 SWR key 并发请求自动合并：两个面板不会各自再拉一份持仓
    expect(listPositions).toHaveBeenCalledTimes(1);
    expect(result.current.b.holdings[0]).toEqual(result.current.a.holdings[0]);
    expect(result.current.b.byCode.get('600519')?.pnlPct).toBe(4);
  });

  it('只统计持仓规则的新触发，并支持标记已读', async () => {
    listPositions.mockResolvedValue([position({})]);
    listRules.mockResolvedValue({
      items: [
        {
          id: 11,
          name: '持仓止损-600519',
          targetScope: 'single_symbol',
          target: '600519',
          alertType: 'price_cross',
          parameters: { direction: 'below', price: 9.5 },
          severity: 'critical',
          enabled: true,
          source: 'api',
        },
      ],
      total: 1,
      page: 1,
      pageSize: 100,
    });
    listTriggers.mockResolvedValue({
      items: [
        { id: 101, ruleId: 11, target: '600519', message: '跌破止损 9.5', triggeredAt: '2025-01-02T00:00:00Z', status: 'triggered' },
        { id: 102, ruleId: 99, target: '000001', message: '无关规则', triggeredAt: '2025-01-02T00:00:00Z', status: 'triggered' },
      ],
      total: 2,
      page: 1,
      pageSize: 50,
    });
    // 上次查看时间早于触发时间，才能把这两条算作未读
    window.localStorage.setItem('dsa:holding-alerts-last-seen:7', String(new Date('2025-01-01T00:00:00Z').getTime()));

    const { result } = renderHook(() => useHoldingsOverview(7), { wrapper });
    await waitFor(() => expect(result.current.unreadAlertCount).toBe(1));
    expect(result.current.triggers.map((item) => item.id)).toEqual([101]);

    act(() => result.current.markAlertsRead());
    await waitFor(() => expect(result.current.unreadAlertCount).toBe(0));
  });

  it('把持仓盯盘（真实买入）拆成独立一组，不与模拟仓位混算', async () => {
    listPositions.mockResolvedValue([
      position({ symbol: '600519', avgCost: 10, lastPrice: 11, pnlPct: 10, marketValue: 2200 }),
    ]);
    getLockedStocks.mockResolvedValue({
      data: [
        {
          id: 31,
          code: '300750',
          name: '宁德时代',
          lock_price: 180,
          buy_price: 200,
          volume: 100,
          stop_loss_price: 190,
          target_price: 240,
          status: 'active',
        },
      ],
    });
    quotesRef.current = new Map([
      ['600519', { stockCode: '600519', price: 11, prevClose: 10.8, changePct: 1.85, isTrading: true, updatedAt: '' }],
      ['300750', { stockCode: '300750', price: 190, prevClose: 200, changePct: -5, isTrading: true, updatedAt: '' }],
    ]);

    const { result } = renderHook(() => useHoldingsOverview(7), { wrapper });
    await waitFor(() => expect(result.current.realHoldings).toHaveLength(1));

    // 两组各自汇总：真实持仓不进入模拟持仓的只数与市值
    expect(result.current.holdings).toHaveLength(1);
    expect(result.current.summary.count).toBe(1);
    expect(result.current.summary.marketValue).toBe(2200);
    expect(result.current.realSummary.count).toBe(1);
    expect(result.current.realSummary.marketValue).toBe(19000);

    expect(result.current.realHoldings[0]).toMatchObject({
      source: 'real',
      lockedStockId: 31,
      code: '300750',
      quantity: 100,
      avgCost: 200,
      price: 190,
      pnlPct: -5,
      stopLoss: 190,
      takeProfit: 240,
      stopState: 'breach',
    });
    expect(result.current.byCode.get('300750')?.source).toBe('real');
    expect(result.current.byCode.get('600519')?.source).toBe('sim');
  });
});
