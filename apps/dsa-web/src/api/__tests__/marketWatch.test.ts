import { beforeEach, describe, expect, it, vi } from 'vitest';
import { marketWatchApi } from '../marketWatch';

const { post } = vi.hoisted(() => ({ post: vi.fn() }));

vi.mock('../index', () => ({
  default: { post },
}));

describe('marketWatchApi', () => {
  beforeEach(() => {
    post.mockReset();
  });

  it('generates T0 signals', async () => {
    post.mockResolvedValueOnce({ data: { message: '生成完成' } });

    const result = await marketWatchApi.generateT0Signals();

    expect(post).toHaveBeenCalledWith('/api/v1/market-watch/generate-t0-signals');
    expect(result.message).toBe('生成完成');
  });
});
