import { beforeEach, describe, expect, it, vi } from 'vitest';
import { klineApi } from '../kline';

const { get, post } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post },
}));

describe('klineApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it('fetches multi-period kline with defaults and camelCases nested bars', async () => {
    get.mockResolvedValueOnce({
      data: {
        stock_code: '600519',
        stock_name: '贵州茅台',
        periods: [
          {
            period: 'day',
            period_label: '日K',
            bars: [{ date: '2026-08-04', pct_chg: 1.23, ma5: 1800, macd_hist: 0.12 }],
          },
        ],
        latest_price: 1810,
        latest_change_pct: 1.23,
        generated_at: '2026-08-04T09:00:00',
      },
    });

    const result = await klineApi.getMultiPeriodKLine('600519');

    expect(get).toHaveBeenCalledWith('/api/v1/kline/600519', {
      params: { periods: 'day,week', with_annotations: true, fast: false, full_history: false },
      timeout: 20_000,
      silent: true,
    });
    expect(result.stockCode).toBe('600519');
    expect(result.stockName).toBe('贵州茅台');
    expect(result.periods[0].periodLabel).toBe('日K');
    expect(result.periods[0].bars[0].pctChg).toBe(1.23);
    expect(result.periods[0].bars[0].macdHist).toBe(0.12);
    expect(result.latestPrice).toBe(1810);
    expect(result.generatedAt).toBe('2026-08-04T09:00:00');
  });

  it('caps concurrent kline requests so the pool cannot flood the backend', async () => {
    let active = 0;
    let peak = 0;
    const releases: Array<() => void> = [];
    get.mockImplementation(() => {
      active += 1;
      peak = Math.max(peak, active);
      return new Promise((resolve) => {
        releases.push(() => {
          active -= 1;
          resolve({ data: { stock_code: 'x', periods: [], generated_at: 'x' } });
        });
      });
    });

    const pending = Array.from({ length: 10 }, (_, i) => klineApi.getMultiPeriodKLine(`code-${i}`));
    await new Promise((resolve) => { setTimeout(resolve, 0); });
    expect(get).toHaveBeenCalledTimes(6);

    while (releases.length > 0) {
      releases.shift()!();
      await new Promise((resolve) => { setTimeout(resolve, 0); });
    }
    await Promise.all(pending);

    expect(peak).toBeLessThanOrEqual(6);
    expect(get).toHaveBeenCalledTimes(10);
  });

  it('serves foreground kline requests before queued low-priority bulk work', async () => {
    const calls: string[] = [];
    const releases: Array<() => void> = [];
    get.mockImplementation((url: string) => {
      calls.push(url);
      return new Promise((resolve) => {
        releases.push(() => resolve({ data: { stock_code: 'x', periods: [], generated_at: 'x' } }));
      });
    });

    // 占满 6 个槽位，模拟个股栏批量技术数据在后台排队
    const filling = Array.from({ length: 6 }, (_, i) =>
      klineApi.getMultiPeriodKLine(`prio-fill-${i}`, {}, { priority: 'low' }));
    await new Promise((resolve) => { setTimeout(resolve, 0); });
    expect(calls).toHaveLength(6);

    // 队列顺序：后台请求先到，前台请求后到
    const queuedLow = klineApi.getMultiPeriodKLine('prio-low', {}, { priority: 'low' });
    const queuedHigh = klineApi.getMultiPeriodKLine('prio-high', {}, { priority: 'high' });
    await new Promise((resolve) => { setTimeout(resolve, 0); });
    expect(calls).toHaveLength(6);

    // 释放一个槽位：前台请求应插队先拿到，后台请求继续等待
    releases.shift()!();
    await new Promise((resolve) => { setTimeout(resolve, 0); });
    expect(calls).toContain('/api/v1/kline/prio-high');
    expect(calls).not.toContain('/api/v1/kline/prio-low');

    while (releases.length > 0) {
      releases.shift()!();
      await new Promise((resolve) => { setTimeout(resolve, 0); });
    }
    await Promise.all([...filling, queuedLow, queuedHigh]);
  });

  it('passes custom periods and withAnnotations=false', async () => {
    get.mockResolvedValueOnce({ data: { stock_code: '000001', periods: [], generated_at: 'x' } });

    await klineApi.getMultiPeriodKLine('000001', { periods: ['5min', '15min'], withAnnotations: false });

    expect(get).toHaveBeenCalledWith('/api/v1/kline/000001', {
      params: { periods: '5min,15min', with_annotations: false, fast: false, full_history: false },
      timeout: 20_000,
      silent: true,
    });
  });

  it('passes fast mode for first-paint K-line rendering', async () => {
    get.mockResolvedValueOnce({ data: { stock_code: '600519', periods: [], generated_at: 'x' } });

    await klineApi.getMultiPeriodKLine('600519', {
      periods: ['day'],
      withAnnotations: false,
      fast: true,
    });

    expect(get).toHaveBeenCalledWith('/api/v1/kline/600519', {
      params: { periods: 'day', with_annotations: false, fast: true, full_history: false },
      timeout: 20_000,
      silent: true,
    });
  });

  it('encodes stock code in kline url', async () => {
    get.mockResolvedValueOnce({ data: { stock_code: 'SH600519', periods: [], generated_at: 'x' } });

    await klineApi.getMultiPeriodKLine('SH600519');

    expect(get).toHaveBeenCalledWith('/api/v1/kline/SH600519', expect.objectContaining({}));
  });

  it('fetches a single realtime quote with silent timeout', async () => {
    get.mockResolvedValueOnce({
      data: {
        stock_code: '000001',
        stock_name: '平安银行',
        change_pct: 2.1,
        is_trading: true,
        market_phase: 'intraday',
        updated_at: '2026-08-04T10:00:00',
      },
    });

    const result = await klineApi.getRealtimeQuote('000001');

    expect(get).toHaveBeenCalledWith('/api/v1/realtime/quote/000001', {
      timeout: 15_000,
      silent: true,
    });
    expect(result.stockCode).toBe('000001');
    expect(result.changePct).toBe(2.1);
    expect(result.isTrading).toBe(true);
    expect(result.marketPhase).toBe('intraday');
  });

  it('fetches realtime quotes in chunks of 100 in parallel and merges items', async () => {
    post
      .mockResolvedValueOnce({
        data: {
          items: [
            { stock_code: '600001', change_pct: 1.0 },
            { stock_code: '600002', change_pct: 2.0 },
          ],
          total: 2,
          fetched_at: '2026-08-04T10:00:00Z',
        },
      })
      .mockResolvedValueOnce({
        data: {
          items: [{ stock_code: '600101', change_pct: 3.0 }],
          total: 1,
          fetched_at: '2026-08-04T10:00:01Z',
        },
      });

    const codes = Array.from({ length: 120 }, (_, i) => `60${String(i + 1).padStart(4, '0')}`);
    const result = await klineApi.getRealtimeQuotesBatch(codes);

    // 后端单次上限 100 只：120 只应并行发 2 个分片，而不是按旧实现 6 个「20 只」串行请求
    expect(post).toHaveBeenCalledTimes(2);
    expect(post).toHaveBeenNthCalledWith(1, '/api/v1/realtime/quotes', codes.slice(0, 100), {
      timeout: 30_000,
      silent: true,
    });
    expect(post).toHaveBeenNthCalledWith(2, '/api/v1/realtime/quotes', codes.slice(100), {
      timeout: 30_000,
      silent: true,
    });
    expect(result.total).toBe(3);
    expect(result.items[0].stockCode).toBe('600001');
    expect(result.items[1].changePct).toBe(2.0);
    expect(result.items[2].stockCode).toBe('600101');
    expect(result.fetchedAt).toBe('2026-08-04T10:00:00Z');
  });

  it('handles empty code list without calling the api', async () => {
    const result = await klineApi.getRealtimeQuotesBatch([]);

    expect(post).not.toHaveBeenCalled();
    expect(result.total).toBe(0);
    expect(result.items).toEqual([]);
    expect(result.fetchedAt).toMatch(/^\d{4}-\d{2}-\d{2}T/);
  });
});
