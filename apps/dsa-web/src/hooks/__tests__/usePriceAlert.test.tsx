import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  addPriceAlert,
  getStockPriceAlerts,
  loadPriceAlerts,
  removePriceAlert,
  savePriceAlerts,
  usePriceAlert,
} from '../usePriceAlert';

const seedAlert = (over: Partial<Parameters<typeof addPriceAlert>[0]> & { id?: string } = {}) => ({
  id: over.id ?? 'a1',
  stockCode: '600519',
  stockName: '贵州茅台',
  targetPrice: 1800,
  direction: 'above' as const,
  createdAt: Date.now(),
  ...over,
});

describe('price alert persistence helpers', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('returns empty list for missing or invalid storage', () => {
    expect(loadPriceAlerts()).toEqual([]);
    localStorage.setItem('dsa_price_alerts', '{broken');
    expect(loadPriceAlerts()).toEqual([]);
  });

  it('roundtrips saved alerts', () => {
    savePriceAlerts([seedAlert()]);
    expect(loadPriceAlerts()).toHaveLength(1);
  });

  it('adds an alert with generated id and persists', () => {
    const added = addPriceAlert({ stockCode: '000001', stockName: '平安银行', targetPrice: 10, direction: 'below' });
    expect(added.id).toMatch(/^\d+_/);
    expect(loadPriceAlerts()).toHaveLength(1);
    expect(getStockPriceAlerts('000001')).toHaveLength(1);
  });

  it('removes an alert by id', () => {
    savePriceAlerts([seedAlert(), seedAlert({ id: 'a2', stockCode: '000001' })]);
    removePriceAlert('a1');
    expect(loadPriceAlerts().map((a) => a.id)).toEqual(['a2']);
  });

  it('filters alerts by stock code', () => {
    savePriceAlerts([seedAlert(), seedAlert({ id: 'a2', stockCode: '000001' })]);
    expect(getStockPriceAlerts('600519')).toHaveLength(1);
    expect(getStockPriceAlerts('none')).toHaveLength(0);
  });

  it('matches alerts across equivalent code spellings', () => {
    savePriceAlerts([
      seedAlert({ stockCode: '00700.HK' }),
      seedAlert({ id: 'a2', stockCode: 'SH600519' }),
    ]);
    expect(getStockPriceAlerts('HK00700')).toHaveLength(1);
    expect(getStockPriceAlerts('600519')).toHaveLength(1);
    expect(getStockPriceAlerts('HK01810')).toHaveLength(0);
  });
});

describe('usePriceAlert hook', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.useFakeTimers();
    (globalThis as any).Notification = class {
      static permission = 'granted';
      constructor() {}
      close() {}
    };
  });

  afterEach(() => {
    vi.useRealTimers();
    delete (globalThis as any).Notification;
  });

  it('loads alerts on mount and filters by stock', () => {
    savePriceAlerts([seedAlert(), seedAlert({ id: 'a2', stockCode: '000001' })]);
    const { result } = renderHook(() => usePriceAlert('600519', 1790));

    expect(result.current.alerts).toHaveLength(1);
    expect(result.current.allAlerts).toHaveLength(2);
  });

  it('does not trigger on the first price observation', () => {
    savePriceAlerts([seedAlert()]);
    const { result } = renderHook(() => usePriceAlert('600519', 1810));

    expect(result.current.triggered).toEqual([]);
    expect(result.current.alerts).toHaveLength(1);
  });

  it('triggers above-cross, records price and removes the alert', () => {
    savePriceAlerts([seedAlert({ targetPrice: 1800, direction: 'above' })]);
    const { result, rerender } = renderHook((p: { code: string; price: number }) => usePriceAlert(p.code, p.price), {
      initialProps: { code: '600519', price: 1790 },
    });

    act(() => {
      rerender({ code: '600519', price: 1810 });
    });
    act(() => {
      vi.advanceTimersByTime(0);
    });

    expect(result.current.triggered).toHaveLength(1);
    expect(result.current.triggered[0].triggeredPrice).toBe(1810);
    expect(result.current.alerts).toHaveLength(0);
    expect(loadPriceAlerts()).toHaveLength(0);
  });

  it('triggers below-cross alerts', () => {
    savePriceAlerts([seedAlert({ id: 'a3', targetPrice: 12, direction: 'below' })]);
    const { result, rerender } = renderHook((p: { code: string; price: number }) => usePriceAlert(p.code, p.price), {
      initialProps: { code: '600519', price: 13 },
    });

    act(() => {
      rerender({ code: '600519', price: 11 });
    });
    act(() => {
      vi.advanceTimersByTime(0);
    });

    expect(result.current.triggered[0].triggeredPrice).toBe(11);
  });

  it('does not re-trigger the same alert after crossing once', () => {
    savePriceAlerts([seedAlert({ id: 'a4' })]);
    const { result, rerender } = renderHook((p: { code: string; price: number }) => usePriceAlert(p.code, p.price), {
      initialProps: { code: '600519', price: 1790 },
    });

    act(() => {
      rerender({ code: '600519', price: 1795 });
    });
    act(() => {
      vi.advanceTimersByTime(0);
    });

    expect(result.current.triggered).toEqual([]);
  });

  it('adds, removes and clears alerts through the hook', () => {
    const { result } = renderHook(() => usePriceAlert('600519', 1790));

    let newId = '';
    act(() => {
      newId = result.current.addAlert({ stockCode: '600519', stockName: '贵州茅台', targetPrice: 2000, direction: 'above' });
    });
    expect(result.current.alerts).toHaveLength(1);
    expect(loadPriceAlerts()).toHaveLength(1);

    act(() => {
      result.current.removeAlert(newId);
    });
    expect(result.current.alerts).toHaveLength(0);
    expect(loadPriceAlerts()).toHaveLength(0);

    act(() => {
      result.current.addAlert({ stockCode: '600519', stockName: '贵州茅台', targetPrice: 2000, direction: 'above' });
      result.current.clearTriggered();
    });
    expect(result.current.triggered).toEqual([]);
  });
});
