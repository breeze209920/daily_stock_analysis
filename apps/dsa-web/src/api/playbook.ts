import api from './index';

export interface A50Quote {
  symbol: string;
  name: string;
  price: number;
  change_pct: number;
  change_val: number;
  high?: number;
  low?: number;
  open?: number;
  prev_close?: number;
  updated_at: string;
  source: string;
}

export interface TransmissionChannel {
  channel_id: string;
  name: string;
  icon: string;
  score: number;
  direction: 'up' | 'down' | 'flat';
  intensity: string;
  external_sources: Array<{ name: string; code: string; change_pct: number }>;
  ashare_targets: string[];
  transmission_logic: string;
}

export interface StrategyTimelineItem {
  time_window: string;
  phase_name: string;
  focus: string;
  rule: string;
  action: string;
}

export interface CallAuctionEval {
  date: string;
  evaluated_at: string;
  phase: string;
  authenticity_score: number;
  authenticity_type: 'true_breakout' | 'bull_trap' | 'moderate_real' | 'neutral_oscillation';
  authenticity_label: string;
  confidence_level: string;
  assessment: string;
  action_advice: string;
  data_sources: {
    a50: {
      price: number;
      change_pct: number;
      source: string;
    };
    northbound: {
      net_flow_w: number;
      net_flow_str: string;
      intensity: string;
    };
    leaders_auction: {
      tech_avg_pct: number;
      weight_avg_pct: number;
      tech_count: number;
      weight_count: number;
    };
  };
}

export interface ChasingRiskStock {
  code: string;
  name: string;
  sector: string;
  open_pct: number;
  current_pct: number;
  fall_from_open: number;
  risk_reason: string;
  risk_level: string;
}

export interface OpeningMomentumEval {
  date: string;
  evaluated_at: string;
  phase: string;
  overall_intake_score: number;
  intake_status: string;
  intake_label: string;
  tech_health_pct: number;
  weight_health_pct: number;
  chasing_risk_stocks_count: number;
  chasing_risk_stocks: ChasingRiskStock[];
  action_guideline: string;
  tech_leaders_snapshot?: Array<{ code: string; name: string; change_pct: number; amount_w: number }>;
  weight_leaders_snapshot?: Array<{ code: string; name: string; change_pct: number; amount_w: number }>;
}

export interface IntradayDefenseEval {
  date: string;
  monitored_at: string;
  is_defense_triggered: boolean;
  defense_level: string;
  defense_title: string;
  defense_advice: string;
  min_cash_ratio: number;
  broken_indices_count: number;
  broken_indices: Array<{ code: string; name: string; price: number; vwap: number; fall_from_high_pct: number }>;
  broken_stocks_count: number;
  broken_stocks: Array<{ code: string; name: string; price: number; vwap: number; alert: string }>;
}

export interface PlaybookData {
  date: string;
  generated_at: string;
  phase: string;
  global_score: number;
  risk_posture: string;
  posture_label: string;
  a50_quote: A50Quote;
  combined_sentiment: number;
  market_tone: string;
  tone_label: string;
  suggested_position: string;
  min_cash_ratio: number;
  open_action: string;
  transmission_channels: TransmissionChannel[];
  strategy_timeline: StrategyTimelineItem[];
  call_auction_eval?: CallAuctionEval;
  opening_15m_momentum?: OpeningMomentumEval;
  intraday_defense?: IntradayDefenseEval;
  last_updated_at?: string;
}

export interface PlaybookHistoryItem {
  date: string;
  generated_at: string;
  market_tone: string;
  tone_label: string;
  authenticity_score?: number;
  authenticity_label?: string;
  is_defense_triggered?: boolean;
}

export const playbookApi = {
  /** 获取今日作战指引 */
  getToday: async (): Promise<PlaybookData> => {
    const res = await api.get('/api/v1/playbook/today');
    return res.data?.data || res.data;
  },

  /** 获取指定日期作战指引 */
  getByDate: async (dateStr: string): Promise<PlaybookData> => {
    const res = await api.get(`/api/v1/playbook/date/${dateStr}`);
    return res.data?.data || res.data;
  },

  /** 获取历史作战指引列表 */
  getHistory: async (limit = 15): Promise<PlaybookHistoryItem[]> => {
    const res = await api.get(`/api/v1/playbook/history?limit=${limit}`);
    return res.data?.data || res.data;
  },

  /** 手动触发/重跑分析 */
  runPhase: async (phase = 'all', sendNotification = false): Promise<any> => {
    const res = await api.post('/api/v1/playbook/run', { phase, send_notification: sendNotification });
    return res.data?.data || res.data;
  },
};
