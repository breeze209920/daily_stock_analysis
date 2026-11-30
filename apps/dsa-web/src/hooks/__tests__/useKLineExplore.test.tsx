import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useKLineExplore } from '../useKLineExplore';

const { getMultiPeriodKLineMock, getLockedStocksMock } = vi.hoisted(() => ({
  getMultiPeriodKLineMock: vi.fn(),
  getLockedStocksMock: vi.fn(),
}));

vi.mock('../../api/kline', () => ({
  klineApi: { getMultiPeriodKLine: getMultiPeriodKLineMock },
}));

vi.mock('../../api/lockedStocks', () => ({
  lockedStocksApi: { getLockedStocks: getLockedStocksMock },
}));

const makeRes = (overrides: Record<string, unknown> = {}) => ({
  periods: [
    { period: '1min', bars: [{ date: '2026-08-10 09:31:00', close: 10, volume: 100 }] },
    { period: 'day', bars: [{ date: '2026-08-10', close: 10.5, volume: 5000 }] },
  ],
  chip: { price: 10.2, chip: 0.55 },
  latestAction: { action: 'buy' },
  stockName: '贵州茅台',
  ...overrides,
});

describe('useKLineExplore（K线数据共享层）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getMultiPeriodKLineMock.mockResolvedValue(makeRes());
    getLockedStocksMock.mockResolvedValue({
      data: [{ code: '600519', buy_price: 9.8 }],
    });
  });

  it('挂载后加载分时+日K，并回填筹码/动作/名称/成本价', async () => {
    const { result } = renderHook(() => useKLineExplore({ stockCode: '600519' }));
    await waitFor(() => expect(result.current.periods.length).toBe(2));
    expect(getMultiPeriodKLineMock).toHaveBeenCalledWith('600519', {
      periods: ['1min', 'day'],
      withAnnotations: false,
      fast: true,
      fullHistory: true,
    });
    expect(getMultiPeriodKLineMock).toHaveBeenCalledWith('600519', {
      periods: ['1min', 'day'],
      withAnnotations: true,
      fast: false,
      fullHistory: true,
    });
    expect(result.current.chip).toEqual({ price: 10.2, chip: 0.55 });
    expect(result.current.latestAction).toEqual({ action: 'buy' });
    expect(result.current.stockName).toBe('贵州茅台');
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBeNull();
    await waitFor(() => expect(result.current.costPrice).toBe(9.8));
  });

  it('loadPeriod 按需补拉周期并追加进 periods', async () => {
    const { result } = renderHook(() => useKLineExplore({ stockCode: '600519' }));
    await waitFor(() => expect(result.current.periods.length).toBe(2));
    getMultiPeriodKLineMock.mockResolvedValueOnce(
      makeRes({
        periods: [
          { period: '1min', bars: [] },
          { period: 'day', bars: [] },
          { period: '5min', bars: [{ date: '2026-08-10 10:00:00', close: 10.3, volume: 300 }] },
        ],
      }),
    );
    act(() => {
      result.current.loadPeriod('5min');
    });
    await waitFor(() => expect(result.current.periods.length).toBe(3));
    expect(getMultiPeriodKLineMock).toHaveBeenLastCalledWith('600519', {
      periods: ['5min'],
      withAnnotations: true,
    });
    expect(result.current.activePeriod).toBe('5min');
  });

  it('enabled=false 不触发加载', () => {
    renderHook(() => useKLineExplore({ stockCode: '600519', enabled: false }));
    expect(getMultiPeriodKLineMock).not.toHaveBeenCalled();
  });

  it('skipMarket 跳过成本价拉取', async () => {
    const { result } = renderHook(() => useKLineExplore({ stockCode: 'MARKET', skipMarket: true }));
    await waitFor(() => expect(result.current.periods.length).toBe(2));
    expect(getLockedStocksMock).not.toHaveBeenCalled();
  });

  it('加载失败写入 error', async () => {
    getMultiPeriodKLineMock.mockRejectedValue(new Error('network down'));
    const { result } = renderHook(() => useKLineExplore({ stockCode: '600519' }));
    await waitFor(() => expect(result.current.error).toBe('network down'));
    expect(result.current.loading).toBe(false);
  });
});
