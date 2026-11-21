export interface WeightScoreItem {
  dimension_key: 'global_sentiment' | 'sector_momentum' | 'call_auction' | 'quant_technical' | 'order_flow_vwap' | 'composite_score' | string;
  dimension_name: string;
  icon: string;
  score: number;
  prev_score: number;
  delta_score: number;
  trend: 'up' | 'down' | 'flat' | string;
  weight_pct: number;
  reason: string;
}

export interface ActiveAlert {
  stock_code: string;
  stock_name: string;
  current_price: number;
  cost_price?: number | null;
  profit_pct?: number | null;
  alert_title: string;
  alert_message: string;
  action_advice: string;
  timestamp: string;
}

export interface WeightTrendLogEntry {
  log_id: string;
  stock_code: string;
  stock_name: string;
  timestamp: string;
  time_label: string;
  current_price: number;
  cost_price?: number | null;
  profit_pct?: number | null;
  is_holding: boolean;
  alert_type?: string | null;
  alert_title?: string | null;
  alert_message?: string | null;
  composite_score: number;
  composite_delta: number;
  dimension_scores: WeightScoreItem[];
  action_advice: string;
}

export interface WeightTrendLogsResponse {
  evaluated_at: string;
  time_range: string;
  total_count: number;
  active_alert?: ActiveAlert | null;
  logs: WeightTrendLogEntry[];
  trend_series: Array<{
    timestamp: string;
    time_label: string;
    stock_code: string;
    stock_name: string;
    composite_score: number;
    composite_delta: number;
    dimensions: Record<string, number>;
  }>;
  dimensions_meta: Record<string, { name: string; icon: string; weight: number }>;
}
