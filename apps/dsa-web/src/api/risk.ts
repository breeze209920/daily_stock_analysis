// 持仓风险简报 API（历史案例对比 + 市场趋势评级 + 个股行业归属）
// 对应后端：GET /api/v1/risk/history

import apiClient from './index';
import { toCamelCase } from './utils';

export interface RiskCaseStats {
  sampleCount: number;
  forwardAvgPct: number | null;
  forwardWinRate: number | null;
  usedFallbackThreshold: boolean;
}

export interface RiskHistoryResult extends RiskCaseStats {
  maxSingleDayDrop: number | null;
  maxDrawdown: number | null;
}

export interface MarketTrendResult {
  pct5d: number | null;
  pct20d: number | null;
  trendLevel: 1 | 2 | 3 | 4 | 5;
  trendLabel: string;
}

export interface StockSectorInfo {
  industries: string[];
  primaryIndustry: string | null;
  regions: string[];
  concepts: string[];
  source?: string | null;
}

export interface RiskHistoryResponse {
  stockCode: string;
  stockName?: string | null;
  history: RiskHistoryResult;
  market: MarketTrendResult;
  sector: StockSectorInfo | null;
}

export const riskApi = {
  /** 持仓风险简报：后端缓存日 K 计算历史案例 + 趋势评级，并附个股行业归属 */
  async getRiskHistory(stockCode: string, lossPct: number): Promise<RiskHistoryResponse> {
    const { data } = await apiClient.get('/api/v1/risk/history', {
      params: { stock_code: stockCode, loss_pct: Number(lossPct.toFixed(2)) },
    });
    return toCamelCase<RiskHistoryResponse>(data);
  },
};
