import apiClient from './index';
import { toCamelCase } from './utils';

export type YouziCategoryKey =
  | 'all'
  | 'hotMoney'
  | 'marketForce'
  | 'veteran'
  | 'privateFund'
  | 'consensus'
  | 'divergence';

export interface YouziSystemSignal {
  available: boolean;
  direction: string;
  score?: number | null;
  probability?: number | null;
  valueScore?: number | null;
  action: string;
  reason: string;
}

export interface YouziHolding {
  investor: string;
  period: string;
  style: string;
  change: string;
  sharesTenThousand: number;
  name: string;
}

export interface YouziOverviewItem {
  code: string;
  name: string;
  youzis: string[];
  youziCount: number;
  latestDate: string;
  firstDate: string;
  changeRate?: number | null;
  holdings: YouziHolding[];
  categories: string[];
  system: YouziSystemSignal;
  score: number;
  direction: string;
  capitalDirection: string;
  consensus: boolean;
  divergence: boolean;
  reason: string;
  tags: string[];
}

export interface YouziGroup {
  name: string;
  active: boolean;
  latestDate: string;
  totalCount: number;
  stockCount: number;
  recentStocks: Array<{ code?: string; name?: string; date?: string; side?: string }>;
}

export interface YouziSimuInvestor {
  name: string;
  period: string;
  count: number;
  style: string;
  note: string;
  stocks: Array<{ c?: string; n?: string; ch?: string; s?: number }>;
}

export interface YouziOverview {
  success: boolean;
  updateDate: string;
  updateTime: string;
  dataRange: string;
  totalLhbStocks: number;
  activeYouziCount: number;
  counts: Record<YouziCategoryKey, number>;
  items: Record<YouziCategoryKey, YouziOverviewItem[]>;
  groups: YouziGroup[];
  simuInvestors: YouziSimuInvestor[];
  error?: string;
}

export const youziApi = {
  overview: async (force = false): Promise<YouziOverview> => {
    const response = await apiClient.get('/api/v1/youzi/overview', {
      params: { force },
      silent: true,
    });
    return toCamelCase<YouziOverview>(response.data);
  },
  stock: async (code: string): Promise<{ success: boolean; code: string; item?: YouziOverviewItem; error?: string }> => {
    const response = await apiClient.get(`/api/v1/youzi/stocks/${encodeURIComponent(code)}`, {
      silent: true,
    });
    return toCamelCase(response.data);
  },
};
