import apiClient from './index';
import { toCamelCase } from './utils';

export interface MarketQuantPricePoint {
  date: string;
  open?: number;
  high?: number;
  low?: number;
  close?: number;
}

export interface MarketQuantStock {
  code: string;
  name: string;
  tradeDate: string;
  open?: number;
  high?: number;
  low?: number;
  close?: number;
  prevClose?: number;
  changePct?: number;
  amplitudePct?: number;
  volume?: number;
  amountYi?: number;
  turnoverRate?: number;
  volumeRatio?: number;
  nextDayProbabilityPct?: number;
  expectedReturnPct?: number;
  expectedUpsidePct?: number;
  expectedDownsidePct?: number;
  riskRewardRatio?: number;
  confidence?: number;
  nextDayValueScore?: number;
  riskLevel?: string;
  action?: string;
  strictOpportunity?: boolean;
  opportunityGrade?: 'A严格机会' | 'B备选观察' | 'C不入选' | string;
  entryReady?: boolean;
  entryCondition?: string;
  holdingHorizon?: string;
  dataQualityScore?: number;
  dataQualityStatus?: 'pass' | 'watch' | 'fail' | string;
  missingFields?: string[];
  hardFilterReasons?: string[];
  reasons: string[];
  priceHistory: MarketQuantPricePoint[];
}

export interface MarketQuantBreadthPoint {
  date: string;
  upCount: number;
  downCount: number;
  upRatioPct?: number;
  avgChangePct?: number;
  totalAmountYi?: number;
}

export interface MarketQuantOverview {
  success: boolean;
  topN: number;
  priceFilter?: {
    minPrice: number;
    maxPrice?: number | null;
    matched: number;
  };
  generatedAt?: string;
  tradeDate?: string;
  targetTradeDate?: string;
  dataSource?: string;
  dataStaleDays?: number;
  universeSize?: number;
  elapsedSeconds?: number;
  degradedReason?: string;
  model?: {
    version?: string;
    trainingSamples?: number;
    featureCount?: number;
    probabilityBaselinePct?: number;
    evaluation?: {
      hitAccuracy?: number | null;
      brierScore?: number | null;
      holdoutSamples?: number;
    };
  };
  dataStandard?: {
    version?: string;
    asOf?: string;
    freshnessDays?: number;
    universeSize?: number;
    qualityPassCount?: number;
    qualityPassRatioPct?: number;
    strictOpportunityCount?: number;
    strictOpportunityRatioPct?: number;
    rejectedReasons?: Record<string, number>;
    requiredFields?: string[];
    filters?: Record<string, number>;
  };
  market?: {
    tradeDate?: string;
    upCount?: number;
    downCount?: number;
    flatCount?: number;
    upRatioPct?: number;
    avgChangePct?: number;
    totalAmountYi?: number;
    sentimentScore?: number;
    sentimentLabel?: string;
    breadthSeries: MarketQuantBreadthPoint[];
  };
  rankings: {
    strictOpportunity: MarketQuantStock[];
    overnightValue: MarketQuantStock[];
    nextDayProbability: MarketQuantStock[];
    pctChange: MarketQuantStock[];
    volume: MarketQuantStock[];
    amplitude: MarketQuantStock[];
  };
  error?: string;
}

export interface MarketQuantStatus {
  refreshing: boolean;
  stage?: string;
  available: boolean;
  tradeDate?: string;
  generatedAt?: string;
  dataSource?: string;
}

export interface MarketQuantStockDetail {
  success: boolean;
  code: string;
  tradeDate?: string;
  targetTradeDate?: string;
  dataSource?: string;
  stock?: MarketQuantStock;
  error?: string;
}

export const marketQuantApi = {
  getOverview: async (
    topN = 5,
    force = false,
    minPrice?: number,
    maxPrice?: number,
  ): Promise<MarketQuantOverview> => {
    const response = await apiClient.get('/api/v1/market-quant/overview', {
      params: {
        top_n: topN,
        force,
        min_price: minPrice,
        max_price: maxPrice,
      },
      silent: true,
    });
    return toCamelCase<MarketQuantOverview>(response.data);
  },
  refresh: async (): Promise<{ success: boolean; status: string; message: string }> => {
    const response = await apiClient.post('/api/v1/market-quant/refresh');
    return response.data;
  },
  status: async (): Promise<MarketQuantStatus> => {
    const response = await apiClient.get('/api/v1/market-quant/status', { silent: true });
    return toCamelCase<MarketQuantStatus>(response.data);
  },
  getStock: async (code: string): Promise<MarketQuantStockDetail> => {
    const response = await apiClient.get(`/api/v1/market-quant/stocks/${encodeURIComponent(code)}`, {
      silent: true,
    });
    return toCamelCase<MarketQuantStockDetail>(response.data);
  },
};
