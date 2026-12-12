import { describe, expect, it, vi } from 'vitest';
import type { InternalAxiosRequestConfig } from 'axios';
import { createStaticAdapter, staticDataPath } from '../staticAdapter';

const config = (url: string, params?: Record<string, unknown>): InternalAxiosRequestConfig => ({
  url,
  method: 'get',
  params,
  headers: {} as InternalAxiosRequestConfig['headers'],
});

describe('staticAdapter 文件名映射', () => {
  it('默认榜单 → 无参数文件名', () => {
    expect(staticDataPath('/api/v1/jiayi-score/four-price-rank'))
      .toBe('data-api/jiayi-score__four-price-rank.json');
  });

  it('basis/tier 参数按字母序进文件名，limit 忽略', () => {
    expect(staticDataPath('/api/v1/jiayi-score/four-price-rank', {
      limit: 10, tier: 'strict', basis: 'open_to_close',
    })).toBe('data-api/jiayi-score__four-price-rank__basis-open_to_close__tier-strict.json');
  });

  it('accuracy/target_date 不进文件名（快照不分档、单日期）', () => {
    expect(staticDataPath('/api/v1/jiayi-score/four-price-rank', {
      accuracy: 'high', target_date: '2026-12-14', basis: 'composite', tier: 'strict',
    })).toBe('data-api/jiayi-score__four-price-rank__basis-composite__tier-strict.json');
  });

  it('all 参数不进文件名（与后端默认口径一致）', () => {
    expect(staticDataPath('/api/v1/jiayi-score/four-price-rank', {
      tier: 'all', basis: 'prev_close',
    })).toBe('data-api/jiayi-score__four-price-rank__basis-prev_close.json');
  });

  it('多段端点用双下划线连接', () => {
    expect(staticDataPath('/api/v1/pool/analysis/stats'))
      .toBe('data-api/pool__analysis__stats.json');
  });
});

describe('staticAdapter 请求路由', () => {
  it('GET 从静态 JSON 读取并缓存', async () => {
    const payload = { gainers: [], losers: [] };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true, status: 200, statusText: 'OK', json: async () => payload,
    });
    vi.stubGlobal('fetch', fetchMock);

    const adapter = createStaticAdapter({ base: '/daily_stock_analysis' });
    const first = await adapter(config('/api/v1/jiayi-score/four-price-rank', { limit: 10 }));
    const second = await adapter(config('/api/v1/jiayi-score/four-price-rank', { limit: 50 }));

    expect(first.data).toEqual(payload);
    expect(second.data).toEqual(payload);
    expect(fetchMock).toHaveBeenCalledTimes(1); // limit 不影响文件名 → 命中缓存
    expect(fetchMock.mock.calls[0][0]).toBe(
      '/daily_stock_analysis/data-api/jiayi-score__four-price-rank.json',
    );
    vi.unstubAllGlobals();
  });

  it('写操作明确返回 405，不假成功', async () => {
    const adapter = createStaticAdapter();
    const resp = await adapter({
      ...config('/api/v1/alerts/rules'),
      method: 'post',
      data: {},
    });
    expect(resp.status).toBe(405);
    expect(resp.data).toMatchObject({ error: 'static_mode_write_blocked' });
  });

  it('持仓类写操作也不得假成功（无 localStorage 落库实现）', async () => {
    const adapter = createStaticAdapter();
    for (const method of ['post', 'put', 'delete'] as const) {
      const resp = await adapter({
        ...config('/api/v1/portfolio/positions'),
        method,
        data: { stock_code: '600000', quantity: 100 },
      });
      expect(resp.status).toBe(405);
      expect(resp.data).toMatchObject({ error: 'static_mode_write_blocked' });
    }
  });

  it('流式端点返回 405', async () => {
    const adapter = createStaticAdapter();
    const resp = await adapter(config('/api/v1/agent/chat/stream'));
    expect(resp.status).toBe(405);
    expect(resp.data).toMatchObject({ error: 'static_mode_unsupported' });
  });
});
