import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screeningApi, SCREENING_DIRECTION_LABELS, screeningDirectionLabel } from '../screening';

const { get, post, put, deleteRequest } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  deleteRequest: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post, put, delete: deleteRequest },
}));

describe('screeningApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    put.mockReset();
    deleteRequest.mockReset();
  });

  it('lists screening prompts', async () => {
    get.mockResolvedValueOnce({
      data: [
        { _id: 'p1', name: '妖股方向', category: 'yaogu', content: '...', is_active: true, is_system: true, sort_order: 1 },
      ],
    });

    const result = await screeningApi.getPrompts();

    expect(get).toHaveBeenCalledWith('/api/v1/screening/prompts', { silent: true });
    expect(result[0].name).toBe('妖股方向');
  });

  it('creates and updates prompts', async () => {
    post.mockResolvedValueOnce({ data: { _id: 'p2', name: '新模板', category: 'custom' } });
    put.mockResolvedValueOnce({ data: { _id: 'p2', name: '改后模板', category: 'custom' } });

    const created = await screeningApi.createPrompt({ name: '新模板', category: 'custom' });
    const updated = await screeningApi.updatePrompt('p2', { name: '改后模板' });

    expect(post).toHaveBeenCalledWith('/api/v1/screening/prompts', { name: '新模板', category: 'custom' });
    expect(put).toHaveBeenCalledWith('/api/v1/screening/prompts/p2', { name: '改后模板' });
    expect(created._id).toBe('p2');
    expect(updated.name).toBe('改后模板');
  });

  it('deletes and reorders prompts', async () => {
    deleteRequest.mockResolvedValueOnce({ data: {} });
    post.mockResolvedValueOnce({ data: { ok: true } });

    await screeningApi.deletePrompt('p1');
    await screeningApi.reorderPrompts(['p2', 'p1']);

    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/screening/prompts/p1');
    expect(post).toHaveBeenCalledWith('/api/v1/screening/prompts/reorder', { prompt_ids: ['p2', 'p1'] });
  });

  it('executes screening with full price/custom/direction payload', async () => {
    post.mockResolvedValueOnce({ data: { task_id: 't-1' } });

    const result = await screeningApi.execute(
      ['p1'],
      'qwen',
      { status: 'sunny' },
      5.5,
      88.8,
      '仅筛选价格低于30元的涨停候选',
      'yaogu',
    );

    expect(post).toHaveBeenCalledWith('/api/v1/screening/execute', {
      prompt_ids: ['p1'],
      model_type: 'qwen',
      weather: { status: 'sunny' },
      price_min: 5.5,
      price_max: 88.8,
      custom_instructions: '仅筛选价格低于30元的涨停候选',
      direction: 'yaogu',
    });
    expect(result.task_id).toBe('t-1');
  });

  it('executes screening with nullable fields', async () => {
    post.mockResolvedValueOnce({ data: { task_id: 't-2' } });

    await screeningApi.execute();

    expect(post).toHaveBeenCalledWith('/api/v1/screening/execute', {
      prompt_ids: undefined,
      model_type: undefined,
      weather: undefined,
      price_min: undefined,
      price_max: undefined,
      custom_instructions: undefined,
      direction: undefined,
    });
  });

  it('gets task status on success', async () => {
    get.mockResolvedValueOnce({
      data: { _id: 't-1', status: 'completed', model_type: 'qwen', price_min: 5, price_max: 30 },
    });

    const result = await screeningApi.getTaskStatus('t-1');

    expect(get).toHaveBeenCalledWith('/api/v1/screening/tasks/t-1');
    expect(result.status).toBe('completed');
    expect(result.price_max).toBe(30);
  });

  it('wraps task status errors with httpStatus', async () => {
    get.mockRejectedValueOnce({ response: { status: 500 } });

    await expect(screeningApi.getTaskStatus('t-1')).rejects.toMatchObject({
      message: 'Failed to get task status',
      httpStatus: 500,
    });
  });

  it('rethrows task status errors without response', async () => {
    const networkError = new Error('network down');
    get.mockRejectedValueOnce(networkError);

    await expect(screeningApi.getTaskStatus('t-1')).rejects.toThrow('network down');
  });

  it('gets latest task and maps 404 to no tasks found', async () => {
    get
      .mockResolvedValueOnce({ data: { _id: 't-9', status: 'pending', model_type: 'qwen' } })
      .mockRejectedValueOnce({ response: { status: 404 } })
      .mockRejectedValueOnce({ response: { status: 503 } });

    const ok = await screeningApi.getLatestTask();
    expect(ok._id).toBe('t-9');
    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/screening/tasks/latest', { silent: true });

    await expect(screeningApi.getLatestTask()).rejects.toThrow('No tasks found');
    await expect(screeningApi.getLatestTask()).rejects.toThrow('Failed to get latest task status');
  });

  it('lists tasks, stats, deletes and controls tasks, and evaluates', async () => {
    get
      .mockResolvedValueOnce({ data: { tasks: [{ _id: 't-1', status: 'completed' }], total: 1 } })
      .mockResolvedValueOnce({ data: { status: 'success', total_tasks: 5, avg_win_rate_3d: 0.62 } })
      .mockResolvedValueOnce({ data: { evaluated: 3 } });
    deleteRequest.mockResolvedValueOnce({ data: {} });
    post.mockResolvedValueOnce({ data: { ok: true } });

    const list = await screeningApi.listTasks(10);
    const stats = await screeningApi.getStats();
    await screeningApi.deleteTask('t-1');
    await screeningApi.controlTask('t-1', 'pause');
    const evaluation = await screeningApi.evaluateTask('t-1');

    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/screening/tasks?limit=10');
    expect(get).toHaveBeenNthCalledWith(2, '/api/v1/screening/stats', { silent: true });
    expect(get).toHaveBeenNthCalledWith(3, '/api/v1/screening/tasks/t-1/evaluate');
    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/screening/tasks/t-1');
    expect(post).toHaveBeenCalledWith('/api/v1/screening/tasks/t-1/control', { action: 'pause' });
    expect(list.tasks[0].status).toBe('completed');
    expect(stats.avg_win_rate_3d).toBe(0.62);
    expect(evaluation.evaluated).toBe(3);
  });
});

describe('screening direction labels', () => {
  it('maps direction keys to chinese labels', () => {
    expect(SCREENING_DIRECTION_LABELS).toEqual({
      yaogu: '妖股',
      steady: '稳步上涨',
      t0: 'T+0',
      custom: '自定义',
      sparrow: '麻雀战法',
    });
  });

  it('resolves label helper for known, unknown and empty directions', () => {
    expect(screeningDirectionLabel('yaogu')).toBe('妖股');
    expect(screeningDirectionLabel('steady')).toBe('稳步上涨');
    expect(screeningDirectionLabel('t0')).toBe('T+0');
    expect(screeningDirectionLabel('custom')).toBe('自定义');
    expect(screeningDirectionLabel('unknown-key')).toBeUndefined();
    expect(screeningDirectionLabel(undefined)).toBeUndefined();
    expect(screeningDirectionLabel(null)).toBeUndefined();
  });
});
