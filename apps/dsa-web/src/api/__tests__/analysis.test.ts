import { beforeEach, describe, expect, it, vi } from 'vitest';
import { analysisApi, DuplicateTaskError } from '../analysis';

const { get, post, deleteRequest } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  deleteRequest: vi.fn(),
}));

vi.mock('../index', () => ({
  default: {
    get,
    post,
    delete: deleteRequest,
    defaults: { baseURL: 'http://localhost:8000' },
  },
}));

describe('analysisApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    deleteRequest.mockReset();
  });

  it('forecasts with defaults and a bounded first-load timeout', async () => {
    post.mockResolvedValueOnce({ data: { stock_code: '600519', forecast_bars: [] } });

    const result = await analysisApi.forecast({ stockCode: '600519' });

    expect(post).toHaveBeenCalledWith('/api/v1/analysis/forecast', {
      stock_code: '600519',
      lookback: 400,
      pred_len: 5,
      model_type: 'kronos-mini',
      temperature: 0.5,
      top_p: 0.9,
      sample_count: 3,
      apply_price_limit: true,
    }, { timeout: 100_000, retryOnNetworkError: true });
    expect(result.stockCode).toBe('600519');
  });

  it('forecasts with custom parameters', async () => {
    post.mockResolvedValueOnce({ data: {} });

    await analysisApi.forecast({
      stockCode: '000001',
      lookback: 200,
      predLen: 60,
      modelType: 'kronos-2',
      temperature: 0.5,
      topP: 0.8,
      sampleCount: 3,
      applyPriceLimit: false,
    });

    expect(post).toHaveBeenCalledWith('/api/v1/analysis/forecast', {
      stock_code: '000001',
      lookback: 200,
      pred_len: 60,
      model_type: 'kronos-2',
      temperature: 0.5,
      top_p: 0.8,
      sample_count: 3,
      apply_price_limit: false,
    }, { timeout: 100_000, retryOnNetworkError: true });
  });

  it('analyzes synchronously with default request fields', async () => {
    post.mockResolvedValueOnce({
      data: {
        status: 'success',
        result: {
          query_id: 'q-1',
          stock_code: '600519',
          stock_name: '贵州茅台',
          report: {
            meta: { query_id: 'q-1', stock_code: '600519', stock_name: '贵州茅台', report_type: 'detailed', created_at: '2026-08-04T09:00:00' },
            summary: { analysis_summary: 's', operation_advice: 'o', trend_prediction: 't', sentiment_score: 0.8 },
            strategy: {
              ideal_buy: '98-99元附近',
              secondary_buy: '95.0',
              stop_loss: '95.0',
              take_profit: '105.0',
            },
          },
        },
      },
    });

    const result = await analysisApi.analyze({ stockCode: '600519' });

    expect(post).toHaveBeenCalledWith('/api/v1/analysis/analyze', {
      stock_code: '600519',
      stock_codes: undefined,
      report_type: 'detailed',
      force_refresh: false,
      async_mode: false,
      analysis_phase: 'auto',
      stock_name: undefined,
      original_query: undefined,
      selection_source: undefined,
      skills: undefined,
      report_language: undefined,
    });
    const raw = result as unknown as {
      status?: string;
      result?: { report?: { meta?: { stockCode?: string; reportType?: string } } };
    };
    expect(raw.status).toBe('success');
    expect(raw.result?.report?.meta?.stockCode).toBe('600519');
    expect(raw.result?.report?.meta?.reportType).toBe('detailed');
    expect((raw.result?.report as { strategy?: { idealBuy?: string; secondaryBuy?: string } })?.strategy).toEqual({
      idealBuy: '98-99元附近',
      secondaryBuy: '95.0',
      stopLoss: '95.0',
      takeProfit: '105.0',
    });
  });

  it('analyzes with notify included when defined', async () => {
    post.mockResolvedValueOnce({ data: { status: 'success' } });

    await analysisApi.analyze({ stockCode: '600519', reportType: 'full', forceRefresh: true, asyncMode: false, notify: false });

    const payload = post.mock.calls[0][1];
    expect(payload.report_type).toBe('full');
    expect(payload.force_refresh).toBe(true);
    expect(payload.notify).toBe(false);
  });

  it('analyzes asynchronously and camelCases accepted payload', async () => {
    post.mockResolvedValueOnce({
      status: 202,
      data: { task_id: 't-1', accepted: true },
    });

    const result = await analysisApi.analyzeAsync({ stockCode: '600519' });

    const options = post.mock.calls[0][2];
    expect(options.validateStatus(200)).toBe(true);
    expect(options.validateStatus(202)).toBe(true);
    expect(options.validateStatus(409)).toBe(true);
    expect(options.validateStatus(500)).toBe(false);
    expect((result as unknown as { taskId?: string }).taskId).toBe('t-1');
  });

  it('throws DuplicateTaskError on 409 duplicate submission', async () => {
    const dupResponse = {
      status: 409,
      data: { error: 'duplicate', message: '正在分析中', stock_code: '600519', existing_task_id: 't-1' },
    };
    post.mockResolvedValueOnce(dupResponse).mockResolvedValueOnce(dupResponse);

    await expect(analysisApi.analyzeAsync({ stockCode: '600519' })).rejects.toBeInstanceOf(DuplicateTaskError);
    await expect(analysisApi.analyzeAsync({ stockCode: '600519' })).rejects.toMatchObject({
      name: 'DuplicateTaskError',
      stockCode: '600519',
      existingTaskId: 't-1',
      message: '正在分析中',
    });
  });

  it('triggers market review with accepted response', async () => {
    post.mockResolvedValueOnce({
      status: 202,
      data: { status: 'accepted', message: '已接受', send_notification: false, task_id: 't-9' },
    });

    const result = await analysisApi.triggerMarketReview({ sendNotification: false, reportLanguage: 'zh' });

    expect(post).toHaveBeenCalledWith(
      '/api/v1/analysis/market-review',
      { send_notification: false, report_language: 'zh' },
      expect.objectContaining({ validateStatus: expect.any(Function) }),
    );
    expect(result.status).toBe('accepted');
    expect(result.sendNotification).toBe(false);
    expect(result.taskId).toBe('t-9');
  });

  it('throws friendly error when market review already running', async () => {
    post
      .mockResolvedValueOnce({ status: 409, data: { detail: { message: '已有复盘任务' } } })
      .mockResolvedValueOnce({ status: 409, data: { message: '锁被占用' } })
      .mockResolvedValueOnce({ status: 409, data: {} });

    await expect(analysisApi.triggerMarketReview()).rejects.toThrow('已有复盘任务');
    await expect(analysisApi.triggerMarketReview()).rejects.toThrow('锁被占用');
    await expect(analysisApi.triggerMarketReview()).rejects.toThrow('大盘复盘正在执行中，请稍后再试');
  });

  it('gets task status and converts nested result recursively', async () => {
    get.mockResolvedValueOnce({
      data: {
        task_id: 't-1',
        status: 'completed',
        result: {
          query_id: 'q-1',
          stock_code: '600519',
          stock_name: '贵州茅台',
          report: {
            meta: { query_id: 'q-1', stock_code: '600519', stock_name: '贵州茅台', report_type: 'detailed', created_at: 'x' },
            summary: { analysis_summary: 's', operation_advice: 'o', trend_prediction: 't', sentiment_score: 0.8 },
          },
        },
      },
    });

    const result = await analysisApi.getStatus('t-1');

    expect(get).toHaveBeenCalledWith('/api/v1/analysis/status/t-1', { silent: true });
    expect(result.taskId).toBe('t-1');
    const rawStatus = result as unknown as { result?: { report?: { meta?: { stockCode?: string } } } };
    expect(rawStatus.result?.report?.meta?.stockCode).toBe('600519');
  });

  it('lists tasks, gets task flow, builds stream url and cancels tasks', async () => {
    get
      .mockResolvedValueOnce({ data: { tasks: [{ task_id: 't-1', status: 'pending' }], total: 1, pending: 1, processing: 0 } })
      .mockResolvedValueOnce({
        data: {
          task_id: 't-1',
          stock_code: '600519',
          status: 'running',
          summary: { failed_attempts: 0, fallback_count: 0, data_source_count: 3, event_count: 1 },
          lanes: [],
          nodes: [],
          edges: [],
          events: [],
          generated_at: 'x',
        },
      });
    post.mockResolvedValueOnce({ data: { task_id: 't-1', status: 'cancelled', message: 'ok' } });

    const tasks = await analysisApi.getTasks({ status: 'pending', limit: 10 });
    const flow = await analysisApi.getTaskFlow('t-1');
    const cancelled = await analysisApi.cancelTask('t-1');

    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/analysis/tasks', { params: { status: 'pending', limit: 10 }, silent: true });
    expect(get).toHaveBeenNthCalledWith(2, '/api/v1/analysis/tasks/t-1/flow');
    expect(post).toHaveBeenCalledWith('/api/v1/analysis/cancel/t-1');
    expect(tasks.tasks[0].taskId).toBe('t-1');
    expect(flow.summary.dataSourceCount).toBe(3);
    expect(cancelled.taskId).toBe('t-1');
    expect(analysisApi.getTaskStreamUrl()).toBe('http://localhost:8000/api/v1/analysis/tasks/stream');
  });

  it('force releases the market review lock', async () => {
    deleteRequest.mockResolvedValueOnce({ data: { status: 'released', was_locked: true, message: 'ok' } });

    const result = await analysisApi.forceReleaseMarketReviewLock();

    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/analysis/market-review/lock');
    expect(result.wasLocked).toBe(true);
  });
});
