import { describe, expect, it } from 'vitest';

import { buildFunnelData } from '../multiPeriodKLineChartModel';

describe('buildFunnelData', () => {
  it('兼容 lower95Bound / upper95Bound 历史字段别名', () => {
    const result = buildFunnelData([
      {
        time: '2026-12-18',
        open: 10, high: 10.5, low: 9.8, close: 10.2,
        upperBound: 10.6, lowerBound: 9.6,
        upper95Bound: 11, lower95Bound: 9.2,
      } as any,
    ]);

    expect(result.upper95).toEqual([{ time: '2026-12-18', value: 11 }]);
    expect(result.lower95).toEqual([{ time: '2026-12-18', value: 9.2 }]);
  });

  it('把错位边界钳制成有序漏斗，避免线条交叉', () => {
    const result = buildFunnelData([
      {
        time: '2026-12-18',
        open: 10, high: 12, low: 9, close: 11,
        upperBound: 8, lowerBound: 20,
        upperBound95: 7, lowerBound95: 9,
      } as any,
    ]);

    const value = (series: Array<{ value: number }>) => series[0].value;
    expect(value(result.lower95)).toBeLessThanOrEqual(value(result.lower));
    expect(value(result.lower)).toBeLessThanOrEqual(9);
    expect(12).toBeLessThanOrEqual(value(result.upper));
    expect(value(result.upper)).toBeLessThanOrEqual(value(result.upper95));
  });

  it('保留 reliableHorizon 的可信 Horizon 截断语义', () => {
    const bars = [0, 1, 2].map((index) => ({
      time: `2026-12-1${index}`,
      open: 10, high: 11, low: 9, close: 10.5,
      upperBound: 11, lowerBound: 9,
      reliableHorizon: index < 2,
    }));
    expect(buildFunnelData(bars as any).reliableCount).toBe(2);
  });
});
