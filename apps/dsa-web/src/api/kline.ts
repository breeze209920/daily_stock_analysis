/**
 * 多周期 K 线 & 实时行情 API 调用层
 *
 * 对应后端接口：
 * - GET /api/v1/analysis/kline/{stock_code}  多周期 K 线
 * - GET /api/v1/realtime/quote/{stock_code}  单只实时行情
 * - POST /api/v1/realtime/quotes             批量实时行情
 */

import apiClient from './index';
import { toCamelCase } from './utils';

// ─── 数据类型定义 ──────────────────────────────────────────────────────────

export interface KLineBar {
  date: string;
  open?: number;
  high?: number;
  low?: number;
  close?: number;
  volume?: number;
  amount?: number;
  pctChg?: number;
  ma5?: number;
  ma10?: number;
  ma20?: number;
  macd?: number;
  macdSignal?: number;
  macdHist?: number;
  rsi?: number;
  /** KDJ K 值 */
  kdjK?: number;
  /** KDJ D 值 */
  kdjD?: number;
  /** KDJ J 值 */
  kdjJ?: number;
  volumeRatio?: number;
  /** AI 情绪分值（0-100），仅有历史分析记录时填充 */
  sentimentScore?: number;
  /** 操作建议，仅有历史分析记录时填充 */
  action?: string;
  /** 对应历史分析记录 ID，点击可跳转 */
  reportId?: number;
}

export interface TechnicalScore {
  trendScore?: number;
  momentumScore?: number;
  volumeScore?: number;
  compositeScore?: number;
  biasPct?: number;
  maAlignment?: 'bullish' | 'bearish' | 'mixed';
  macdStatus?: 'golden_cross' | 'death_cross' | 'bullish_diverge' | 'bearish_diverge' | 'neutral';
  rsiStatus?: 'overbought' | 'oversold' | 'bullish' | 'bearish' | 'neutral';
  /** KDJ 状态 */
  kdjStatus?: 'golden_cross' | 'death_cross' | 'overbought' | 'oversold' | 'neutral';
}

export type KLinePeriod = 'day' | 'week' | 'month' | '60min' | '30min' | '15min' | '5min' | '1min';

export interface KLinePeriodData {
  period: KLinePeriod;
  periodLabel: string;
  bars: KLineBar[];
  technicalScore?: TechnicalScore;
  dataSource?: string;
  fetchedAt?: string;
  isPartial: boolean;
  error?: string;
}

export interface ChipDistributionInfo {
  /** 平均持仓成本 */
  avgCost?: number;
  /** 获利比例 0-1 */
  profitRatio?: number;
  /** 90%筹码成本下限 */
  cost90Low?: number;
  /** 90%筹码成本上限 */
  cost90High?: number;
  /** 70%筹码成本下限 */
  cost70Low?: number;
  /** 70%筹码成本上限 */
  cost70High?: number;
  /** 90%筹码集中度 */
  concentration90?: number;
  /** 数据来源 akshare | estimated_from_kline */
  source?: string;
  /** 数据日期 */
  date?: string;
  /** 主力持仓动向：accumulating/distributing/neutral */
  mainForceTrend?: 'accumulating' | 'distributing' | 'neutral';
  /** 主力持仓动向描述 */
  mainForceDesc?: string;
  /** 主力动向评分：-1（派发）~ +1（吸筹） */
  mainForceScore?: number;
  /** 筹码分布直方图（价格→占比，升序），用于 K 线图右侧叠加筹码峰 */
  distribution?: Array<{ price: number; ratio: number }>;
}

export interface MultiPeriodKLineResponse {
  stockCode: string;
  stockName?: string;
  market?: string;
  periods: KLinePeriodData[];
  latestPrice?: number;
  latestChangePct?: number;
  latestSentimentScore?: number;
  latestAction?: string;
  latestReportId?: number;
  /** 筹码分布数据（用于 K 线图叠加显示） */
  chip?: ChipDistributionInfo;
  generatedAt: string;
}

export interface RealtimeQuote {
  stockCode: string;
  stockName?: string;
  price?: number;
  open?: number;
  high?: number;
  low?: number;
  prevClose?: number;
  change?: number;
  changePct?: number;
  volume?: number;
  amount?: number;
  turnoverRate?: number;
  volumeRatio?: number;
  marketPhase?: 'premarket' | 'intraday' | 'lunch_break' | 'postmarket' | 'non_trading' | 'unknown';
  /** 当前市场所处交易日 YYYY-MM-DD（上海时区） */
  tradeDate?: string;
  isTrading: boolean;
  updatedAt: string;
  dataSource?: string;
}

export interface RealtimeQuoteResponse {
  items: RealtimeQuote[];
  total: number;
  fetchedAt: string;
}

