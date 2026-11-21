import { describe, expect, it } from 'vitest';
import type { SimEquityPoint } from '../../../types/sim';
import { buildSimDailyPnl, buildSimTrendSeries } from '../SimPerformancePanel';

const point = (
  capturedAt: string,
  equity: number,
  initialCapital = 100000,
): SimEquityPoint => ({
  capturedAt,
  cash: equity,
  marketValue: 0,
  equity,
  realizedPnl: equity - initialCapital,
  unrealizedPnl: 0,
  initialCapital,
});

describe('SimPerformancePanel chart data', () => {
  it('builds trend moving averages and volatility bands from equity points', () => {
    const items = Array.from({ length: 21 }, (_, index) =>
      point(`2026-09-${String(index + 1).padStart(2, '0')}T07:00:00Z`, 100000 + index * 100),
    );

    const series = buildSimTrendSeries(items);
    const latest = series[series.length - 1];

    expect(series).toHaveLength(21);
    expect(latest.ma5).toBeGreaterThan(latest.ma20 ?? 0);
    expect(latest.upper).toBeGreaterThan(latest.ma20 ?? 0);
    expect(latest.lower).toBeLessThan(latest.ma20 ?? 0);
  });

  it('uses each day last equity to calculate daily profit and loss', () => {
    const items = [
      point('2026-09-25T07:00:00Z', 100500),
      point('2026-09-25T08:00:00Z', 101000),
      point('2026-09-26T07:00:00Z', 102500),
    ];

    const daily = buildSimDailyPnl(items);

    expect(daily).toHaveLength(2);
    expect(daily[0].pnl).toBe(1000);
    expect(daily[1].pnl).toBe(1500);
    expect(daily[1].pnlPct).toBeCloseTo(1.4851, 3);
  });
});
