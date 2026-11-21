import apiClient from './index';
import { toCamelCase } from './utils';

export type MarketForceLayer = 'participant' | 'transaction' | 'anomaly' | 'fundamental';

export interface MarketForceCategory {
  id: string;
  label: string;
  layer: MarketForceLayer;
  status: string;
  note?: string;
  metrics?: Record<string, unknown>;
}

export interface MarketForceIndustryMetrics {
  memberCount?: number;
  changePct?: number | null;
  amountYi?: number | null;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  close?: number | null;
  prevClose?: number | null;
  volumeRatio?: number | null;
  turnoverRate?: number | null;
  hotCount?: number;
  coldCount?: number;
  nextDayProbabilityPct?: number | null;
  expectedReturnPct?: number | null;
  predOpenGapPct?: number | null;
  predChangePct?: number | null;
  forecastOpen?: number | null;
  forecastHigh?: number | null;
  forecastLow?: number | null;
  forecastClose?: number | null;
  forecastTargetDate?: string;
  fourPriceCoverage?: number;
  mainNetInflowYi?: number | null;
  mainCapitalCoverage?: number;
  marginBalanceYi?: number | null;
  marginNetBuyYi?: number | null;
  marginCoverage?: number;
  blockTradeAmountYi?: number | null;
  blockTradeCount?: number;
  hotMoneyNetBuyYi?: number | null;
  hotMoneyCount?: number;
  institutionNetBuyYi?: number | null;
  institutionHoldingRatioPct?: number | null;
  institutionCoverage?: number;
  executiveNetAmountYi?: number | null;
  executiveEventCount?: number;
  fundamentalScore?: number | null;
  fundamentalCoverage?: number;
  compositeScore?: number | null;
  limitUpCount?: number;
  subIndustryCount?: number;
  [key: string]: unknown;
}

export interface MarketForceIndustry {
  code: string;
  name: string;
  level: 1 | 2;
  metrics?: MarketForceIndustryMetrics;
  children?: MarketForceIndustry[];
  members?: string[];
  parentCode?: string;
  parentName?: string;
}

export interface MarketForceStockMetrics {
  code: string;
  name?: string;
  industryCode?: string;
  industryName?: string;
  changePct?: number | null;
  amountYi?: number | null;
  actualOpen?: number | null;
  actualHigh?: number | null;
  actualLow?: number | null;
  actualClose?: number | null;
  actualPrevClose?: number | null;
  mainNetInflowYi?: number | null;
  mainNetInflowRatioPct?: number | null;
  hotMoneyNetBuyYi?: number | null;
  hotMoneyBuyYi?: number | null;
  hotMoneySellYi?: number | null;
  hotMoneyOnList?: boolean;
  hotMoneyReason?: string;
  institutionNetBuyYi?: number | null;
  institutionBuyCount?: number;
  institutionSellCount?: number;
  blockTradeAmountYi?: number | null;
  blockTradePremiumPct?: number | null;
  blockTradeCount?: number;
  marginBalanceYi?: number | null;
  marginBuyYi?: number | null;
  marginNetBuyYi?: number | null;
  marginRepayYi?: number | null;
  institutionHoldingRatioPct?: number | null;
  institutionCoverage?: number;
  executiveNetAmountYi?: number | null;
  executiveAddAmountYi?: number | null;
  executiveReduceAmountYi?: number | null;
  executiveEventCount?: number;
  fundamentalScore?: number | null;
  compositeScore?: number | null;
  pe?: number | null;
  pb?: number | null;
  roe?: number | null;
  nextDayProbabilityPct?: number | null;
  expectedReturnPct?: number | null;
  forecastOpenGapPct?: number | null;
  forecastChangePct?: number | null;
  forecastOpen?: number | null;
  forecastHigh?: number | null;
  forecastLow?: number | null;
  forecastClose?: number | null;
  forecastPrevClose?: number | null;
  forecastTargetDate?: string;
  fourPriceSource?: string;
  fourPriceTier?: string;
  [key: string]: unknown;
}

export interface MarketForceEdge {
  source: string;
  target: string;
  type: MarketForceLayer | 'market';
  label: string;
  value?: number | null;
  unit?: string;
  status?: string;
}

export interface MarketForceSnapshot {
  schemaVersion: number;
  generatedAt: string;
  tradeDate: string;
  center: {
    id: string;
    label: string;
    metrics?: Record<string, unknown>;
  };
  categories: MarketForceCategory[];
  industries: MarketForceIndustry[];
  edges: MarketForceEdge[];
  stocks?: Record<string, MarketForceStockMetrics>;
  dataSources: Record<string, Record<string, unknown>>;
  marketContext?: Record<string, unknown>;
  marketStats?: {
    up: number;
    down: number;
    flat: number;
    totalAmountYi?: number;
    avgChangePct?: number;
  };
  methodology?: string;
}

export interface MarketForceResponse {
  success: boolean;
  data?: MarketForceSnapshot | null;
  message?: string;
}

export interface MarketForceStocksResponse {
  success: boolean;
  data?: { stocks?: Record<string, MarketForceStockMetrics> } | null;
}

export interface StockValuation {
  stockCode: string;
  /** 市盈率(TTM)；亏损股为负值 */
  peTtm?: number | null;
  /** 市盈率(静态)；与 TTM 口径不同，不参与亏损判定 */
  peStatic?: number | null;
  peDynamic?: number | null;
  pb?: number | null;
  /** peTtm 为负 = 亏损 */
  isLoss?: boolean;
  source?: string;
  asOf?: string;
}

