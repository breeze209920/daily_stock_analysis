/**
 * useLowEntrySignal 状态机单测：去重 / 首次触发时间 / 停闪 / 离开重置。
 */
import { describe, expect, it, beforeEach, afterEach, vi } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useLowEntrySignal, formatHitTime } from '../useLowEntrySignal';

function makeParams(price: number | null) {
  return { code: '300820', tradeDate: '2026-12-16', price, predLow: 55.63 };
}

describe('useLowEntrySignal', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('idle 时不闪、无信号', () => {
    const { result } = renderHook(() => useLowEntrySignal(makeParams(60)));
    expect(result.current.signal).toBeNull();
    expect(result.current.flashing).toBe(false);
  });

  it('首次触及触发闪烁并记录触发时间（按交易日隔离）', () => {
    const { result } = renderHook(() => useLowEntrySignal(makeParams(55.5)));
    expect(result.current.signal?.hit).toBe(true);
    expect(result.current.flashing).toBe(true);
    expect(result.current.firstHitAt).not.toBeNull();
    const stored = localStorage.getItem('dsa:low-entry:2026-12-16:300820');
    expect(stored).toContain('firstHitAt');
  });

  it('知道了 → 停止闪烁，同波触及不再触发', () => {
    const { result, rerender } = renderHook(({ price }) => useLowEntrySignal(makeParams(price)), {
      initialProps: { price: 55.5 },
    });
    expect(result.current.flashing).toBe(true);
    act(() => result.current.acknowledge());
    expect(result.current.flashing).toBe(false);
    rerender({ price: 55.55 });
    expect(result.current.flashing).toBe(false);
    expect(result.current.signal?.hit).toBe(true);
  });

  it('离开 L 区间后重置，再次进入重新闪烁', () => {
    const { result, rerender } = renderHook(({ price }) => useLowEntrySignal(makeParams(price)), {
      initialProps: { price: 55.5 },
    });
    act(() => result.current.acknowledge());
    expect(result.current.flashing).toBe(false);
    rerender({ price: 60 });
    expect(result.current.signal).toBeNull();
    rerender({ price: 55.5 });
    expect(result.current.flashing).toBe(true);
  });

  it('接近 L（未触及）同样触发慢闪', () => {
    const { result } = renderHook(() => useLowEntrySignal(makeParams(55.79)));
    expect(result.current.signal?.hit).toBe(false);
    expect(result.current.flashing).toBe(true);
  });

  it('跨股票/交易日各 key 独立记录首次时间', () => {
    // 用递增假时钟：真实时钟下两次渲染可能落在同一毫秒，导致 firstHitAt 相等而误判失败。
    // 存储本身按 code+tradeDate 隔离，这里只需保证两次「首次时间」可区分。
    let now = 1_797_591_600_000;
    vi.spyOn(Date, 'now').mockImplementation(() => (now += 1000));

    const { result, rerender } = renderHook(({ code, tradeDate }) =>
      useLowEntrySignal({ code, tradeDate, price: 55.5, predLow: 55.63 }), {
      initialProps: { code: '300820', tradeDate: '2026-12-16' },
    });
    const firstAtA = result.current.firstHitAt;
    expect(firstAtA).not.toBeNull();
    expect(JSON.parse(localStorage.getItem('dsa:low-entry:2026-12-16:300820')!).firstHitAt).toBe(firstAtA);

    rerender({ code: '600673', tradeDate: '2026-12-16' });
    // 新代码触及 L 会产生自己的首次时间，且不能覆盖旧代码的记录
    expect(result.current.firstHitAt).not.toBeNull();
    expect(result.current.firstHitAt).not.toBe(firstAtA);
    expect(JSON.parse(localStorage.getItem('dsa:low-entry:2026-12-16:300820')!).firstHitAt).toBe(firstAtA);

    // 新交易日从零开始
    rerender({ code: '600673', tradeDate: '2026-12-17' });
    expect(localStorage.getItem('dsa:low-entry:2026-12-17:600673')).not.toBeNull();
    expect(JSON.parse(localStorage.getItem('dsa:low-entry:2026-12-16:600673')!).firstHitAt).toBeTypeOf('number');
  });
});

describe('formatHitTime', () => {
  it('格式化为 HH:mm，空值返回空串', () => {
    expect(formatHitTime(null)).toBe('');
    const d = new Date(2026, 11, 16, 14, 32);
    expect(formatHitTime(d.getTime())).toBe('14:32');
  });
});
