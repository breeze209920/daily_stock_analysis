import apiClient from './index';

export type ValueRating = 'high' | 'medium' | 'low';
export type ValueDecision = 'buy' | 'hold' | 'avoid' | null;

export interface ValueAssessment {
  code: string;
  name: string;
  trade_date?: string;
  session?: 'open' | 'close';
  session_label?: string;
  score?: number | null;
  rating?: ValueRating | null;
  rating_label?: string | null;
  decision?: ValueDecision;
  decision_label?: string | null;
  data_status?: 'ok' | 'insufficient' | 'pending';
  price?: number;
  change_pct?: number;
  factors?: {
    trend: number;
    momentum: number;
    position: number;
    volume: number;
    market: number;
  };
  ma5?: number;
  ma10?: number;
  ma20?: number;
  ma60?: number;
  rsi?: number;
  ret20?: number;
  support_price?: number;
  resistance_price?: number;
  stop_price?: number;
  hold_signal?: string;
  sell_signal?: string;
  prev_rating?: ValueRating | null;
  changed?: boolean;
  change_direction?: 'upgrade' | 'downgrade' | null;
  assessed_at?: string;
  stale?: boolean;
  market_score?: number;
}

export interface ValueAssessmentsResponse {
  items: ValueAssessment[];
  last_updated_at?: string | null;
  session?: 'open' | 'close' | null;
  is_running?: boolean;
  progress?: { done: number; total: number; session: string } | null;
}

export interface AssessmentProgress {
  is_running: boolean;
  progress?: { done: number; total: number; session: string } | null;
}

export const valueAssessmentApi = {
  /** 获取个股栏股票的最新价値评估（未评估的返回 pending 占位） */
  getValueAssessments: async (codes: string[]): Promise<ValueAssessmentsResponse> => {
    const response = await apiClient.get<ValueAssessmentsResponse>('/api/v1/stocks/value-assessments', {
      params: { codes: codes.join(',') },
      // 个股栏 60s 轮询：失败静默，保留上一次评估结果
      silent: true,
    });
    return response.data;
  },

  /** 触发后台批量评估（异步执行，稍后轮询最新结果）
   * @param codes 要评估的个股栏股票代码列表，为空时自动从数据库取全部收藏股
   * @param force true 时强制重评（即使正在运行也覆盖）
   */
  refreshValueAssessments: async (
    codes?: string[],
    force = true,
  ): Promise<{ status: string; force?: boolean }> => {
    const response = await apiClient.post('/api/v1/stocks/value-assessments/refresh', {
      codes: codes && codes.length ? codes : undefined,
      force,
    });
    return response.data;
  },

  /** 评估实时进度（手动刺激后轮询用） */
  getAssessmentProgress: async (): Promise<AssessmentProgress> => {
    const response = await apiClient.get<AssessmentProgress>(
      '/api/v1/stocks/value-assessments/progress',
      { silent: true },
    );
    return response.data;
  },

  /** 单只评估历史（评级迁移趋势） */
  getValueAssessmentHistory: async (code: string, days = 10): Promise<{ items: ValueAssessment[] }> => {
    const response = await apiClient.get('/api/v1/stocks/value-assessments/history', {
      params: { code, days },
    });
    return response.data;
  },
};
