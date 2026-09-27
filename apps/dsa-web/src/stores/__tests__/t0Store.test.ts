import { beforeEach, describe, expect, it } from 'vitest';
import { useT0Store } from '../t0Store';

describe('t0Store 做T盯盘', () => {
  beforeEach(() => {
    useT0Store.getState().t0Watchlist = [];
    useT0Store.getState().t0Collapsed = null;
    useT0Store.getState().stockExitAlertMap = {};
  });

  it('toggles codes in and out of the watchlist', () => {
    const { toggleT0 } = useT0Store.getState();
    toggleT0('600519');
    expect(useT0Store.getState().isT0('600519')).toBe(true);
    toggleT0('600519');
    expect(useT0Store.getState().isT0('600519')).toBe(false);
  });

  it('ensureT0 is idempotent', () => {
    const { ensureT0 } = useT0Store.getState();
    ensureT0('000001');
    ensureT0('000001');
    expect(useT0Store.getState().t0Watchlist).toEqual(['000001']);
  });

  it('removeT0 removes codes idempotently', () => {
    const { ensureT0, removeT0 } = useT0Store.getState();
    ensureT0('600519');
    ensureT0('000001');
    expect(useT0Store.getState().t0Watchlist).toEqual(['600519', '000001']);
    removeT0('600519');
    expect(useT0Store.getState().t0Watchlist).toEqual(['000001']);
    removeT0('600519');
    expect(useT0Store.getState().t0Watchlist).toEqual(['000001']);
  });

  it('北交所代码统一按裸码归一，可取消且不重复（.BJ / BJ 前缀 / 裸码等价）', () => {
    // 此前只剥 SH/SZ/HK：'920493.BJ' 归一后仍是 '920493.BJ'，与裸码 '920493' 互不相等，
    // 导致同一只北交所标的能重复加入、按裸码又取消不掉。
    const { toggleT0, ensureT0, removeT0 } = useT0Store.getState();

    toggleT0('920493.BJ');
    expect(useT0Store.getState().t0Watchlist).toEqual(['920493']);
    expect(useT0Store.getState().isT0('920493')).toBe(true);
    expect(useT0Store.getState().isT0('BJ920493')).toBe(true);

    ensureT0('920493');
    ensureT0('BJ920493');
    expect(useT0Store.getState().t0Watchlist).toEqual(['920493']);

    removeT0('920493.BJ');
    expect(useT0Store.getState().t0Watchlist).toEqual([]);
    expect(useT0Store.getState().isT0('920493')).toBe(false);
  });

  it('港股保持既有「剥前缀存裸码」口径，存量数据不受影响', () => {
    useT0Store.getState().toggleT0('hk00700');
    expect(useT0Store.getState().t0Watchlist).toEqual(['00700']);
    expect(useT0Store.getState().isT0('00700')).toBe(true);
  });

  it('北交所单股离场阈值能按任一写法读回', () => {
    useT0Store.getState().setStockExitAlertPct('920493.BJ', 3.5);
    expect(useT0Store.getState().stockExitAlertMap['920493']).toBe(3.5);
    expect(useT0Store.getState().getStockExitAlertPct('920493')).toBe(3.5);
    expect(useT0Store.getState().getStockExitAlertPct('BJ920493')).toBe(3.5);
  });

  it('setT0Collapsed stores the collapse state', () => {
    useT0Store.getState().setT0Collapsed(true);
    expect(useT0Store.getState().t0Collapsed).toBe(true);
    useT0Store.getState().setT0Collapsed(null);
    expect(useT0Store.getState().t0Collapsed).toBeNull();
  });

  it('setExitAlertPct stores the percentage exit threshold', () => {
    useT0Store.getState().setExitAlertPct(2.0);
    expect(useT0Store.getState().exitAlertPct).toBe(2.0);
    useT0Store.getState().setExitAlertPct(null);
    expect(useT0Store.getState().exitAlertPct).toBeNull();
  });
});
