import { renderHook, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useHoldingsOhlcForecast } from '../useHoldingsOhlcForecast';
import type { OhlcForecast } from '../../api/dashboard';

const { getOhlcForecastMock } = vi.hoisted(() => ({ getOhlcForecastMock: vi.fn() }));
vi.mock('../../api/dashboard', () => ({
  dashboardApi: { getOhlcForecast: getOhlcForecastMock },
}));

const base = (code: string, overrides: Partial<OhlcForecast> = {}): OhlcForecast => ({
  schemaVersion: 1,
  available: true,
  code,
  target: '2026-12-15',
  asOf: '2026-12-12',
  prevClose: 10,
  open: 10.1,
  high: 10.6,
  low: 9.8,
  close: 10.4,
  changePct: 4,
  rangePct: 8,
  limitPct: 10,
  band: { low: 9.5, high: 10.8 },
  confidence: { level: '标准', score: 0.7 },
  method: 'kronos',
  reasoning: { score: 70, action: null, weeklyTrend: 'up', scoreTiltPct: 0, actionTiltPct: 0, weeklyTiltPct: 0, totalTiltPct: 0 },
  inputs: { atrPct: 3, momentumPct: 1, driftPct: 0, gapPct: 0, wickPct: 0 },
  valid: true,
  issues: [],
  ...overrides,
});

const wrapper = ({ children }: { children: ReactNode }) => (
  <SWRConfig value={{ provider: () => new Map(), refreshInterval: 0 }}>{children}</SWRConfig>
);

describe('useHoldingsOhlcForecast：持仓实时四价预测', () => {
  beforeEach(() => {
    getOhlcForecastMock.mockReset();
  });

  it('按代码批量取，去重排序，只收 available 的票', async () => {
    getOhlcForecastMock.mockImplementation((code: string) =>
      Promise.resolve(code === '000001' ? base(code) : base(code, { available: false })),
    );
    const { result } = renderHook(
      () => useHoldingsOhlcForecast(['600000', '000001', '000001']),
      { wrapper },
    );
    await waitFor(() => expect(result.current.hasAny).toBe(true));
    expect(getOhlcForecastMock).toHaveBeenCalledTimes(2); // 去重
    expect(getOhlcForecastMock.mock.calls.map((c) => c[0])).toEqual(['000001', '600000']); // 排序稳定 key
    expect(result.current.byCode.has('000001')).toBe(true);
    expect(result.current.byCode.has('600000')).toBe(false); // available=false 被过滤
  });

  it('单只失败不影响其它票（allSettled 静默降级）', async () => {
    getOhlcForecastMock.mockImplementation((code: string) =>
      code === 'BAD' ? Promise.reject(new Error('端点停用')) : Promise.resolve(base(code)),
    );
    const { result } = renderHook(() => useHoldingsOhlcForecast(['BAD', 'GOOD']), { wrapper });
    await waitFor(() => expect(result.current.byCode.has('GOOD')).toBe(true));
    expect(result.current.byCode.has('BAD')).toBe(false);
  });

  it('空仓零请求', async () => {
    const { result } = renderHook(() => useHoldingsOhlcForecast([]), { wrapper });
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(getOhlcForecastMock).not.toHaveBeenCalled();
    expect(result.current.hasAny).toBe(false);
  });

  it('enabled=false 时不发请求（静态数据模式）', async () => {
    const { result } = renderHook(() => useHoldingsOhlcForecast(['000001'], false), { wrapper });
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(getOhlcForecastMock).not.toHaveBeenCalled();
  });
});
