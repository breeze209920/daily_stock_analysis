/**
 * 每日强度前5「临时待确认持仓」API（/api/v1/temp-holdings）。
 *
 * - GET 当日候选：后端自动跨日失效未确认项 + 按交易日幂等生成当日强度前5；
 * - 确认仅「标记」金额/股数，不下单、不接账户；
 * - 数据落在登录用户的 per-user 库，按账号隔离、跨设备同步。
 */
import apiClient from './index';

const BASE = '/api/v1/temp-holdings';

/** 候选状态（与后端 temp_holdings.STATUS_* 一致） */
export type TempCandidateStatus = 'pending' | 'confirmed' | 'expired' | 'ignored';

export interface TempCandidate {
  id: number;
  tradeDate: string;
  targetDate: string;
  code: string;
  name: string;
  rank: number;
  compositeScore: number | null;
  lowToClosePct: number | null;
  recentAccuratePct: number | null;
  recentVerified: number | null;
  accuracyLabel: string;
  /** 选股决策字段：预测四价（与强度榜同口径） */
  predOpen: number | null;
  predHigh: number | null;
  predLow: number | null;
  predClose: number | null;
  /** 预期收盘涨幅 % */
  expectedPct: number | null;
  /** 低点挂单成交概率 0~1 */
  fillProb: number | null;
  /** 上涨概率 0~100 */
  probUp: number | null;
  /** 预测振幅 % */
  amplitudePct: number | null;
  /** 预测波动带 */
  rangeLow: number | null;
  rangeHigh: number | null;
  /** 低→收调整后可捕获空间 % */
  lowToCloseAdjPct: number | null;
  /** 预测来源档 */
  engineTier: string;
  status: TempCandidateStatus;
  amount: number | null;
  quantity: number | null;
  confirmedAt: string | null;
  note: string;
  /** 真实持仓联动：对应 portfolio trade event id（撤销时精确删除） */
  realTradeId: number | null;
  realAccountId: number | null;
  /** none=未联动 / linked=已登记真实持仓 / failed=联动失败仅标记 */
  realLinkStatus: 'none' | 'linked' | 'failed';
}

export interface TodayCandidates {
  tradeDate: string;
  items: TempCandidate[];
  generated: number;
  expired: number;
  error: string | null;
  errorCode: string | null;
}

const unwrap = <T,>(payload: unknown): T => (payload as { data?: T }).data as T;

export const tempHoldingsApi = {
  /** 当日候选（GET 即触发后端 ensure_today：失效 + 生成） */
  today: async (): Promise<TodayCandidates> => {
    const response = await apiClient.get<unknown>(BASE, { silent: true });
    return unwrap<TodayCandidates>(response);
  },

  /** 已确认持仓（跨日保留） */
  confirmed: async (limit = 100): Promise<TempCandidate[]> => {
    const response = await apiClient.get<unknown>(`${BASE}/confirmed`, {
      params: { limit },
      silent: true,
    });
    return unwrap<{ items: TempCandidate[] }>(response)?.items ?? [];
  },

  /** 失效/忽略历史 */
  history: async (limit = 50): Promise<TempCandidate[]> => {
    const response = await apiClient.get<unknown>(`${BASE}/history`, {
      params: { limit },
      silent: true,
    });
    return unwrap<{ items: TempCandidate[] }>(response)?.items ?? [];
  },

  confirm: async (code: string, amount: number, quantity: number): Promise<TempCandidate> => {
    const response = await apiClient.post<unknown>(`${BASE}/${encodeURIComponent(code)}/confirm`, {
      amount,
      quantity,
    });
    return unwrap<{ item: TempCandidate }>(response).item;
  },

  /** 按代码取候选详情（个股中控详情页用） */
  getByCode: async (code: string): Promise<TempCandidate> => {
    const response = await apiClient.get<unknown>(`${BASE}/candidate/${encodeURIComponent(code)}`, {
      silent: true,
    });
    return unwrap<{ item: TempCandidate }>(response).item;
  },

  undo: async (code: string): Promise<TempCandidate> => {
    const response = await apiClient.post<unknown>(`${BASE}/${encodeURIComponent(code)}/undo`);
    return unwrap<{ item: TempCandidate }>(response).item;
  },

  ignore: async (code: string): Promise<TempCandidate> => {
    const response = await apiClient.post<unknown>(`${BASE}/${encodeURIComponent(code)}/ignore`);
    return unwrap<{ item: TempCandidate }>(response).item;
  },
};
