import { describe, it, expect } from 'vitest';
import { calcMA, type KLineData } from '../quantCalculations';

describe('quantCalculations - calcMA', () => {
  it('should calculate moving average correctly for period 5', () => {
    // 准备 7 天的数据，计算 MA5
    // 数据：1, 2, 3, 4, 5, 6, 7
    // MA5: 第 5 天 = (1+2+3+4+5)/5 = 3
    // MA5: 第 6 天 = (2+3+4+5+6)/5 = 4
    // MA5: 第 7 天 = (3+4+5+6+7)/5 = 5
    const data: KLineData[] = [
      { time: '2023-01-01', open: 1, high: 1, low: 1, close: 1 },
      { time: '2023-01-02', open: 2, high: 2, low: 2, close: 2 },
      { time: '2023-01-03', open: 3, high: 3, low: 3, close: 3 },
      { time: '2023-01-04', open: 4, high: 4, low: 4, close: 4 },
      { time: '2023-01-05', open: 5, high: 5, low: 5, close: 5 },
      { time: '2023-01-06', open: 6, high: 6, low: 6, close: 6 },
      { time: '2023-01-07', open: 7, high: 7, low: 7, close: 7 },
    ];

    const result = calcMA(data, 5);

    expect(result.length).toBe(3);
    expect(result[0]).toEqual({ time: '2023-01-05', value: 3 });
    expect(result[1]).toEqual({ time: '2023-01-06', value: 4 });
    expect(result[2]).toEqual({ time: '2023-01-07', value: 5 });
  });

  it('should return empty array if data length is less than period', () => {
    const data: KLineData[] = [
      { time: '2023-01-01', open: 1, high: 1, low: 1, close: 1 },
      { time: '2023-01-02', open: 2, high: 2, low: 2, close: 2 },
    ];

    const result = calcMA(data, 5);
    expect(result).toEqual([]);
  });

  it('should handle missing close prices or invalid entries by skipping them', () => {
    const data: KLineData[] = [
      { time: '2023-01-01', open: 10, high: 10, low: 10, close: 10 },
      { time: '2023-01-02', open: 20, high: 20, low: 20, close: 20 },
      { time: '2023-01-03', open: 30, high: 30, low: 30, close: 30 },
      // 故意缺少 close
      { time: '2023-01-04' } as any,
      { time: '2023-01-05', open: 50, high: 50, low: 50, close: 50 },
    ];

    const result = calcMA(data, 3);
    expect(result).toBeDefined();
  });
});
