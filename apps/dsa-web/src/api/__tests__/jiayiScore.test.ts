import { beforeEach, describe, expect, it, vi } from 'vitest';
import { inlineScoreToItem, jiayiScoreApi } from '../jiayiScore';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));

vi.mock('../index', () => ({
  default: { get },
}));

describe('jiayiScoreApi', () => {
  beforeEach(() => {
    get.mockReset();
  });

  it('dedupes/normalizes codes and camelCases the batch response', async () => {
    get.mockResolvedValueOnce({
      data: {
        success: true,
        data: {
          items: {
            '600825': {
              code: '600825',
              name: '新华传媒',
              trade_date: '2026-10-08',
              composite_score: 71.4,
              rating: 'B',
              rating_label: '上涨潜力较强',
              prediction: {
                open: 6.9,
                high: 7.12,
                low: 6.66,
                close: 7.05,
                prev_close: 6.71,
                confidence: 62,
                prob_up: 55,
                change_pct: 4.3,
                source: 'panel',
                raw_open: 6.82,
                raw_high: 7.03,
                raw_low: 6.31,
                raw_close: 6.58,
                note: '开盘/收盘为幅度收缩+锚定昨收后的展示口径，不可用于判断涨停；最高/最低为模型原始输出，可表达上行空间。',
              },
              dimensions: {
                prediction: {
                  score: 72.3,
                  label: '预测面',
                  weight: 0.35,
                  base_weight: 0.35,
                  proxy: false,
                  reasons: ['预测上行空间 +6.11%'],
                },
              },
              weights_used: { prediction: 0.35 },
              missing_dimensions: ['fundamental'],
              missing_labels: ['基本面'],
              reasons: ['预测面：预测上行空间 +6.11%'],
              fundamentals: {
                pe: 211.81,
                pb: 2.99,
                dividend_yield: 0.71,
                market_cap_yi: 79.84,
                circ_mv_yi: 76.65,
                roe: 2.94,
                roe_report_date: '2025-12-31',
                source: 'tencent_quote+eastmoney_roe',
              },
            },
          },
          missing: ['000001'],
        },
        meta: {
          available: true,
          generated_at: '2026-10-09T19:31:02',
          trade_date: '2026-10-08',
          counts: { total: 1, prediction_panel: 1, prediction_engine: 0 },
          ttl_seconds: 600,
          weights: { prediction: 0.35 },
          rating_bands: [{ floor: 72, rating: 'A', label: '上涨潜力强' }],
        },
      },
    });

    const result = await jiayiScoreApi.getStocks(['600825', '600825', ' 000001 ']);

    expect(get).toHaveBeenCalledWith('/api/v1/jiayi-score/stocks', {
      params: { codes: '600825,000001' },
      silent: true,
    });
    const item = result.items['600825'];
    expect(item.compositeScore).toBe(71.4);
    expect(item.rating).toBe('B');
    expect(item.ratingLabel).toBe('上涨潜力较强');
    expect(item.prediction?.source).toBe('panel');
    expect(item.prediction?.prevClose).toBe(6.71);
    // 原始四价（未收缩）+ 口径说明需随响应 camelCase 映射到位
    expect(item.prediction?.rawClose).toBe(6.58);
    expect(item.prediction?.rawHigh).toBe(7.03);
    expect(item.prediction?.rawOpen).toBe(6.82);
    expect(item.prediction?.rawLow).toBe(6.31);
    expect(item.prediction?.note).toContain('不可用于判断涨停');
    expect(item.dimensions.prediction?.baseWeight).toBe(0.35);
    expect(item.missingDimensions).toEqual(['fundamental']);
    // 结构化基本面（含 ROE 与报告期）需随响应 camelCase 映射到位
    expect(item.fundamentals?.roe).toBe(2.94);
    expect(item.fundamentals?.roeReportDate).toBe('2025-12-31');
    expect(item.fundamentals?.pe).toBe(211.81);
    expect(item.fundamentals?.marketCapYi).toBe(79.84);
    expect(item.fundamentals?.source).toBe('tencent_quote+eastmoney_roe');
    expect(result.missing).toEqual(['000001']);
    expect(result.meta?.generatedAt).toBe('2026-10-09T19:31:02');
    expect(result.meta?.counts.predictionPanel).toBe(1);
    expect(result.meta?.ttlSeconds).toBe(600);
    expect(result.meta?.ratingBands[0]).toEqual({ floor: 72, rating: 'A', label: '上涨潜力强' });
  });

  it('does not call the API when no codes are given', async () => {
    const result = await jiayiScoreApi.getStocks(['  ', '']);

    expect(get).not.toHaveBeenCalled();
    expect(result).toEqual({ items: {}, missing: [], meta: null });
  });

  it('chunks more than twenty live-monitor codes and merges every response', async () => {
    get.mockImplementation(async (_url: string, config: { params: { codes: string } }) => ({
      data: {
        success: true,
        data: {
          items: config.params.codes.split(',').map((code) => ({
            stock_code: code,
            monitor: { live_available: true },
          })),
          missing: [],
          fetched_at: '2026-10-20T14:00:00+08:00',
        },
      },
    }));
    const codes = Array.from({ length: 25 }, (_, index) => String(600000 + index));

    const result = await jiayiScoreApi.getLiveMonitor(codes);

    expect(get).toHaveBeenCalledTimes(2);
    expect(result.items).toHaveLength(25);
    expect(result.items.at(-1)?.stockCode).toBe('600024');
    expect(result.fetchedAt).toBe('2026-10-20T14:00:00+08:00');
  });

  it('keeps successful chunks when one batch keeps failing', async () => {
    get.mockImplementation(async (_url: string, config: { params: { codes: string } }) => {
      const chunk = config.params.codes.split(',');
      if (chunk.includes('600000')) {
        throw new Error('chunk failed');
      }
      return {
        data: {
          success: true,
          data: {
            items: chunk.map((code) => ({
              stock_code: code,
              monitor: { live_available: true },
            })),
            missing: [],
            fetched_at: '2026-10-20T14:00:00+08:00',
          },
        },
      };
    });
    const codes = Array.from({ length: 25 }, (_, index) => String(600000 + index));

    const result = await jiayiScoreApi.getLiveMonitor(codes);

    // 第一批失败 + 重试仍失败；第二批成功，不能因为一批失败把整组行情丢掉。
    expect(get).toHaveBeenCalledTimes(3);
    expect(result.items).toHaveLength(5);
    expect(result.items[0]?.stockCode).toBe('600020');
    expect(result.fetchedAt).toBe('2026-10-20T14:00:00+08:00');
  });

  it('returns meta from the dedicated meta endpoint', async () => {
    get.mockResolvedValueOnce({
      data: { success: true, data: { available: true, generated_at: 'x', ttl_seconds: 600 } },
    });

    const meta = await jiayiScoreApi.getMeta();

    expect(get).toHaveBeenCalledWith('/api/v1/jiayi-score/meta', { silent: true });
    expect(meta?.ttlSeconds).toBe(600);
  });

  it('maps inline list fields into a full item (null when absent)', () => {
    expect(inlineScoreToItem(null, '600825', '新华传媒')).toBeNull();
    expect(inlineScoreToItem({ compositeScore: null, rating: null }, '600825')).toBeNull();

    const item = inlineScoreToItem(
      { compositeScore: 71.4, rating: 'B', ratingLabel: '上涨潜力较强', scoreReasons: ['预测面：依据'] },
      '600825',
      '新华传媒',
    );
    expect(item?.code).toBe('600825');
    expect(item?.compositeScore).toBe(71.4);
    expect(item?.dimensions).toEqual({});
    expect(item?.reasons).toEqual(['预测面：依据']);
    // 未内联 fundamentals 时为 null（前端按「无基本面明细」降级）
    expect(item?.fundamentals).toBeNull();
  });

  it('carries inline fundamentals through to the full item', () => {
    const item = inlineScoreToItem(
      {
        compositeScore: 71.4,
        rating: 'B',
        fundamentals: { roe: 13.44, roeReportDate: '2025-12-31', marketCapYi: 9000 },
      },
      '600036',
      '招商银行',
    );
    expect(item?.fundamentals?.roe).toBe(13.44);
    expect(item?.fundamentals?.roeReportDate).toBe('2025-12-31');
  });
});
