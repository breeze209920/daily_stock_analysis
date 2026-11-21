import { beforeEach, describe, expect, it, vi } from 'vitest';
import { notificationsApi } from '../notifications';

const { get, post } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post },
}));

describe('notificationsApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it('lists web notifications with pagination params', async () => {
    get.mockResolvedValueOnce({
      data: {
        items: [{ id: 1, trigger_id: 9, channel: 'web', success: true, created_at: '2026-08-04', diagnostics: '{}' }],
        total: 1,
        page: 1,
        page_size: 20,
      },
    });

    const result = await notificationsApi.getNotifications(1, 20);

    expect(get).toHaveBeenCalledWith('/api/v1/alerts/notifications', {
      params: { channel: 'web', page: 1, page_size: 20 },
      silent: true,
    });
    expect((result.items[0] as unknown as Record<string, unknown>).trigger_id).toBe(9);
    expect(result.page_size).toBe(20);
  });

  it('defaults notification pagination', async () => {
    get.mockResolvedValueOnce({ data: { items: [], total: 0, page: 1, page_size: 20 } });

    await notificationsApi.getNotifications();

    expect(get).toHaveBeenCalledWith('/api/v1/alerts/notifications', {
      params: { channel: 'web', page: 1, page_size: 20 },
      silent: true,
    });
  });

  it('marks a single notification as read', async () => {
    post.mockResolvedValueOnce({ data: { success: true } });

    const result = await notificationsApi.markAsRead(5);

    expect(post).toHaveBeenCalledWith('/api/v1/notifications/5/read');
    expect(result.success).toBe(true);
  });

  it('marks all notifications as read', async () => {
    post.mockResolvedValueOnce({ data: { success: true } });

    const result = await notificationsApi.markAllAsRead();

    expect(post).toHaveBeenCalledWith('/api/v1/notifications/read_all');
    expect(result.success).toBe(true);
  });
});
