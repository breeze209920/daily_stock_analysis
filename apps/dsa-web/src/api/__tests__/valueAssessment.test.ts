import { beforeEach, describe, expect, it, vi } from 'vitest';
import { valueAssessmentApi } from '../valueAssessment';

const { get, post } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post },
}));

describe('valueAssessmentApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it('fetches value assessments with joined codes param', async () => {
    get.mockResolvedValueOnce({
      data: {
        items: [
          {
            code: '600519',
            name: '贵州茅台',
            session: 'open',
            rating: 'high',
            decision: 'buy',
            score: 82,
          },
          {
            code: '000001',
            name: '平安银行',
            data_status: 'pending',
          },
        ],
        last_updated_at: '2026-08-04T09:20:00',
        session: 'open',
      },
    });

    const result = await valueAssessmentApi.getValueAssessments(['600519', '000001']);

    expect(get).toHaveBeenCalledWith('/api/v1/stocks/value-assessments', {
      params: { codes: '600519,000001' },
      silent: true,
    });
    expect(result.items).toHaveLength(2);
    expect(result.items[0].rating).toBe('high');
    expect(result.items[1].data_status).toBe('pending');
    expect(result.last_updated_at).toBe('2026-08-04T09:20:00');
  });

  it('triggers refresh with codes when provided', async () => {
    post.mockResolvedValueOnce({ data: { status: 'started' } });

    const result = await valueAssessmentApi.refreshValueAssessments(['600519']);

    expect(post).toHaveBeenCalledWith('/api/v1/stocks/value-assessments/refresh', {
      codes: ['600519'],
      force: true,
    });
    expect(result.status).toBe('started');
  });

  it('triggers refresh without codes when list is empty', async () => {
    post.mockResolvedValueOnce({ data: { status: 'started' } });

    await valueAssessmentApi.refreshValueAssessments([]);

    expect(post).toHaveBeenCalledWith('/api/v1/stocks/value-assessments/refresh', {
      codes: undefined,
      force: true,
    });
  });

  it('fetches single-stock assessment history with days param', async () => {
    get.mockResolvedValueOnce({
      data: {
        items: [
          {
            code: '600519',
            rating: 'medium',
            prev_rating: 'low',
            change_direction: 'upgrade',
            assessed_at: '2026-08-03T15:20:00',
          },
        ],
      },
    });

    const result = await valueAssessmentApi.getValueAssessmentHistory('600519', 5);

    expect(get).toHaveBeenCalledWith('/api/v1/stocks/value-assessments/history', {
      params: { code: '600519', days: 5 },
    });
    expect(result.items[0].prev_rating).toBe('low');
    expect(result.items[0].change_direction).toBe('upgrade');
  });

  it('defaults history days to 10', async () => {
    get.mockResolvedValueOnce({ data: { items: [] } });

    await valueAssessmentApi.getValueAssessmentHistory('600519');

    expect(get).toHaveBeenCalledWith('/api/v1/stocks/value-assessments/history', {
      params: { code: '600519', days: 10 },
    });
  });
});
