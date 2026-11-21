import { beforeEach, describe, expect, it, vi } from 'vitest';
import { platformApi } from '../platform';

const { get, post, put, patch, deleteRequest } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  deleteRequest: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post, put, patch, delete: deleteRequest },
}));

describe('platformApi - favorites', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    deleteRequest.mockReset();
  });

  it('listUserFavorites 请求 /platform/favorites 并返回 items+version', async () => {
    get.mockResolvedValueOnce({
      data: {
        items: [
          { id: 1, symbol: '600519', name: '贵州茅台', tags: '白酒', note: '核心持仓', created_at: '2026-09-01T00:00:00', updated_at: '2026-09-25T00:00:00' },
        ],
        version: '2026-09-25T00:00:00',
      },
    });

    const result = await platformApi.listUserFavorites();

    expect(get).toHaveBeenCalledWith('/api/v1/platform/favorites');
    expect(result.items).toHaveLength(1);
    expect(result.items[0].symbol).toBe('600519');
    expect(result.items[0].tags).toBe('白酒');
    expect(result.version).toBe('2026-09-25T00:00:00');
  });

  it('upsertUserFavorite 发送 POST 到 /platform/favorites', async () => {
    post.mockResolvedValueOnce({
      data: { id: 2, symbol: '000858', name: '五粮液', tags: null, note: null, created_at: '2026-09-25T00:00:00', updated_at: '2026-09-25T00:00:00' },
    });

    const result = await platformApi.upsertUserFavorite({ symbol: '000858', name: '五粮液', tags: '白酒' });

    expect(post).toHaveBeenCalledWith('/api/v1/platform/favorites', {
      symbol: '000858', name: '五粮液', tags: '白酒',
    });
    expect(result.symbol).toBe('000858');
  });

  it('removeUserFavorite 发送 DELETE 到 /platform/favorites/{symbol}', async () => {
    deleteRequest.mockResolvedValueOnce({ data: { deleted: true } });

    const result = await platformApi.removeUserFavorite('600519');

    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/platform/favorites/600519');
    expect(result.deleted).toBe(true);
  });
});
