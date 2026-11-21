import apiClient from './index';

export interface PreMarketIndexItem {
  code: string;
  name: string;
  current?: number;
  change?: number;
  change_pct: number;
  prev_close?: number;
}

export interface PreMarketIndexGroup {
  region: string;
  label: string;
  weight: number;
  avg_change_pct: number;
  indices: PreMarketIndexItem[];
}

export interface PreMarketSectorBoard {
  name: string;
  standard_name?: string;
  style_name?: string;
  change_pct: number;
  expected_score: number;
  direction: 'up' | 'down' | 'flat';
  direction_label: string;
  bullish_composite_index?: number;
  bearish_composite_index?: number;
  composite_grade?: string;
  volume_ratio?: number;
  resonance_score?: number;
  drivers?: string[];
}

export interface PreMarketSectorGroup {
  key: 'industry' | 'concept' | 'region';
  label: string;
  top: PreMarketSectorBoard[];
  bottom: PreMarketSectorBoard[];
}

export interface PreMarketMacroItem {
  code: string;
  name: string;
  current: number;
  change: number;
  change_pct: number;
  prev_close: number;
}

export interface PreMarketMacro {
  items: PreMarketMacroItem[];
  collected_at?: string;
}

export interface PreMarketUsVolume {
  items: Record<string, { name: string; volume: number; prev_volume: number; ratio: number | null }>;
  collected_at?: string;
}

export interface PreMarketDataStatus {
  collected_at?: string;
  overall: 'ok' | 'partial';
  groups: { region: string; label: string; status: 'ok' | 'partial' | 'unavailable'; missing: string[] }[];
}

export interface PreMarketReportSection {
  heading: string;
  text: string;
}

export interface PreMarketReport {
  collected_at?: string;
  source?: string;
  market_assessment: {
    title: string;
    text: string;
    indicators: { code: string; label: string; current: string; change_pct: string; direction: 'up' | 'down' | 'flat' }[];
  };
  global_market: {
    title: string;
    sections: PreMarketReportSection[];
  };
  strategy: {
    title: string;
    allocation: { core: number; satellite: number; theme: number };
    text: string;
    profiles: { name: string; text: string }[];
  };
  risk_disclosure: {
    title: string;
    text: string;
    items: { name: string; monitor: string; plan: string }[];
  };
}

export interface TransmissionSourceItem {
  name: string;
  code: string;
  change_pct: number;
}

export interface TransmissionChannelItem {
  channel_id: 'tech_growth' | 'bluechip_foreign' | 'cyclical_commodity' | 'macro_sentiment' | string;
  name: string;
  icon: string;
  score: number;
  direction: 'up' | 'down' | 'flat';
  intensity: string;
  external_sources: TransmissionSourceItem[];
  ashare_targets: string[];
  transmission_logic: string;
}

export interface OpenForecastItem {
  bias: 'positive_open' | 'neutral_open' | 'negative_open' | string;
  bias_label: string;
  bias_badge: string;
  expected_open_pct: number;
  key_channel: string;
  risk_level: string;
  color_theme: 'bullish' | 'bearish' | 'neutral' | string;
  playbook_points: string[];
}

export interface PreMarketAnalysis {
  id: number;
  record_date: string;
  risk_posture: 'risk_on' | 'neutral' | 'risk_off';
  posture_label?: string;
  global_score: number;
  coverage: number;
  summary: string;
  cached?: boolean;
  index_groups: PreMarketIndexGroup[];
  sector_groups: PreMarketSectorGroup[];
  macro?: PreMarketMacro;
  us_volume?: PreMarketUsVolume;
  data_status?: PreMarketDataStatus;
  transmission_channels?: TransmissionChannelItem[];
  open_forecast?: OpenForecastItem;
  report?: PreMarketReport;
  created_at: string;
}

export interface PreMarketResponse {
  success: boolean;
  data?: PreMarketAnalysis | null;
  message?: string;
}

export const preMarketApi = {
  getLatest: async (): Promise<PreMarketResponse> => {
    const { data } = await apiClient.get('/api/v1/pre-market/latest', { silent: true });
    return data;
  },

  getHistory: async (limit = 7): Promise<PreMarketResponse & { data?: PreMarketAnalysis[] }> => {
    const { data } = await apiClient.get('/api/v1/pre-market/history', { params: { limit }, silent: true });
    return data;
  },

  runAnalysis: async (force = false): Promise<PreMarketResponse> => {
    const { data } = await apiClient.post('/api/v1/pre-market/run', { force });
    return data;
  },
};

