import { describe, expect, it } from 'vitest';
import {
  evaluateOhlcTouch,
  normalizeTradeDate,
  ohlcTouchClass,
  OHLC_TOUCH_TOLERANCE_PCT,
} from '../ohlcTouch';

/** 多数用例只聚焦价格判定，统一传「预测日==行情日」的对齐日期，避免被日期门禁挡掉 */
const DAY = '2026-10-19';
const touch = (price: number | null, high: number | null, low: number | null, tol?: number) =>
  evaluateOhlcTouch(price, high, low, tol ?? OHLC_TOUCH_TOLERANCE_PCT, DAY, DAY);

describe('evaluateOhlcTouch 触价判定（日期已对齐）', () => {
  const HIGH = 10;
  const LOW = 9;

  it('现价精确等于预测高点 → 触高（红闪），距高 0', () => {
    const r = touch(HIGH, HIGH, LOW);
    expect(r.level).toBe('high');
    expect(r.dateAligned).toBe(true);
    expect(r.gapToHighPct).toBe(0);
    expect(ohlcTouchClass(r.level)).toBe('ohlc-touch-high');
  });

  it('现价精确等于预测低点 → 触低（绿闪），距低 0', () => {
    const r = touch(LOW, HIGH, LOW);
    expect(r.level).toBe('low');
    expect(r.gapToLowPct).toBe(0);
    expect(ohlcTouchClass(r.level)).toBe('ohlc-touch-low');
  });

  it('现价在预测高低之间、远离两端 → 不触及', () => {
    const r = touch(9.5, HIGH, LOW);
    expect(r.level).toBeNull();
    expect(ohlcTouchClass(r.level)).toBe('');
    // 距高 +5%、距低 +5.6%（现价高于低点），均为正
    expect(r.gapToHighPct).toBeGreaterThan(0);
    expect(r.gapToLowPct).toBeGreaterThan(0);
  });

  it('容差带内（距高 ≤ 0.3%）即视为触高，无需精确相等', () => {
    // 距高 0.2%（10 - 9.98）/10，落在 0.3% 容差内
    expect(touch(9.98, HIGH, LOW).level).toBe('high');
    // 距高 0.5%，超出容差
    expect(touch(9.95, HIGH, LOW).level).toBeNull();
  });

  it('突破预测高点（现价 > H，距高为负）仍触高', () => {
    const r = touch(10.3, HIGH, LOW);
    expect(r.level).toBe('high');
    expect(r.gapToHighPct).toBeLessThan(0);
  });

  it('跌破预测低点（现价 < L，距低为负）仍触低', () => {
    const r = touch(8.8, HIGH, LOW);
    expect(r.level).toBe('low');
    expect(r.gapToLowPct).toBeLessThan(0);
  });

  it('窄幅票 H≈L 同时落在两条带内 → 取更近的一侧，不两边都闪', () => {
    // H=10, L=9.99，现价 9.995：距高 0.05%、距低 0.05%，取更近的高（相等时取 high）
    const r = touch(9.995, 10, 9.99);
    expect(r.level).toBe('high');
    expect(ohlcTouchClass(r.level)).not.toContain('ohlc-touch-low');
  });

  it('无实时价 / 无预测 H/L / 非法数字 → 静默不触及', () => {
    expect(touch(null, HIGH, LOW).level).toBeNull();
    expect(touch(9.5, null, LOW).level).toBeNull();
    expect(touch(9.5, HIGH, null).level).toBeNull();
    expect(touch(Number.NaN, HIGH, LOW).level).toBeNull();
    expect(touch(0, HIGH, LOW).level).toBeNull();
  });

  it('gap 为 null 时距离字段也为 null；容差字段恒为有效值', () => {
    const r = touch(null, null, null);
    expect(r.gapToHighPct).toBeNull();
    expect(r.gapToLowPct).toBeNull();
    expect(r.tolerancePct).toBe(OHLC_TOUCH_TOLERANCE_PCT);
  });

  it('自定义容差生效', () => {
    expect(touch(9.9, HIGH, LOW, 1).level).toBe('high'); // 距高 1%，容差 1%
    expect(touch(9.9, HIGH, LOW, 0.5).level).toBeNull(); // 容差收紧到 0.5%
  });
});

describe('evaluateOhlcTouch 日期对齐门禁（跨日绝不提醒）', () => {
  const HIGH = 10;
  const LOW = 9;
  const F = '2026-12-15'; // 预测目标日（下一交易日）

  it('预测日 == 行情日 → 正常判定触价', () => {
    const r = evaluateOhlcTouch(10, HIGH, LOW, undefined, F, '2026-12-15');
    expect(r.dateAligned).toBe(true);
    expect(r.level).toBe('high');
  });

  it('上一交易日实时价 vs 下一交易日预测 → 不闪（核心 BUG）', () => {
    // 周五收盘价 10 恰好触及下周一预测的高点，但日期不同，绝不能提醒
    const r = evaluateOhlcTouch(10, HIGH, LOW, undefined, F, '2026-12-12');
    expect(r.dateAligned).toBe(false);
    expect(r.level).toBeNull();
    expect(ohlcTouchClass(r.level)).toBe('');
  });

  it('行情日缺失 / 预测日缺失 / 两者都缺 → 无法确认对齐，一律不闪', () => {
    expect(evaluateOhlcTouch(10, HIGH, LOW, undefined, F, null).level).toBeNull();
    expect(evaluateOhlcTouch(10, HIGH, LOW, undefined, null, F).level).toBeNull();
    const both = evaluateOhlcTouch(10, HIGH, LOW, undefined, null, null);
    expect(both.dateAligned).toBe(false);
    expect(both.level).toBeNull();
  });

  it('ISO 时间戳按日期部分对齐；非法日期视为缺失', () => {
    const r = evaluateOhlcTouch(10, HIGH, LOW, undefined, F, '2026-12-15T09:30:00+08:00');
    expect(r.quoteDate).toBe(F);
    expect(r.dateAligned).toBe(true);
    expect(r.level).toBe('high');
    const bad = evaluateOhlcTouch(10, HIGH, LOW, undefined, F, '2026-13-40');
    expect(bad.quoteDate).toBeNull();
    expect(bad.level).toBeNull();
  });

  it('跨日时保留预测/行情日与距离供说明，但不产生任何 level', () => {
    const r = evaluateOhlcTouch(10, HIGH, LOW, undefined, F, '2026-12-12');
    expect(r.forecastDate).toBe(F);
    expect(r.quoteDate).toBe('2026-12-12');
    // 距离仍算出来供 tooltip 解释，但绝不触发闪烁
    expect(r.gapToHighPct).toBe(0);
    expect(r.level).toBeNull();
  });

  it('normalizeTradeDate 边界', () => {
    expect(normalizeTradeDate('2026-12-15')).toBe('2026-12-15');
    expect(normalizeTradeDate(' 2026-12-15T09:30:00Z ')).toBe('2026-12-15');
    expect(normalizeTradeDate('20261215')).toBeNull();
    expect(normalizeTradeDate('')).toBeNull();
    expect(normalizeTradeDate(null)).toBeNull();
  });
});
