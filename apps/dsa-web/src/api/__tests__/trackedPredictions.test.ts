import { beforeEach, describe, expect, it, vi } from 'vitest';
import { trackedPredictionsApi } from '../trackedPredictions';

const { get, post, deleteRequest } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  deleteRequest: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post, delete: deleteRequest },
}));

describe('trackedPredictionsApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    deleteRequest.mockReset();
  });

  it('adds a tracked prediction converting camelCase to snake_case payload', async () => {
    post.mockResolvedValueOnce({
      data: {
        id: 11,
        code: '600519',
        name: '贵州茅台',
        prediction_price: 1850,
        prediction_score: 88,
      },
    });

    const result = await trackedPredictionsApi.addTrackedPrediction({
      code: '600519',
      name: '贵州茅台',
      predictionPrice: 1850,
      predictionScore: 88,
      shortTermPrediction: '短期看涨',
      midTermPrediction: '中期震荡上行',
      reason: '放量突破',
      screeningTag: 'yaogu',
    });

    expect(post).toHaveBeenCalledWith('/api/v1/predictions/track/', {
      code: '600519',
      name: '贵州茅台',
      prediction_price: 1850,
      prediction_score: 88,
      short_term_prediction: '短期看涨',
      mid_term_prediction: '中期震荡上行',
      reason: '放量突破',
      screening_tag: 'yaogu',
    });
    expect(result.id).toBe(11);
    expect(result.name).toBe('贵州茅台');
  });

  it('adds a tracked prediction without optional screening tag', async () => {
    post.mockResolvedValueOnce({ data: { id: 12 } });

    await trackedPredictionsApi.addTrackedPrediction({
      code: '000001',
      name: '平安银行',
      predictionPrice: 12,
      predictionScore: 70,
      shortTermPrediction: '横盘',
      midTermPrediction: '平稳',
      reason: '估值合理',
    });

    expect(post).toHaveBeenCalledWith('/api/v1/predictions/track/', {
      code: '000001',
      name: '平安银行',
      prediction_price: 12,
      prediction_score: 70,
      short_term_prediction: '横盘',
      mid_term_prediction: '平稳',
      reason: '估值合理',
      screening_tag: undefined,
    });
  });

  it('lists tracked predictions with limit param', async () => {
    get.mockResolvedValueOnce({ data: { items: [{ id: 1 }], total: 1 } });

    const result = await trackedPredictionsApi.getTrackedPredictions(20);

    expect(get).toHaveBeenCalledWith('/api/v1/predictions/track/', { params: { limit: 20 }, silent: true });
    expect(result.total).toBe(1);
  });

  it('defaults list limit to 50', async () => {
    get.mockResolvedValueOnce({ data: { items: [], total: 0 } });

    await trackedPredictionsApi.getTrackedPredictions();

    expect(get).toHaveBeenCalledWith('/api/v1/predictions/track/', { params: { limit: 50 }, silent: true });
  });

  it('deletes a tracked prediction by id', async () => {
    deleteRequest.mockResolvedValueOnce({ data: { deleted: true } });

    const result = await trackedPredictionsApi.deleteTrackedPrediction(7);

    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/predictions/track/7');
    expect(result).toEqual({ deleted: true });
  });

  it('verifies all and single predictions', async () => {
    post
      .mockResolvedValueOnce({ data: { verified: 3 } })
      .mockResolvedValueOnce({ data: { id: 7, verified: true } });

    const all = await trackedPredictionsApi.verifyAll();
    const one = await trackedPredictionsApi.verifyPrediction(7);

    expect(post).toHaveBeenNthCalledWith(1, '/api/v1/predictions/track/verify');
    expect(post).toHaveBeenNthCalledWith(2, '/api/v1/predictions/track/7/verify');
    expect(all.verified).toBe(3);
    expect(one.verified).toBe(true);
  });
});
