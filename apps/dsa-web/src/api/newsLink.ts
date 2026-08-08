import apiClient from './index';

export interface NewsLinkFactor {
  category: 'macro' | 'policy' | 'industry';
  category_label: string;
  keyword: string;
}

export interface NewsLinkTopNews {
  title: string;
  source: string;
  url?: string;
  sentiment: 'positive' | 'negative' | 'neutral';
  factors?: NewsLinkFactor[];
}

export interface NewsLinkStock {
  code: string;
  name: string;
  impact: number;
  news_count: number;
  positive_count?: number;
  negative_count?: number;
  neutral_count?: number;
  top_news: NewsLinkTopNews[];
  factors?: NewsLinkFactor[];
  fused_score: number;
  stance: '偏多关注' | '偏空警惕' | '观望';
  explanation?: string;
}

export interface NewsLinkMeta {
  source?: string;
  lookback_hours: number;
  event_count: number;
  global_posture?: 'risk_on' | 'risk_off' | 'neutral' | 'unknown';
  global_score?: number | null;
  collected_at?: string;
}

export interface NewsLinkStocksResponse {
  success: boolean;
  data?: {
    stocks: NewsLinkStock[];
    meta: NewsLinkMeta;
  };
  message?: string;
}

export interface NewsLinkDetailNews {
  title: string;
  source: string;
  url?: string;
  sentiment: string;
  sentiment_score: number;
  factors: NewsLinkFactor[];
  publish_time?: string;
}

export interface NewsLinkStockSignal {
  code: string;
  news_count: number;
  news_impact: number;
  fused_score: number;
  stance: '偏多关注' | '偏空警惕' | '观望';
  explanation?: string;
  news: NewsLinkDetailNews[];
}

export interface NewsLinkSignalResponse {
  success: boolean;
  data?: NewsLinkStockSignal;
  message?: string;
}

export const newsLinkApi = {
  getLinkedStocks: async (params?: {
    lookback_hours?: number;
    min_abs_impact?: number;
    limit?: number;
  }): Promise<NewsLinkStocksResponse> => {
    const { data } = await apiClient.get('/api/v1/news-link/stocks', {
      params: {
        lookback_hours: params?.lookback_hours ?? 24,
        min_abs_impact: params?.min_abs_impact ?? 5,
        limit: params?.limit ?? 20,
      },
      silent: true,
    });
    return data;
  },

  getStockSignal: async (code: string, lookback_hours = 48): Promise<NewsLinkSignalResponse> => {
    const { data } = await apiClient.get(`/api/v1/news-link/stock/${encodeURIComponent(code)}`, {
      params: { lookback_hours },
      silent: true,
    });
    return data;
  },
};
