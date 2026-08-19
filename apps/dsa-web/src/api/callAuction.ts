import apiClient from './index';
import type { CallAuctionEvaluation, BatchCallAuctionResponse } from '../types/callAuction';

export const callAuctionApi = {
  /** 获取单只股票的集合竞价形态与早盘入场建议 */
  getEvaluation: async (stockCode: string): Promise<CallAuctionEvaluation | null> => {
    if (!stockCode) return null;
    try {
      const res = await apiClient.get<CallAuctionEvaluation>(`/api/v1/call-auction/${encodeURIComponent(stockCode)}`);
      return res.data;
    } catch {
      return null;
    }
  },

  /** 批量获取多只股票的集合竞价评估 */
  batchEvaluate: async (stockCodes: string[]): Promise<Record<string, CallAuctionEvaluation>> => {
    if (!stockCodes || !Array.isArray(stockCodes) || !stockCodes.length) return {};
    try {
      const res = await apiClient.post<BatchCallAuctionResponse>('/api/v1/call-auction/batch-evaluate', {
        stock_codes: stockCodes,
      });
      return res.data?.results || {};
    } catch {
      return {};
    }
  },
};
