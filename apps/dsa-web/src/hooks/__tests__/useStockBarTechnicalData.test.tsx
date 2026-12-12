import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  __resetStockBarTechnicalCache,
  useStockBarTechnicalData,
} from '../useStockBarTechnicalData';

const { getMultiPeriodKLineMock } = vi.hoisted(() => ({
  getMultiPeriodKLineMock: vi.fn(),
}));

vi.mock('../../api/kline', () => ({
  klineApi: { getMultiPeriodKLine: getMultiPeriodKLineMock },
}));

const makeRes = () => ({
  periods: [
    {
      period: 'day',
      bars: Array.from({ length: 8 }, (_, i) => ({
        date: `2026-10-${String(i + 1).padStart(2, '0')}`,
        open: 10,
        high: 11,
        low: 9,
        close: 10.5,
        volume: 1000 + i,
        macd: 0.1,
        macdSignal: 0.05,
        macdHist: 0.05,
        rsi: 55,
        kdjK: 60,
        kdjD: 58,
        kdjJ: 64,
      })),
    },
  ],
  chip: { price: 10.2, chip: 0.55 },
});

describe('个股栏技术数据：按只缓存', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    __resetStockBarTechnicalCache();
    getMultiPeriodKLineMock.mockResolvedValue(makeRes());
  });

  it('首次按代码逐只拉取，并回填技术指标', async () => {
    const { result } = renderHook(() =>
      useStockBarTechnicalData(['600519', '000001']),
    );

    await waitFor(() => expect(getMultiPeriodKLineMock).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.strategyByCode.size).toBe(2));
    expect(result.current.chipByCode.get('600519')).toEqual({ price: 10.2, chip: 0.55 });
  });

  it('新增一只只补一只，不把整栏日线重拉一遍', async () => {
    const { rerender } = renderHook(
      ({ codes }: { codes: string[] }) => useStockBarTechnicalData(codes),
      { initialProps: { codes: ['600036', '601318', '000858'] } },
    );

    await waitFor(() => expect(getMultiPeriodKLineMock).toHaveBeenCalledTimes(3));

    // 点开一只池个股 → 它被插到个股栏最前，代码集合多了一个
    rerender({ codes: ['301041', '600036', '601318', '000858'] });

    await waitFor(() => expect(getMultiPeriodKLineMock).toHaveBeenCalledTimes(4));
    expect(getMultiPeriodKLineMock).toHaveBeenLastCalledWith(
      '301041',
      expect.objectContaining({ periods: ['day'], fast: true }),
      { priority: 'low' },
    );
  });

  it('只是顺序变了不重拉（点开已有个股会被挪到最前）', async () => {
    const { rerender } = renderHook(
      ({ codes }: { codes: string[] }) => useStockBarTechnicalData(codes),
      { initialProps: { codes: ['600000', '600009', '600010'] } },
    );

    await waitFor(() => expect(getMultiPeriodKLineMock).toHaveBeenCalledTimes(3));

    rerender({ codes: ['600010', '600000', '600009'] });

    // 给 effect / SWR 一点时间，确认没有第 4 次请求
    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(getMultiPeriodKLineMock).toHaveBeenCalledTimes(3);
  });
});
