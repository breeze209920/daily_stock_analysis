/**
 * 行业势力图 API（/api/v1/market-review/industry-force-graph）。
 *
 * 口径与「行业热力图」一致（等权涨跌幅 / 成交额 / 涨跌家数 / 领涨领跌），
 * 区别是走**申万一级 → 二级**两层层级，供可动势力图做展开收起。
 */
import apiClient from './index';
import { toCamelCase } from './utils';
import type { ForceNodeInput, ForceQuote } from '../utils/forceGraphLayout';

export interface IndustryForceGraphStats {
  industryCount: number;
  subIndustryCount: number;
  upIndustries: number;
  downIndustries: number;
  flatIndustries: number;
  avgChangePct: number;
  medianChangePct: number;
}

export interface IndustryForceGraphNode extends ForceNodeInput {
  childrenCount: number;
  children: IndustryForceGraphNode[];
}

export interface IndustryForceGraphData {
  tradeDate: string;
  generatedAt: string;
  minMembers: number;
  levelScheme: string;
  source: string;
  hierarchyUpdatedAt: string;
  universeSize: number;
  matchedCount: number;
  unmatchedCount: number;
  totalAmountYi: number;
  stats: IndustryForceGraphStats;
  industries: IndustryForceGraphNode[];
}

export interface IndustryForceGraphResponse {
  success: boolean;
  data?: IndustryForceGraphData | null;
  message?: string;
}

export type { ForceNodeInput, ForceQuote };

export const industryForceGraphApi = {
  /** 申万一级 / 二级行业势力图。`minMembers` 过滤成分股过少的二级行业（默认 3）。 */
  get: async (minMembers = 3, tradeDate?: string): Promise<IndustryForceGraphResponse> => {
    const { data } = await apiClient.get('/api/v1/market-review/industry-force-graph', {
      params: { min_members: minMembers, trade_date: tradeDate },
      silent: true,
    });
    return toCamelCase<IndustryForceGraphResponse>(data);
  },
};
