import { describe, expect, it } from 'vitest';
import {
  MONITOR_CALIBER_TIP,
  lowToClosePct,
  lowToHighPct,
  touchGapPct,
} from '../monitorCaliber';
import { evaluateOhlcTouch } from '../ohlcTouch';

describe('monitorCaliber 口径对齐', () => {
  it('LC 低→收与 predictionOhlc 同源，参数顺序是 (low, close)', () => {
    expect(lowToClosePct(10, 11)).toBeCloseTo(10, 6);
    // 反参必须被现有权威实现的 close < low 校验挡住，而不是静默算出 -9.09%
    expect(lowToClosePct(11, 10)).toBeNull();
  });

  it('LC 低→高复用同一算法', () => {
    expect(lowToHighPct(10, 12)).toBeCloseTo(20, 6);
    expect(lowToHighPct(12, 10)).toBeNull();
  });

  it('触价 gap 与 ohlcTouch 判定同源', () => {
    expect(touchGapPct(99, 100, 'high')).toBeCloseTo(1, 6);
    expect(touchGapPct(101, 100, 'low')).toBeCloseTo(1, 6);
    const touch = evaluateOhlcTouch(99, 100, 90, 0.3, '2026-12-13', '2026-12-13');
    expect(touch.gapToHighPct).toBeCloseTo(1, 6);
    expect(touch.level).toBeNull(); // 1% > 0.3% 容差，不应闪烁
  });

  it('非法输入静默降级，文案齐全', () => {
    expect(touchGapPct(Number.NaN, 100, 'high')).toBeNull();
    expect(touchGapPct(10, 0, 'low')).toBeNull();
    expect(MONITOR_CALIBER_TIP.lc).toContain('最低');
    expect(MONITOR_CALIBER_TIP.touch).toContain('不同指标');
  });
});
