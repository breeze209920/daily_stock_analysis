import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AsyncBacktestStatusResponse } from '../../types/backtest';
import { backtestApi } from '../backtest';

const { get, post } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post },
}));

describe('backtestApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it('submits async backtest with snake_case payload', async () => {
    post.mockResolvedValueOnce({ data: { task_id: 'task-9' } });

    const result = await backtestApi.submitAsyncBacktest({
      strategyName: 'ma5',
      code: '600519',
      startDate: '2026-01-01',
      endDate: '2026-08-04',
      params: { threshold: 0.6 },
    });

    expect(post).toHaveBeenCalledWith('/api/v1/backtest/submit', {
      strategy_name: 'ma5',
      code: '600519',
      start_date: '2026-01-01',
      end_date: '2026-08-04',
      params: { threshold: 0.6 },
    });
    expect(result.taskId).toBe('task-9');
  });

  it('gets async backtest task status without conversion', async () => {
    get.mockResolvedValueOnce({ data: { task_id: 'task-9', status: 'completed' } });

    const result = (await backtestApi.getBacktestTaskStatus('task-9')) as AsyncBacktestStatusResponse & {
      task_id: string;
    };

    expect(get).toHaveBeenCalledWith('/api/v1/backtest/status/task-9', { silent: true });
    expect(result.task_id).toBe('task-9');
    expect(result.status).toBe('completed');
  });
});
