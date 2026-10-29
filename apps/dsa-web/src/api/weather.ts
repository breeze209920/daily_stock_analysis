import apiClient from './index';

export interface GlobalWeatherDriver {
  name: string;
  code: string;
  change_pct: number;
}

export interface GlobalWeatherContext {
  global_score: number;
  risk_posture: 'risk_on' | 'neutral' | 'risk_off' | string;
  posture_label: string;
  drivers: GlobalWeatherDriver[];
  transmission_summary: string;
}

/** 公共池元信息：用于展示数据新鲜度与自动刷新说明（后端 disabled/旧版可能不返回） */
export interface MarketWeatherPoolMeta {
  hit: 'fresh' | 'stale' | 'refreshed' | 'stale_failed' | string;
  ttl_seconds: number;
  age_seconds: number | null;
  data_ts: string | null;
  updated_at: string | null;
  source: string | null;
  refreshed: boolean;
}

export interface MarketWeather {
  status: 'sunny' | 'cloudy' | 'rain' | 'storm' | 'disabled' | string;
  description: string;
  /** 0~100 盘面温度；停用或数据不足时可能为 null */
  temperature?: number | null;
  factors?: {
    up_down_ratio?: number | null;
    net_inflow?: string | null;
  } | null;
  global_context?: GlobalWeatherContext | null;
  selected_stocks: Array<{
    code: string;
    name: string;
    price: number;
    change_pct: number;
    change_amount: number;
    type: 'top' | 'favorite';
  }>;
  enabled?: boolean;
  pool?: MarketWeatherPoolMeta | null;
}

export interface NextDayForecastDimension {
  key: string;
  label: string;
  score: number | null;
  weight: number;
  contribution: number;
  status: 'ok' | 'partial' | 'missing' | string;
  source: string;
  as_of: string | null;
  evidence: string[];
}

export interface NextDayForecastIndex {
  symbol: string;
  name: string;
  close: number | null;
  change_pct: number | null;
  trend_label: string;
  signal_score: number | null;
  as_of: string | null;
}

/** 大盘天气·次日预报（GET /api/v1/weather/forecast） */
export interface NextDayForecast {
  schema_version: string;
  status: 'ok' | 'partial' | 'insufficient_data' | string;
  as_of: string;
  anchor_trade_date: string | null;
  target_trade_date: string | null;
  target_status: 'upcoming' | 'in_progress' | 'past' | 'unknown' | string;
  target_note: string;
  direction: {
    label: 'up' | 'sideways' | 'down' | 'unknown' | string;
    label_cn: string;
    composite_score: number | null;
    confidence: string;
    confidence_score: number;
    probabilities: { up: number | null; flat: number | null; down: number | null };
  };
  index: NextDayForecastIndex | null;
  volatility: {
    status: string;
    band_pct?: number | null;
    drift_pct?: number | null;
    pred_low_pct?: number | null;
    pred_high_pct?: number | null;
    pred_close_pct?: number | null;
    range_pct?: number | null;
    anchor_close?: number | null;
    points?: { pred_low: number; pred_close: number; pred_high: number } | null;
    amplitude_pct20?: number | null;
    sigma_market_pct?: number | null;
    volatility_regime?: string | null;
    method?: string;
    evidence: string[];
  };
  volume: {
    status: string;
    regime: string | null;
    ratio_3d_5d: number | null;
    recent_amount_yi: number | null;
    previous_amount_yi: number | null;
    expected_change_pct: number | null;
    evidence: string[];
  };
  capital_flow: { status: string; label: string; evidence: string[] };
  sentiment: { status: string; label: string; evidence: string[] };
  dimensions: NextDayForecastDimension[];
  data_support: {
    available_dimensions: number;
    total_dimensions: number;
    completeness: number;
    missing_dimensions: string[];
    missing_keys: string[];
    dimension_sources: Record<string, { source: string; as_of: string | null; status: string }>;
    notes: string[];
  };
  explain: { summary: string; reasons: string[]; risks: string[] };
  disclaimer: string;
}


export const weatherApi = {
  getCurrentWeather: async (): Promise<MarketWeather> => {
    // 天气雷达被动刷新：失败静默，保留上一次数据
    const { data } = await apiClient.get('/api/v1/weather/current', { silent: true });
    return data;
  },
  getNextDayForecast: async (refresh = false): Promise<NextDayForecast> => {
    const { data } = await apiClient.get(
      `/api/v1/weather/forecast${refresh ? '?refresh=true' : ''}`,
      { silent: true },
    );
    return data;
  },
};