// ─── 请求参数 ──────────────────────────────────────────────────────────────

export interface GetKLineParams {
  periods?: KLinePeriod[];
  withAnnotations?: boolean;
  fast?: boolean;
}

const klineMemoryCache = new Map<string, { timestamp: number; data: MultiPeriodKLineResponse }>();
const CLIENT_CACHE_TTL = 10_000; // 10s 内存极速缓存

// ─── API 函数 ──────────────────────────────────────────────────────────────

export const klineApi = {
  /**
   * 同步获取当前内存中的 K 线缓存数据（若存在且未过期，可实现首帧 0ms 渲染秒开）
   */
  getCachedMultiPeriodKLine: (stockCode: string, params: GetKLineParams = {}): MultiPeriodKLineResponse | null => {
    const { periods = ['day', 'week'], withAnnotations = true, fast = false } = params;
    const cacheKey = `${stockCode}:${[...periods].sort().join(',')}:${withAnnotations}:${fast}`;
    const cached = klineMemoryCache.get(cacheKey);
    if (cached && Date.now() - cached.timestamp < CLIENT_CACHE_TTL) {
      return cached.data;
    }
    return null;
  },

  /**
   * 获取个股多周期 K 线数据（含技术指标与历史 AI 分析分值节点）
   */
  getMultiPeriodKLine: async (
    stockCode: string,
    params: GetKLineParams = {},
    options: { skipCache?: boolean } = {},
  ): Promise<MultiPeriodKLineResponse> => {
    const { periods = ['day', 'week'], withAnnotations = true, fast = false } = params;
    const cacheKey = `${stockCode}:${[...periods].sort().join(',')}:${withAnnotations}:${fast}`;

    if (!options.skipCache) {
      const cached = klineMemoryCache.get(cacheKey);
      if (cached && Date.now() - cached.timestamp < CLIENT_CACHE_TTL) {
        return cached.data;
      }
    }

    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/kline/${encodeURIComponent(stockCode)}`,
      {
        params: {
          periods: periods.join(','),
          with_annotations: withAnnotations,
          fast,
        },
        // K 线数据量较大，设置 20s 超时
        timeout: 20_000,
        silent: true,
      },
    );

    const data = toCamelCase<MultiPeriodKLineResponse>(response.data as unknown as Record<string, unknown>);
    // 递归转换 periods 内部数据
    if (Array.isArray(data.periods)) {
      data.periods = data.periods.map((p) => ({
        ...p,
        bars: Array.isArray(p.bars)
          ? p.bars.map((b) => toCamelCase<KLineBar>(b as unknown as Record<string, unknown>))
          : [],
      }));
    }

    klineMemoryCache.set(cacheKey, { timestamp: Date.now(), data });
    return data;
  },

  /**
   * 静默预加载 K 线数据（悬停卡片/加载列表时提前触发，实现"秒点秒看"）
   */
  prefetchMultiPeriodKLine: (stockCode: string, params: GetKLineParams = {}): void => {
    if (!stockCode) return;
    klineApi.getMultiPeriodKLine(stockCode, params).catch(() => { /* 静默忽略预加载失败 */ });
  },

  /**
   * 获取单只实时行情（专为 10-15s 轮询优化）
   */
  getRealtimeQuote: async (stockCode: string, fast = false): Promise<RealtimeQuote> => {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/realtime/quote/${encodeURIComponent(stockCode)}`,
      { timeout: 15_000, silent: true, params: fast ? { fast: 1 } : undefined },
    );
    return toCamelCase<RealtimeQuote>(response.data as unknown as Record<string, unknown>);
  },

  getRealtimeQuotesBatch: async (stockCodes: string[]): Promise<RealtimeQuoteResponse> => {
    const chunkSize = 20;
    const allItems: RealtimeQuote[] = [];
    let fetchedAt = '';

    for (let i = 0; i < stockCodes.length; i += chunkSize) {
      const chunk = stockCodes.slice(i, i + chunkSize);
      const response = await apiClient.post<Record<string, unknown>>(
        '/api/v1/realtime/quotes',
        chunk,
        { timeout: 30_000, silent: true },
      );
      const data = toCamelCase<RealtimeQuoteResponse>(response.data as unknown as Record<string, unknown>);
      if (Array.isArray(data.items)) {
        const chunkItems = data.items.map((item) => toCamelCase<RealtimeQuote>(item as unknown as Record<string, unknown>));
        allItems.push(...chunkItems);
      }
      fetchedAt = data.fetchedAt || fetchedAt;
    }

    return {
      items: allItems,
      total: allItems.length,
      fetchedAt: fetchedAt || new Date().toISOString(),
    };
  },
};
