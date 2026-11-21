import apiClient from './index';
import { toCamelCase } from './utils';

export interface IndustryHeatmapQuote {
  code: string;
  name: string;
  changePct: number;
}

export interface IndustryHeatmapItem {
  name: string;
  changePct: number;
  memberCount: number;
  upCount: number;
  downCount: number;
  flatCount: number;
  amountYi: number;
  leader?: IndustryHeatmapQuote | null;
  laggard?: IndustryHeatmapQuote | null;
}

export interface IndustryHeatmapStats {
  industryCount: number;
  upIndustries: number;
  downIndustries: number;
  flatIndustries: number;
  avgChangePct: number;
  medianChangePct: number;
}

export interface IndustryHeatmapData {
  tradeDate: string;
  generatedAt: string;
  minMembers: number;
  universeSize: number;
  matchedCount: number;
  unmatchedCount: number;
  industryTotal: number;
  totalAmountYi: number;
  stats: IndustryHeatmapStats;
  industries: IndustryHeatmapItem[];
  /** 请求带 ``code`` 时回传该股所属行业（证监会大类全称），供「行业板块」维度使用。 */
  stockIndustry?: { code: string; name: string; industry: string } | null;
}

export interface IndustryHeatmapResponse {
  success: boolean;
  data?: IndustryHeatmapData | null;
  message?: string;
}

export const industryHeatmapApi = {
  /**
   * 全行业分类热力图（行业等权涨跌幅）。
   * @param minMembers 成分股数下限，默认 3；传 1 表示不筛除小行业。
   * @param tradeDate 指定交易日（YYYY-MM-DD），缺省取仓库最新交易日。
   */
  get: async (minMembers = 3, tradeDate?: string, code?: string): Promise<IndustryHeatmapResponse> => {
    const { data } = await apiClient.get('/api/v1/market-review/industry-heatmap', {
      params: { min_members: minMembers, trade_date: tradeDate, ...(code ? { code } : {}) },
      silent: true,
    });
    return toCamelCase<IndustryHeatmapResponse>(data);
  },
};
