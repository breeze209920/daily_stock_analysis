export interface CallAuctionEvaluation {
  stock_code: string;
  pattern_code: 'limit_up_auction' | 'steady_growth_auction' | 'washout_shakeout' | 'sell_dump_auction' | 'bull_trap_auction' | 'neutral_auction' | string;
  pattern_name: string;
  pattern_label: string;
  pattern_type: 'bullish' | 'bearish' | 'neutral' | string;
  auction_score: number; // -30.0 ~ +25.0
  entry_weight: number; // 0.0 ~ 1.0
  entry_recommendation: string;
  recommendation_label: string;
  is_risk_alert?: boolean;
  matched_volume: number;
  unmatched_buy_volume: number;
  unmatched_sell_volume: number;
  phase2_ratio: number;
  buy_pressure_ratio: number;
  auction_turnover_rate: number;
  reason: string;
  evaluated_at: string;
  data_source?: string;
  is_fallback?: boolean;
  is_live_auction?: boolean;
  data_warnings?: string[];
}

export interface BatchCallAuctionResponse {
  results: Record<string, CallAuctionEvaluation>;
}
