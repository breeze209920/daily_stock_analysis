import { beforeEach, describe, expect, it } from 'vitest';
import { useT0Store } from '../t0Store';

describe('t0Store 做T盯盘', () => {
  beforeEach(() => {
    useT0Store.getState().t0Watchlist = [];
    useT0Store.getState().t0Collapsed = null;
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
