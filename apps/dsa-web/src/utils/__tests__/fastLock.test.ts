import { beforeEach, describe, expect, it, vi } from 'vitest';
import { executeFastLock } from '../fastLock';
import { lockedStocksApi } from '../../api/lockedStocks';
import { watchlistApi } from '../../api/watchlist';
import { notification } from 'antd';

vi.mock('../../api/lockedStocks', () => ({
  lockedStocksApi: { lockStock: vi.fn() },
}));

vi.mock('../../api/watchlist', () => ({
  watchlistApi: { upsert: vi.fn() },
}));

const { ensureT0Mock } = vi.hoisted(() => ({ ensureT0Mock: vi.fn() }));

vi.mock('../../stores/t0Store', () => ({
  useT0Store: { getState: () => ({ ensureT0: ensureT0Mock }) },
}));

describe('executeFastLock', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('locks stock, upserts watchlist and ensures t0 on success', async () => {
    vi.mocked(lockedStocksApi.lockStock).mockResolvedValue({ success: true, data: { id: 1 } } as never);
    vi.mocked(watchlistApi.upsert).mockResolvedValue({ id: 1 } as never);

    const ok = await executeFastLock({ stockCode: '600519', stockName: '贵州茅台', currentPrice: 1800 });

    expect(ok).toBe(true);
    expect(lockedStocksApi.lockStock).toHaveBeenCalledWith({
      code: '600519',
      name: '贵州茅台',
      buy_price: 1800,
      lock_price: 1800,
      volume: 100,
      priority: 'N1',
      is_today: true,
    });
    expect(watchlistApi.upsert).toHaveBeenCalledWith({ symbol: '600519', level: 'special' });
    expect(ensureT0Mock).toHaveBeenCalledWith('600519');
  });

  it('shows error notification and returns false on lock failure', async () => {
    vi.mocked(lockedStocksApi.lockStock).mockRejectedValue(new Error('锁失败'));
    const errorSpy = vi.spyOn(notification, 'error').mockImplementation((() => {}) as never);

    const ok = await executeFastLock({ stockCode: '600519', stockName: '贵州茅台' });

    expect(ok).toBe(false);
    expect(errorSpy).toHaveBeenCalledWith(expect.objectContaining({ message: '锁定失败' }));
    expect(watchlistApi.upsert).not.toHaveBeenCalled();
    expect(ensureT0Mock).not.toHaveBeenCalled();
  });
});
