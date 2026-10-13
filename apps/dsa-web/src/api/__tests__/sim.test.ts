import { beforeEach, describe, expect, it, vi } from 'vitest';
import { simApi } from '../sim';

const { get, post } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post },
}));

describe('simApi follow plans', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it('loads the follow-plan list with a long, silent timeout', async () => {
    get.mockResolvedValueOnce({ data: { plans: [], followed: [] } });

    await simApi.listFollowPlans(7);

    expect(get).toHaveBeenCalledWith('/api/v1/sim/accounts/7/follow-plans', {
      params: { limit: 8 },
      timeout: 180_000,
      silent: true,
    });
  });

  it('submits a follow with the long timeout', async () => {
    post.mockResolvedValueOnce({ data: { plan: {}, order: {} } });

    await simApi.followPlan(7, '600519', 200);

    expect(post).toHaveBeenCalledWith(
      '/api/v1/sim/accounts/7/follow-plans/follow',
      { symbol: '600519', quantity: 200 },
      { timeout: 180_000 },
    );
  });
});
