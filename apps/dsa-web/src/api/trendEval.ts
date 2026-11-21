// 模型可信度 API（趋势信号台账 + 分桶校准 + 再校准建议 + 融合预测验证）

import apiClient from './index';

export interface TrendEvalHorizonMetric {
  samples: number;
  directional: number;
  hit: number;
  hit_rate: number | null;
  avg_return: number | null;
}

export interface TrendEvalBucket {
  band: string;
  label: string;
  samples: number;
  up_rate: number | null;
}

export interface TrendEvalSignal {
  key: string;
  samples: number;
  directional: number;
  hit_rate_1d: number | null;
  delta_pp: number | null;
}

export interface TrendEvalAdvice {
  until: string;
  weeks: number;
  baseline_1d: number | null;
  buckets: TrendEvalBucket[];
  /** 80-100 强共振档摘要（监控阈值：不应低于 60-79 档 / 50% 中性线） */
  strong_bucket: TrendEvalBucket | null;
  advice: string[];
  top_signals: TrendEvalSignal[];
  weak_signals: TrendEvalSignal[];
  short_coverage: { short_samples: number; trend_directional: number; short_ratio: number | null };
  /** 滚动窗口权重微调（§5.9 长期路线图）：结构化短期/中期校准 + 统一口径文案 */
  weight_calibration: TrendEvalWeightCalibration;
  /** 情绪高潮(climax)降级有效性监控（v3.3 校准的持续验证） */
  climax_monitor: {
    healthy_rate_1d: number | null;
    climax_rate_1d: number | null;
    climax_share_2plus: number | null;
  };
  /** climax 阈值滚动再校准（强共振人群内逐旗标/ret3/%B 分段命中率） */
  climax_threshold: {
    base_rate_1d: number | null;
    strong_samples: number;
    flags: Record<
      string,
      {
        samples: number;
        directional: number;
        hit_rate_1d: number | null;
        delta_pp: number | null;
      }
    >;
    ret3_buckets: TrendEvalClimaxBucket[];
    pctb_buckets: TrendEvalClimaxBucket[];
    /** 当前生效阈值（env/构造器可调，来自台账样本记录） */
    current_ret3_threshold: number | null;
    current_pctb_threshold: number | null;
    /** 机器可读建议阈值（null=维持现状），可用 KLINE_CLIMAX_* 环境变量落地 */
    suggested_ret3_threshold: number | null;
    suggested_pctb_threshold: number | null;
  };
  weight_proposal: string[];
}

/** 权重校准单维度条目（短期 short_term 含 rate_1d/delta_pp，中期 medium_term 含 rate_5d/delta_pp） */
export interface TrendEvalWeightDim {
  samples: number;
  directional: number;
  rate_1d: number | null;
  rate_5d: number | null;
  delta_pp: number | null;
  proposed_delta: number;
  unstable: boolean;
  rationale: string;
}

export interface TrendEvalWeightSummary {
  proposed_total: number;
  proposal: Record<string, number>;
}

export interface TrendEvalWeightTerm {
  [dim: string]: TrendEvalWeightDim | TrendEvalWeightSummary;
  _summary: TrendEvalWeightSummary;
}

export interface TrendEvalWeightCalibration {
  window_days: number;
  until: string;
  start: string;
  baseline_1d: number | null;
  baseline_5d: number | null;
  directional_1d: number;
  directional_5d: number;
  short_term: TrendEvalWeightTerm;
  medium_term: TrendEvalWeightTerm;
  weight_proposal: string[];
}

export interface TrendEvalClimaxBucket {
  bucket: string;
  samples: number;
  directional: number;
  hit_rate_1d: number | null;
  delta_pp: number | null;
}

export interface PredVerifyMetric {
  samples: number;
  directional: number;
  hit_rate: number | null;
  avg_return: number | null;
}

export interface PredVerifyWeek {
  year: number;
  week: number;
  week_key: string;
  verified: number;
  short_term: PredVerifyMetric;
  medium_term: PredVerifyMetric;
}

export interface PredVerifySummary {
  until: string;
  weeks: number;
  weekly: PredVerifyWeek[];
  cumulative: {
    short_term: PredVerifyMetric;
    medium_term: PredVerifyMetric;
    by_direction?: {
      short_term?: Record<string, PredVerifyMetric | null>;
      medium_term?: Record<string, PredVerifyMetric | null>;
    };
  };
  verified: number;
  pending: number;
}

export interface TrendEvalSummary {
  weeks: number;
  trend_eval: TrendEvalAdvice;
  prediction_verification: PredVerifySummary;
}

export interface TrendEvalSummaryResponse {
  success: boolean;
  data?: TrendEvalSummary;
  message?: string;
}

export interface TrendEvalRunResponse {
  success: boolean;
  /** started | already_running */
  status: string;
  user_id?: number;
  started_at?: string;
  message?: string;
}

export interface TrendEvalRunStatusResponse {
  success: boolean;
  data: {
    running: boolean;
    started_at: string;
    finished_at: string;
    user_id: number | null;
    result: unknown;
    error: string | null;
  };
}

export const trendEvalApi = {
  getSummary: async (weeks = 4): Promise<TrendEvalSummaryResponse> => {
    const { data } = await apiClient.get('/api/v1/trend-eval/summary', {
      params: { weeks },
      silent: true,
    });
    return data;
  },
  /**
   * 手动触发一次台账回放（后台线程，接口立即返回）。
   * 股票池取自当前登录用户的平台自选；limit 可只跑前 N 只（控成本/调试）。
   */
  run: async (params?: { force?: boolean; limit?: number }): Promise<TrendEvalRunResponse> => {
    const { data } = await apiClient.post('/api/v1/trend-eval/run', null, { params });
    return data;
  },
  /** 查询上一轮手动触发的状态（running / 结果 / 错误） */
  runStatus: async (): Promise<TrendEvalRunStatusResponse> => {
    const { data } = await apiClient.get('/api/v1/trend-eval/run-status', { silent: true });
    return data;
  },
};
