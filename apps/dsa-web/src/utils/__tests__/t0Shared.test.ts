import { describe, expect, it } from 'vitest';
import {
  T0_GRID_FRACTION,
  T0_GRID_PCT,
  isLateSession,
  isLateSessionTime,
  isSettlementPhaseNow,
} from '../t0Shared';

describe('t0 统一口径（单一事实源）', () => {
  it('格子定义一致：0.5% = 0.005', () => {
    expect(T0_GRID_PCT).toBe(0.5);
    expect(T0_GRID_FRACTION).toBe(0.005);
    expect(T0_GRID_FRACTION).toBe(T0_GRID_PCT / 100);
  });

  it('尾盘纪律：14:40 起禁止新开T仓', () => {
    expect(isLateSession(14, 39)).toBe(false);
    expect(isLateSession(14, 40)).toBe(true);
    expect(isLateSession(14, 59)).toBe(true);
    expect(isLateSession(15, 0)).toBe(true);
    expect(isLateSession(9, 30)).toBe(false);
  });

  it('K线时间串判定与盯盘快照判定共用同一纪律', () => {
    expect(isLateSessionTime('2026-08-04 14:39')).toBe(false);
    expect(isLateSessionTime('2026-08-04 14:40')).toBe(true);
    expect(isLateSessionTime('2026-08-04 15:00')).toBe(true);
    expect(isLateSessionTime('')).toBe(false);
    expect(typeof isSettlementPhaseNow()).toBe('boolean');
  });
});
