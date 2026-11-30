import { beforeEach, describe, expect, it, vi } from 'vitest';
import { lockedStocksApi } from '../lockedStocks';

const { get, post, put, deleteRequest } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  deleteRequest: vi.fn(),
}));

vi.mock('../index', () => ({
  default: {
    get,
    post,
    put,
    delete: deleteRequest,
    defaults: { baseURL: 'http://localhost:8000' },
  },
}));

describe('lockedStocksApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    put.mockReset();
    deleteRequest.mockReset();
  });

  it('locks and unlocks stocks', async () => {
    post
      .mockResolvedValueOnce({ data: { success: true, data: { id: 1, code: '600519' } } })
      .mockResolvedValueOnce({ data: { success: true, data: { id: 1, status: 'unlocked' } } })
      .mockResolvedValueOnce({ data: { success: true, data: { id: 2, status: 'unlocked' } } });

    const locked = await lockedStocksApi.lockStock({
      code: '600519',
      name: '贵州茅台',
      lock_price: 1800,
      buy_price: 1750,
      volume: 100,
      priority: 'A',
    });
    const unlocked = await lockedStocksApi.unlockStock(1);
    const unlockedWithPrice = await lockedStocksApi.unlockStock(2, 105);

    expect(post).toHaveBeenNthCalledWith(1, '/api/v1/locked-stocks/lock', {
      code: '600519',
      name: '贵州茅台',
      lock_price: 1800,
      buy_price: 1750,
      volume: 100,
      priority: 'A',
    });
    expect(post).toHaveBeenNthCalledWith(2, '/api/v1/locked-stocks/1/unlock', { settle_price: undefined });
    expect(post).toHaveBeenNthCalledWith(3, '/api/v1/locked-stocks/2/unlock', { settle_price: 105 });
    expect(locked.data?.code).toBe('600519');
    expect(unlocked.data?.status).toBe('unlocked');
    expect(unlockedWithPrice.data?.status).toBe('unlocked');
  });

  it('gets locked stocks with status param and without', async () => {
    get
      .mockResolvedValueOnce({ data: { success: true, data: [{ id: 1, code: '600519' }] } })
      .mockResolvedValueOnce({ data: { success: true, data: [] } });

    const active = await lockedStocksApi.getLockedStocks('active');
    const all = await lockedStocksApi.getLockedStocks();

    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/locked-stocks', {
      params: { status: 'active', value_level: undefined, is_today: undefined },
      timeout: 8000,
    });
    expect(get).toHaveBeenNthCalledWith(2, '/api/v1/locked-stocks', {
      params: { status: undefined, value_level: undefined, is_today: undefined },
      timeout: 8000,
    });
    expect(active.data?.[0].code).toBe('600519');
    expect(all.success).toBe(true);
  });

  it('gets reconciliations and logs', async () => {
    get
      .mockResolvedValueOnce({ data: { success: true, data: [{ id: 1, locked_stock_id: 2, close_price: 10 }] } })
      .mockResolvedValueOnce({ data: { success: true, data: [{ id: 1, action: 'buy' }] } });

    const recs = await lockedStocksApi.getReconciliations(2);
    const logs = await lockedStocksApi.getLogs(2);

    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/locked-stocks/2/reconciliations');
    expect(get).toHaveBeenNthCalledWith(2, '/api/v1/locked-stocks/2/logs');
    expect(recs.data?.[0].close_price).toBe(10);
    expect(logs.data?.[0].action).toBe('buy');
  });

  it('runs reconciliation, updates priority and stock, deletes stock', async () => {
    post.mockResolvedValueOnce({ data: { success: true, reconciled_count: 3 } });
    put
      .mockResolvedValueOnce({ data: { success: true, data: { id: 1, priority: 'S' } } })
      .mockResolvedValueOnce({ data: { success: true, data: { id: 1, buy_price: 20 } } });
    deleteRequest.mockResolvedValueOnce({ data: { success: true } });

    const reconciled = await lockedStocksApi.runReconciliation();
    await lockedStocksApi.updatePriority(1, 'S');
    await lockedStocksApi.updateStock(1, { buy_price: 20, lock_price: 22, volume: 200 });
    await lockedStocksApi.deleteStock(1);

    expect(post).toHaveBeenCalledWith('/api/v1/locked-stocks/reconcile-all');
    expect(put).toHaveBeenNthCalledWith(1, '/api/v1/locked-stocks/1/priority', { priority: 'S' });
    expect(put).toHaveBeenNthCalledWith(2, '/api/v1/locked-stocks/1', { buy_price: 20, lock_price: 22, volume: 200 });
    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/locked-stocks/1');
    expect(reconciled.reconciled_count).toBe(3);
  });

  it('builds export url from client base url', () => {
    expect(lockedStocksApi.getExportUrl()).toBe('http://localhost:8000/api/v1/locked-stocks/export');
  });

  it('adds and lists transactions', async () => {
    post.mockResolvedValueOnce({
      data: { success: true, data: { id: 1, locked_stock_id: 2, transaction_type: 'buy', price: 10, volume: 100 } },
    });
    get.mockResolvedValueOnce({ data: { success: true, data: [{ id: 1, transaction_type: 'sell' }] } });

    const added = await lockedStocksApi.addTransaction(2, { transaction_type: 'buy', price: 10, volume: 100, notes: 'x' });
    const listed = await lockedStocksApi.getTransactions(2);

    expect(post).toHaveBeenCalledWith('/api/v1/locked-stocks/2/transactions', {
      transaction_type: 'buy',
      price: 10,
      volume: 100,
      notes: 'x',
    });
    expect(get).toHaveBeenCalledWith('/api/v1/locked-stocks/2/transactions');
    expect(added.data?.transaction_type).toBe('buy');
    expect(listed.data?.[0].transaction_type).toBe('sell');
  });
});