// ---------------------------------------------------------------------------
// 开盘前综合研判（市场研判 + MARKET REVIEW + 大盘复盘 + 个股分析预测）
// ---------------------------------------------------------------------------

export interface MarketReviewIndexItem {
  code: string;
  name: string;
  close: number;
  change_pct: number;
  trend: string;
  trend_label: string;
  ma_alignment: string;
  ma5: number;
  ma10: number;
  ma20: number;
  ma60?: number;
  bias_ma5?: number;
  volume_ratio_5d?: number;
  volume_trend?: string;
  macd_dif: number;
  macd_dea: number;
  macd_bar: number;
  macd_status?: string;
  macd_signal?: string;
  rsi_6?: number;
  rsi_12?: number;
  rsi_24?: number;
  rsi_status?: string;
  rsi_signal?: string;
  support_levels: number[];
  resistance_levels: number[];
  signal_score: number;
  playbook_action?: string;
  kline?: {
    days: number;
    up_days: number;
    down_days: number;
    recent_changes: number[];
    range_high: number;
    range_low: number;
  };
  summary: string;
  /** 最近8周环比涨跌幅列表（后端聚合，供多周期视图使用，老数据为空数组） */
  week_changes?: number[];
  /** 最近3月环比涨跌幅列表（后端聚合，供多周期视图使用，老数据为空数组） */
  month_changes?: number[];
}

export interface MarketReviewStockForecast {
  code: string;
  name: string;
  close: number;
  tech_score: number;
  news_count: number;
  news_impact: number;
  value_rating?: string;
  value_rating_label?: string;
  short_term: { direction: '看多' | '看空' | '震荡'; score: number };
  medium_term: { direction: '看多' | '看空' | '震荡'; score: number };
  support_levels: number[];
  resistance_levels: number[];
  stop_loss: number | null;
  risk_factors: string[];
  explanation: string;
  technical?: Record<string, unknown>;
  news?: Record<string, unknown> | null;
}

export interface MarketReviewSectorRotation {
  label: string;
  top: { name: string; change_pct: number; direction: string }[];
  bottom: { name: string; change_pct: number; direction: string }[];
}

export interface MarketReviewReport {
  collected_at?: string;
  source?: string;
  market_assessment: {
    title: string;
    text: string;
    indicators: { code: string; label: string; current: string; change_pct: string; direction: string }[];
    sentiment?: {
      text: string;
      market_stats?: Record<string, number>;
      margin?: Record<string, number | string>;
      northbound?: Record<string, number | string> | null;
    };
  };
  market_review: {
    title: string;
    sections: PreMarketReportSection[];
  };
  index_review: {
    title: string;
    indices: MarketReviewIndexItem[];
    summary: string;
    sector_rotation: Record<string, MarketReviewSectorRotation>;
  };
  stock_section: {
    title: string;
    stocks: MarketReviewStockForecast[];
    summary: string;
    /** 个股池为空时是否降级为蓝筹技术面初筛（未含 AI 资讯/价值评级） */
    degraded?: boolean;
  };
  strategy: {
    title: string;
    position: string;
    allocation: { core: number; satellite: number; theme: number };
    focus: string;
    text: string;
    risk_control: string[];
  };
  risk_disclosure: {
    title: string;
    text: string;
    items: { name: string; monitor: string; plan: string }[];
  };
}

export interface MarketReviewAnalysis {
  id: number;
  record_date: string;
  risk_posture: 'risk_on' | 'neutral' | 'risk_off';
  global_score: number;
  cached?: boolean;
  report: MarketReviewReport;
  data_status?: {
    collected_at?: string;
    overall: 'ok' | 'partial' | 'unavailable';
    missing: string[];
  };
  collected_at: string;
  created_at: string;
}

export interface MarketReviewResponse {
  success: boolean;
  data?: MarketReviewAnalysis | null;
  message?: string;
}

export const marketReviewApi = {
  getLatest: async (): Promise<MarketReviewResponse> => {
    const { data } = await apiClient.get('/api/v1/market-review/latest', { silent: true });
    return data;
  },

  getHistory: async (limit = 7): Promise<MarketReviewResponse & { data?: MarketReviewAnalysis[] }> => {
    const { data } = await apiClient.get('/api/v1/market-review/history', { params: { limit }, silent: true });
    return data;
  },

  runAnalysis: async (force = false): Promise<MarketReviewResponse> => {
    const { data } = await apiClient.post('/api/v1/market-review/run', { force });
    return data;
  },
};