export interface StockValuationResponse {
  success: boolean;
  data?: StockValuation | null;
  message?: string;
}

const FORCE_CACHE_TTL_MS = 60_000;
const forceResponseCache = new Map<string, { at: number; response: MarketForceResponse }>();
const forceInFlight = new Map<string, Promise<MarketForceResponse>>();
/** 个股明细按代码缓存：同一只股票被多个行业引用时只拉一次 */
const stockMetricsCache = new Map<string, MarketForceStockMetrics>();
/** 个股明细并发去重：势力图面板与资金画像头部会同时请求同一只票 */
const stockInFlight = new Map<string, Promise<void>>();

const fetchStockMetrics = async (
  codes?: string[],
  limit?: number,
): Promise<Record<string, MarketForceStockMetrics>> => {
  const { data } = await apiClient.get('/api/v1/market-review/market-force-map/stocks', {
    params: codes?.length ? { codes: codes.join(',') } : { limit },
    silent: true,
  });
  const payload = toCamelCase<MarketForceStocksResponse>(data);
  return payload.data?.stocks || {};
};

export const marketForceMapApi = {
  get: async (
    _stockCode?: string,
    options: { skipCache?: boolean; contextOnly?: boolean; slimStocks?: boolean } = {},
  ): Promise<MarketForceResponse> => {
    const slimStocks = options.slimStocks === true;
    // 后端 /market-force-map 并没有 stock_code / max_stocks 参数：按股票代码分档只会在
    // 每次切换个股时把同一份全市场快照重新拉一遍（线上实测一次 5-8s）。这里统一按
    // 「全市场快照」缓存，势力图面板与资金画像头部共享同一个请求。
    const cacheKey = slimStocks ? 'market:slim' : 'market:full';
    const hit = forceResponseCache.get(cacheKey);
    if (!options.skipCache && hit && Date.now() - hit.at < FORCE_CACHE_TTL_MS) {
      return hit.response;
    }
    const pending = forceInFlight.get(cacheKey);
    if (pending) return pending;
    const request = apiClient
      .get('/api/v1/market-review/market-force-map', {
        params: {
          // 首屏只要行业层：个股明细（占整包 ~89%）改由 getStocks 按行业展开时补齐
          include_stocks: slimStocks ? 0 : undefined,
        },
        silent: true,
      })
      .then(({ data }) => {
        const response = toCamelCase<MarketForceResponse>(data);
        forceResponseCache.set(cacheKey, { at: Date.now(), response });
        return response;
      })
      .finally(() => {
        forceInFlight.delete(cacheKey);
      });
    forceInFlight.set(cacheKey, request);
    return request;
  },
  /** 按代码批量取个股明细（行业展开时调用），结果在会话内缓存 */
  getStocks: async (codes: string[]): Promise<Record<string, MarketForceStockMetrics>> => {
    const unique = Array.from(new Set(codes.filter(Boolean)));
    const missing = unique.filter((code) => !stockMetricsCache.has(code));
    if (missing.length) {
      // 同一批代码被多个面板同时请求时只发一次（例如势力图面板 + 资金画像头部）
      const fresh = missing.filter((code) => !stockInFlight.has(code));
      if (fresh.length) {
        const batch = fetchStockMetrics(fresh)
          .then((fetched) => {
            for (const code of fresh) {
              // 上游没返回的也记一笔空对象，避免每次展开都重复请求
              stockMetricsCache.set(code, fetched[code] || ({ code } as MarketForceStockMetrics));
            }
          })
          .finally(() => {
            for (const code of fresh) stockInFlight.delete(code);
          });
        for (const code of fresh) stockInFlight.set(code, batch);
      }
      await Promise.all(
        missing.map((code) => stockInFlight.get(code) ?? Promise.resolve()),
      );
    }
    const result: Record<string, MarketForceStockMetrics> = {};
    for (const code of unique) {
      const item = stockMetricsCache.get(code);
      if (item) result[code] = item;
    }
    return result;
  },
  /** 因子图谱这类全市场视图：按成交额取前 N 只（合并进同一份会话缓存） */
  getTopStocks: async (limit = 1000): Promise<Record<string, MarketForceStockMetrics>> => {
    const fetched = await fetchStockMetrics(undefined, limit);
    for (const [code, metrics] of Object.entries(fetched)) {
      stockMetricsCache.set(code, metrics);
    }
    return fetched;
  },
  /** 单只 A 股估值（市盈率 TTM / 亏损标记）：势力图快照只覆盖重点股，普通个股按需查 */
  getValuation: async (stockCode: string): Promise<StockValuation | null> => {
    const { data } = await apiClient.get(
      `/api/v1/market-review/stock-valuation/${encodeURIComponent(stockCode)}`,
      { silent: true },
    );
    const payload = toCamelCase<StockValuationResponse>(data);
    return payload.success ? payload.data ?? null : null;
  },
  refresh: async (): Promise<{ success: boolean; message?: string }> => {
    const { data } = await apiClient.post('/api/v1/market-review/market-force-map/refresh');
    forceResponseCache.clear();
    stockMetricsCache.clear();
    return toCamelCase(data);
  },
};
