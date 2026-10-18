/**
 * 行业资金流向（动态势力图）API。
 *
 * 口径：`net_flow_yi = amount_yi × change_pct / 100`（成交额 × 涨跌幅推导），
 * 不是逐笔主力资金；后端在 `method_note` 里也会原样带回，界面必须展示。
 */
import apiClient from './index';
import { toCamelCase } from './utils';
import type { ForceQuote } from '../utils/forceGraphLayout';

export type IndustryFlowPeriod = '1d' | '5d' | '20d';

export interface IndustryFlowNode {
  code: string;
  name: string;
  changePct: number;
  amountYi: number;
  memberCount: number;
  memberTotal: number;
  upCount: number;
  downCount: number;
  flatCount: number;
  leader?: ForceQuote | null;
  laggard?: ForceQuote | null;
  /** 资金动能（亿元）：成交额 × 涨跌幅 / 100 */
  netFlowYi: number;
  /** 0..1，按全行业最大绝对动能归一 */
  flowStrength: number;
  /** netFlowYi / amountYi */
  netFlowRatio: number;
  /** 上涨家数占比 0..1 */
  breadth: number;
  children?: IndustryFlowNode[];
}

export interface IndustryFlowLink {
  source: string;
  target: string;
  amountYi: number;
  /** 0..1，按最大一条流向归一 */
  strength: number;
}

export interface IndustryFlowMarket {
  netFlowYi: number;
  inflowYi: number;
  outflowYi: number;
  totalAmountYi: number;
  avgChangePct: number;
}

export interface IndustryFlowStats {
  industryCount: number;
  subIndustryCount: number;
  upIndustries: number;
  downIndustries: number;
  flatIndustries: number;
  avgChangePct: number;
  medianChangePct: number;
}

export interface IndustryFlowData {
  tradeDate: string;
  generatedAt: string;
  period: IndustryFlowPeriod;
  periodDays: number;
  minMembers: number;
  levelScheme: string;
  source: string;
  method: string;
  methodNote: string;
  market: IndustryFlowMarket;
  industries: IndustryFlowNode[];
  flows: IndustryFlowLink[];
  flowCoverage: number;
  shownInflowYi: number;
  stats: IndustryFlowStats;
  universeSize: number;
  matchedCount: number;
  unmatchedCount: number;
  totalAmountYi: number;
}

export interface IndustryFlowResponse {
  success: boolean;
  data?: IndustryFlowData | null;
  message?: string;
}

export const industryFlowApi = {
  get: async (period: IndustryFlowPeriod = '1d', minMembers = 3): Promise<IndustryFlowResponse> => {
    const { data } = await apiClient.get('/api/v1/market-review/industry-capital-flow', {
      params: { period, min_members: minMembers },
      silent: true,
    });
    return toCamelCase<IndustryFlowResponse>(data);
  },
};
