/**
 * 临时持仓卡片「到达预测低点 L」买入信号判定单测
 *
 * 口径与 MultiStockMonitorPanel 的 H/L 监控同源：
 *   实时价 ≤ L            → hit（触及，快闪 0.9s）
 *   L < 实时价 ≤ L×1.003   → near（接近，慢闪 1.8s）
 *   其余 / 无效输入        → null（不闪）
 */
import { describe, expect, it } from 'vitest';
import { evaluateLowEntrySignal } from '../TempHoldingsPanel';
import { MONITOR_HL_NEAR_PCT } from '../../../utils/multiStockMonitorAlerts';

describe('evaluateLowEntrySignal', () => {
  const low = 55.63;

  it('实时价低于 L 时判定为触及', () => {
    expect(evaluateLowEntrySignal(55.6, low)).toEqual({ hit: true, target: low });
  });

  it('实时价等于 L 时判定为触及', () => {
    expect(evaluateLowEntrySignal(low, low)).toEqual({ hit: true, target: low });
  });

  it('实时价落在 L 与 L×(1+0.3%) 之间时判定为接近', () => {
    const nearPrice = low * (1 + MONITOR_HL_NEAR_PCT / 2);
    expect(evaluateLowEntrySignal(nearPrice, low)).toEqual({ hit: false, target: low });
  });

  it('实时价恰好等于接近阈值上沿时判定为接近', () => {
    expect(evaluateLowEntrySignal(low * (1 + MONITOR_HL_NEAR_PCT), low)).toEqual({ hit: false, target: low });
  });

  it('实时价高于接近阈值时不触发', () => {
    expect(evaluateLowEntrySignal(low * (1 + MONITOR_HL_NEAR_PCT) + 0.01, low)).toBeNull();
  });

  it('实时价或预测低点缺失/非有限数时不触发', () => {
    expect(evaluateLowEntrySignal(null, low)).toBeNull();
    expect(evaluateLowEntrySignal(undefined, low)).toBeNull();
    expect(evaluateLowEntrySignal(Number.NaN, low)).toBeNull();
    expect(evaluateLowEntrySignal(55.6, null)).toBeNull();
    expect(evaluateLowEntrySignal(55.6, undefined)).toBeNull();
  });

  it('非正价格/非正预测低点不触发', () => {
    expect(evaluateLowEntrySignal(0, low)).toBeNull();
    expect(evaluateLowEntrySignal(-1, low)).toBeNull();
    expect(evaluateLowEntrySignal(3.3, 0)).toBeNull();
    expect(evaluateLowEntrySignal(3.3, -1)).toBeNull();
  });

  it('低价股按同一相对容差判定', () => {
    const cheapLow = 3.33;
    expect(evaluateLowEntrySignal(3.32, cheapLow)).toEqual({ hit: true, target: cheapLow });
    expect(evaluateLowEntrySignal(3.339, cheapLow)).toEqual({ hit: false, target: cheapLow });
    expect(evaluateLowEntrySignal(3.5, cheapLow)).toBeNull();
  });
});
