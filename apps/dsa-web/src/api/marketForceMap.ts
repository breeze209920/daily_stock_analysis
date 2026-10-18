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
  volumeRatio?: number | null;
  turnoverRate?: number | null;
  hotCount?: number;
  coldCount?: number;
  nextDayProbabilityPct?: number | null;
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
  changePct?: number | null;
  amountYi?: number | null;
  mainNetInflowYi?: number | null;
  mainNetInflowRatioPct?: number | null;
  hotMoneyNetBuyYi?: number | null;
  hotMoneyOnList?: boolean;
  institutionNetBuyYi?: number | null;
  institutionBuyCount?: number;
  institutionSellCount?: number;
  blockTradeAmountYi?: number | null;
  blockTradePremiumPct?: number | null;
  marginBalanceYi?: number | null;
  marginNetBuyYi?: number | null;
  executiveNetAmountYi?: number | null;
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
  methodology?: string;
}

export interface MarketForceResponse {
  success: boolean;
  data?: MarketForceSnapshot | null;
  message?: string;
}

export const marketForceMapApi = {
  get: async (): Promise<MarketForceResponse> => {
    const { data } = await apiClient.get('/api/v1/market-review/market-force-map', {
      silent: true,
    });
    return toCamelCase<MarketForceResponse>(data);
  },
  refresh: async (): Promise<{ success: boolean; message?: string }> => {
    const { data } = await apiClient.post('/api/v1/market-review/market-force-map/refresh');
    return toCamelCase(data);
  },
};
