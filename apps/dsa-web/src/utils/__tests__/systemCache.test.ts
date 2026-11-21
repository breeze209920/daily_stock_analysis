import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearSystemCache } from '../systemCache';

vi.mock('../../api/system', () => ({
  systemApi: {
    clearCache: vi.fn().mockResolvedValue(undefined),
  },
}));

describe('clearSystemCache', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.clearAllTimers();
    vi.useRealTimers();
  });

  it('clears cache data without rotating the licensed device identity', async () => {
    const machineCode = 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF';
    window.localStorage.setItem('dsa:device-machine-code', machineCode);
    window.localStorage.setItem('temporary-cache', 'clear-me');

    await clearSystemCache();

    expect(window.localStorage.getItem('dsa:device-machine-code')).toBe(machineCode);
    expect(window.localStorage.getItem('temporary-cache')).toBeNull();
  });
});
