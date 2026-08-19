import apiClient from './index';

export interface TrendForecastItem {
  stock_code: string;
  available: boolean;
  current_price?: number | null;
  predicted_change_pct_3d: number;
  optimistic_change_pct_3d?: number | null;
  pessimistic_change_pct_3d?: number | null;
  price_range_3d?: [number, number] | null;
  up_probability: number;
  forecast_trend: string;
  trade_mode?: string | null;
  trade_mode_cn?: string | null;
  divergence?: string | null;
  risk_reward_ratio?: number | null;
  volatility_daily_pct?: number | null;
  stop_loss_price?: number | null;
  reasons: string[];
  target_price_3d?: number | null;
  score?: number | null;
  action?: string | null;
  bias?: string | null;
  error?: string | null;
  updated_at?: string | null;
}

export interface TrendForecastsResponse {
  items: TrendForecastItem[];
  generated_at: string;
}

export interface DividendOpportunityItem {
  stock_code: string;
  stock_name?: string | null;
  has_dividend_opportunity: boolean;
  is_near_term_3d: boolean;
  dividend_type: string;
  dividend_amount_text: string;
  dividend_yield_pct: number;
  ttm_cash_per_share: number;
  harvest_condition: string;
  record_date?: string | null;
  ex_dividend_date?: string | null;
  plan_text?: string | null;
  updated_at?: string | null;
}

export interface DividendOpportunitiesResponse {
  items: DividendOpportunityItem[];
  generated_at: string;
}

export interface EngineEvaluationStatus {
  is_running: boolean;
  progress: {
    done?: number;
    total?: number;
    current_stock?: string;
  };
  started_at?: string | null;
  finished_at?: string | null;
  summary?: {
    total_evaluated?: number;
    high_value_count?: number;
    bullish_3d_count?: number;
    dividend_opportunity_count?: number;
    finished_at?: string;
  } | null;
}

export const stockForecastApi = {
  /** 批量获取未来 3 天上涨趋势与涨幅预测 */
  getTrendForecasts: async (codes: string[]): Promise<TrendForecastsResponse> => {
    const unique = [...new Set(codes.map((c) => c.trim()).filter(Boolean))];
    if (unique.length === 0) return { items: [], generated_at: '' };
    const chunkSize = 50;
    const allItems: TrendForecastItem[] = [];
    for (let i = 0; i < unique.length; i += chunkSize) {
      const chunk = unique.slice(i, i + chunkSize);
      const response = await apiClient.get<TrendForecastsResponse>(
        '/api/v1/stocks/trend-forecasts',
        {
          params: { codes: chunk.join(',') },
          silent: true,
          timeout: 45_000,
        },
      );
      if (Array.isArray(response.data?.items)) {
        allItems.push(...response.data.items);
      }
    }
    return { items: allItems, generated_at: new Date().toISOString() };
  },

  /** 批量获取个股分红红利机会与获取条件 */
  getDividendOpportunities: async (codes: string[]): Promise<DividendOpportunitiesResponse> => {
    const unique = [...new Set(codes.map((c) => c.trim()).filter(Boolean))];
    if (unique.length === 0) return { items: [], generated_at: '' };
    const chunkSize = 50;
    const allItems: DividendOpportunityItem[] = [];
    for (let i = 0; i < unique.length; i += chunkSize) {
      const chunk = unique.slice(i, i + chunkSize);
      const response = await apiClient.get<DividendOpportunitiesResponse>(
        '/api/v1/stocks/dividend-opportunities',
        {
          params: { codes: chunk.join(',') },
          silent: true,
          timeout: 45_000,
        },
      );
      if (Array.isArray(response.data?.items)) {
        allItems.push(...response.data.items);
      }
    }
    return { items: allItems, generated_at: new Date().toISOString() };
  },

  /** 一键启动高效并发个股智能评估 */
  startEngineEvaluation: async (
    codes?: string[],
    force = true,
  ): Promise<{ status: string; message?: string; total?: number }> => {
    const response = await apiClient.post('/api/v1/stocks/engine-evaluation/start', {
      codes: codes && codes.length ? codes : undefined,
      force,
    });
    return response.data;
  },

  /** 查询个股智能评估进度与结果 */
  getEngineEvaluationStatus: async (): Promise<EngineEvaluationStatus> => {
    const response = await apiClient.get<EngineEvaluationStatus>(
      '/api/v1/stocks/engine-evaluation/status',
      { silent: true },
    );
    return response.data;
  },
};
