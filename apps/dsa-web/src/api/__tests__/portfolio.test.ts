import { beforeEach, describe, expect, it, vi } from 'vitest';
import { portfolioApi } from '../portfolio';

const { get, post, deleteRequest } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  deleteRequest: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post, delete: deleteRequest },
}));

describe('portfolioApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    deleteRequest.mockReset();
  });

  it('lists and creates accounts', async () => {
    get.mockResolvedValueOnce({ data: { accounts: [{ id: 1, name: '主账户', base_currency: 'CNY' }] } });
    post.mockResolvedValueOnce({ data: { id: 2, name: '测试账户', base_currency: 'USD' } });

    const list = await portfolioApi.getAccounts(true);
    const created = await portfolioApi.createAccount({
      name: '测试账户',
      broker: 'manual',
      market: 'cn',
      baseCurrency: 'USD',
      ownerId: 'u1',
    });

    expect(get).toHaveBeenCalledWith('/api/v1/portfolio/accounts', { params: { include_inactive: true } });
    expect(post).toHaveBeenCalledWith('/api/v1/portfolio/accounts', {
      name: '测试账户',
      broker: 'manual',
      market: 'cn',
      base_currency: 'USD',
      owner_id: 'u1',
    });
    expect(list.accounts[0].baseCurrency).toBe('CNY');
    expect(created.baseCurrency).toBe('USD');
  });

  it('deletes accounts', async () => {
    deleteRequest.mockResolvedValueOnce({ data: { deleted: 1 } });

    const result = await portfolioApi.deleteAccount(3);

    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/portfolio/accounts/3');
    expect(result.deleted).toBe(1);
  });

  it('gets snapshot and risk with mapped query params', async () => {
    get
      .mockResolvedValueOnce({ data: { account_id: 1, total_market_value: 100000 } })
      .mockResolvedValueOnce({ data: { as_of: '2026-08-04', cost_method: 'fifo', currency: 'CNY', thresholds: { portfolio_alert: 0.3 } } });

    const snapshot = await portfolioApi.getSnapshot({ accountId: 1, asOf: '2026-08-04', costMethod: 'fifo', includeRealtime: true });
    const risk = await portfolioApi.getRisk({ includeRealtime: false });

    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/portfolio/snapshot', {
      params: { account_id: 1, as_of: '2026-08-04', cost_method: 'fifo', include_realtime: 'true' },
    });
    expect(get).toHaveBeenNthCalledWith(2, '/api/v1/portfolio/risk', {
      params: { include_realtime: 'false' },
    });
    expect(snapshot.totalMarketValue).toBe(100000);
    expect(risk.asOf).toBe('2026-08-04');
    expect(risk.thresholds.portfolioAlert).toBe(0.3);
  });

  it('analyzes position with defaults', async () => {
    post.mockResolvedValueOnce({ data: { task_id: 't-1' } });

    const result = await portfolioApi.analyzePosition('600519');

    expect(post).toHaveBeenCalledWith('/api/v1/portfolio/positions/600519/analysis', {
      account_id: undefined,
      analysis_phase: 'auto',
      force: false,
    });
    expect(result.taskId).toBe('t-1');
  });

  it('refreshes fx with params', async () => {
    post.mockResolvedValueOnce({ data: { as_of: '2026-08-04', pair_count: 2, updated_count: 3, stale_count: 0, error_count: 0 } });

    const result = await portfolioApi.refreshFx({ accountId: 1, asOf: '2026-08-04' });

    expect(post).toHaveBeenCalledWith('/api/v1/portfolio/fx/refresh', undefined, {
      params: { account_id: 1, as_of: '2026-08-04' },
    });
    expect(result.updatedCount).toBe(3);
  });

  it('creates, lists and deletes trades', async () => {
    post.mockResolvedValueOnce({ data: { id: 10 } });
    get.mockResolvedValueOnce({ data: { items: [{ id: 10, side: 'buy' }], total: 1 } });
    deleteRequest.mockResolvedValueOnce({ data: { deleted: 1 } });

    const created = await portfolioApi.createTrade({
      accountId: 1,
      symbol: '600519',
      tradeDate: '2026-08-04',
      side: 'buy',
      quantity: 100,
      price: 1800,
      market: 'cn',
    });
    const trades = await portfolioApi.listTrades({ accountId: 1, side: 'buy', page: 1, pageSize: 20 });
    const deleted = await portfolioApi.deleteTrade(10);

    expect(post).toHaveBeenCalledWith('/api/v1/portfolio/trades', {
      account_id: 1,
      symbol: '600519',
      trade_date: '2026-08-04',
      side: 'buy',
      quantity: 100,
      price: 1800,
      fee: 0,
      tax: 0,
      market: 'cn',
      currency: undefined,
      trade_uid: undefined,
      note: undefined,
    });
    expect(get).toHaveBeenCalledWith('/api/v1/portfolio/trades', {
      params: { account_id: 1, page: 1, page_size: 20, side: 'buy' },
    });
    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/portfolio/trades/10');
    expect(created.id).toBe(10);
    expect(trades.items[0].id).toBe(10);
    expect(deleted.deleted).toBe(1);
  });

  it('creates, lists and deletes cash ledger entries', async () => {
    post.mockResolvedValueOnce({ data: { id: 11 } });
    get.mockResolvedValueOnce({ data: { items: [{ id: 11, direction: 'in' }], total: 1 } });
    deleteRequest.mockResolvedValueOnce({ data: { deleted: 1 } });

    await portfolioApi.createCashLedger({ accountId: 1, eventDate: '2026-08-04', direction: 'in', amount: 5000, currency: 'CNY' });
    const ledger = await portfolioApi.listCashLedger({ direction: 'in' });
    await portfolioApi.deleteCashLedger(11);

    expect(post).toHaveBeenCalledWith('/api/v1/portfolio/cash-ledger', {
      account_id: 1,
      event_date: '2026-08-04',
      direction: 'in',
      amount: 5000,
      currency: 'CNY',
      note: undefined,
    });
    expect(get).toHaveBeenCalledWith('/api/v1/portfolio/cash-ledger', { params: { direction: 'in' } });
    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/portfolio/cash-ledger/11');
    expect(ledger.items[0].id).toBe(11);
  });

  it('creates, lists and deletes corporate actions', async () => {
    post.mockResolvedValueOnce({ data: { id: 12 } });
    get.mockResolvedValueOnce({ data: { items: [{ id: 12, action_type: 'split_adjustment' }], total: 1 } });
    deleteRequest.mockResolvedValueOnce({ data: { deleted: 1 } });

    await portfolioApi.createCorporateAction({
      accountId: 1,
      symbol: '600519',
      effectiveDate: '2026-08-04',
      actionType: 'split_adjustment',
      market: 'cn',
      currency: 'CNY',
    });
    const actions = await portfolioApi.listCorporateActions({ actionType: 'split_adjustment' });
    await portfolioApi.deleteCorporateAction(12);

    expect(post).toHaveBeenCalledWith('/api/v1/portfolio/corporate-actions', {
      account_id: 1,
      symbol: '600519',
      effective_date: '2026-08-04',
      action_type: 'split_adjustment',
      market: 'cn',
      currency: 'CNY',
      cash_dividend_per_share: undefined,
      split_ratio: undefined,
      note: undefined,
    });
    expect(get).toHaveBeenCalledWith('/api/v1/portfolio/corporate-actions', {
      params: { action_type: 'split_adjustment' },
    });
    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/portfolio/corporate-actions/12');
    expect(actions.items[0].id).toBe(12);
  });

  it('lists import brokers and parses/commits csv imports', async () => {
    get.mockResolvedValueOnce({ data: { brokers: [{ broker: 'ths', aliases: [] }] } });
    post
      .mockResolvedValueOnce({ data: { record_count: 1, records: [{ trade_date: '2026-08-04', symbol: '600519', side: 'buy', quantity: 100, price: 10, fee: 0, tax: 0, dedup_hash: 'h' }] } })
      .mockResolvedValueOnce({ data: { account_id: 1, record_count: 1, inserted_count: 5, duplicate_count: 0, failed_count: 0, dry_run: true, errors: [] } });

    const brokerList = await portfolioApi.listImportBrokers();
    const parsed = await portfolioApi.parseCsvImport('ths', new File(['x'], 'a.csv'));
    const committed = await portfolioApi.commitCsvImport(1, 'ths', new File(['x'], 'a.csv'), true);

    expect(get).toHaveBeenCalledWith('/api/v1/portfolio/imports/csv/brokers');
    expect(post).toHaveBeenCalledTimes(2);
    expect(brokerList.brokers[0].broker).toBe('ths');
    expect(parsed.records[0].symbol).toBe('600519');
    expect(committed.insertedCount).toBe(5);
  });
});
