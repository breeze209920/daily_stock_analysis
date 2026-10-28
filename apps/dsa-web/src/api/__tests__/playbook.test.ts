import { beforeEach, describe, expect, it, vi } from 'vitest';
import { playbookApi } from '../playbook';

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));

vi.mock('../index', () => ({
  default: { get, post },
}));

describe('playbookApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it('requests playbook endpoints with the /api/v1 prefix', async () => {
    get.mockResolvedValue({ data: { code: 200, data: null } });
    post.mockResolvedValue({ data: { code: 200, data: {} } });

    await playbookApi.getToday();
    await playbookApi.getByDate('2026-10-28');
    await playbookApi.getHistory(15);
    await playbookApi.runPhase('all', false);

    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/playbook/today');
    expect(get).toHaveBeenNthCalledWith(2, '/api/v1/playbook/date/2026-10-28');
    expect(get).toHaveBeenNthCalledWith(3, '/api/v1/playbook/history?limit=15');
    expect(post).toHaveBeenCalledWith('/api/v1/playbook/run', { phase: 'all', send_notification: false });
  });

  it('unwraps the history list from the response envelope', async () => {
    get.mockResolvedValueOnce({ data: { code: 200, data: [{ date: '2026-10-28' }] } });

    const history = await playbookApi.getHistory(3);

    expect(get).toHaveBeenCalledWith('/api/v1/playbook/history?limit=3');
    expect(history).toEqual([{ date: '2026-10-28' }]);
  });
});
