import { beforeEach, describe, expect, it, vi } from 'vitest';
import { watchlistApi } from '../watchlist';

const { get, post, patch, deleteRequest } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  deleteRequest: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post, patch, delete: deleteRequest },
}));

describe('watchlistApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    patch.mockReset();
    deleteRequest.mockReset();
  });

  it('lists watchlist with camelCase conversion', async () => {
    get.mockResolvedValueOnce({
      data: {
        items: [
          {
            symbol: '600519',
            name: '贵州茅台',
            level: 'A',
            buy_price: 1800,
            n1_info: 'n1',
            n2_info: 'n2',
            note: '长期持有',
            created_at: '2026-08-01T09:00:00',
          },
        ],
        total: 1,
      },
    });

    const result = await watchlistApi.list();

    expect(get).toHaveBeenCalledWith('/api/v1/watchlist');
    expect(result.items[0].symbol).toBe('600519');
    expect(result.items[0].buyPrice).toBe(1800);
    expect(result.items[0].n1Info).toBe('n1');
    expect(result.items[0].note).toBe('长期持有');
  });

  it('upserts watchlist item mapping fields to snake_case', async () => {
    post.mockResolvedValueOnce({
      data: { symbol: '000001', name: '平安银行', level: 'watch', buy_price: 12.5 },
    });

    const result = await watchlistApi.upsert({
      symbol: '000001',
      market: 'SZ',
      level: 'watch',
      buyPrice: 12.5,
      n1Info: 'x',
      note: 'test',
    });

    expect(post).toHaveBeenCalledWith('/api/v1/watchlist', {
      symbol: '000001',
      market: 'SZ',
      level: 'watch',
      buy_price: 12.5,
      n1_info: 'x',
      n2_info: null,
      note: 'test',
    });
    expect(result.buyPrice).toBe(12.5);
  });

  it('upserts with null market and missing optional fields', async () => {
    post.mockResolvedValueOnce({ data: { symbol: '000001', level: 'special' } });

    await watchlistApi.upsert({ symbol: '000001', level: 'special' });

    expect(post).toHaveBeenCalledWith('/api/v1/watchlist', {
      symbol: '000001',
      market: null,
      level: 'special',
      buy_price: null,
      n1_info: null,
      n2_info: null,
      note: null,
    });
  });

  it('patches watchlist item with clear_buy_price flag', async () => {
    patch.mockResolvedValueOnce({
      data: { symbol: '600519', level: 'watch', buy_price: 1850 },
    });

    const result = await watchlistApi.patch('600519', {
      level: 'watch',
      buyPrice: 1850,
      clearBuyPrice: false,
    });

    expect(patch).toHaveBeenCalledWith('/api/v1/watchlist/600519', {
      level: 'watch',
      market: undefined,
      buy_price: 1850,
      clear_buy_price: false,
      n1_info: undefined,
      n2_info: undefined,
      note: undefined,
    });
    expect(result.buyPrice).toBe(1850);
  });

  it('removes watchlist item', async () => {
    deleteRequest.mockResolvedValueOnce({ data: { deleted: 1, symbol: '600519' } });

    const result = await watchlistApi.remove('600519');

    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/watchlist/600519');
    expect(result.deleted).toBe(1);
  });
});
