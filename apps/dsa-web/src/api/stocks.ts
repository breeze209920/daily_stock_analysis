import apiClient from './index';

export type ExtractItem = {
  code?: string | null;
  name?: string | null;
  confidence: string;
};

export type ExtractFromImageResponse = {
  codes: string[];
  items?: ExtractItem[];
  rawText?: string;
};

export type StockQuote = {
  stock_code: string;
  stock_name?: string;
  current_price?: number;
  change?: number;
  change_percent?: number;
  open?: number;
  high?: number;
  low?: number;
  prev_close?: number;
  volume?: number;
  amount?: number;
  update_time?: string;
};

export type EngineSignalItem = {
  stock_code: string;
  available: boolean;
  score?: number | null;
  confidence?: number | null;
  bias?: string | null;
  action?: string | null;
  action_label?: string | null;
  reason?: string | null;
  /** 引擎计算时的收盘/最新价，用于选出最近支撑压力位 */
  price?: number | null;
  stop_loss?: number | null;
  target_price?: number | null;
  rr_ratio?: number | null;
  support_levels?: number[];
  resistance_levels?: number[];
  weekly_trend?: string | null;
  /** 中期（5 日口径）引擎评分：同一引擎叠加 5d 校准步进重算，无落地时与 score 一致 */
  medium_score?: number | null;
  medium_bias?: string | null;
  /** 中期生效的权重校准步进（5d 口径，candle_bias/weekly/macd2d） */
  medium_adjustments?: Record<string, number>;
  error?: string | null;
  updated_at?: string | null;
};

export type EngineSignalsResponse = {
  items: EngineSignalItem[];
  cached?: boolean;
  generated_at?: string;
};

export const stocksApi = {
  async getQuote(stockCode: string, options?: { signal?: AbortSignal }): Promise<StockQuote> {
    const response = await apiClient.get(`/api/v1/stocks/${stockCode}/quote`, {
      signal: options?.signal,
    });
    return response.data as StockQuote;
  },

  async getEngineSignals(codes: string[]): Promise<EngineSignalsResponse> {
    // 去重 + 分块（后端单次最多 50 只），供个股栏/选股结果批量调用
    const unique = [...new Set(codes.map((c) => c.trim()).filter(Boolean))];
    if (unique.length === 0) return { items: [], cached: false };
    const chunkSize = 50;
    const allItems: EngineSignalItem[] = [];
    for (let i = 0; i < unique.length; i += chunkSize) {
      const chunk = unique.slice(i, i + chunkSize);
      const response = await apiClient.get('/api/v1/stocks/engine-signals', {
        params: { codes: chunk.join(',') },
        timeout: 60_000,
        // 盯盘/做T卡片后台轮询：冷缓存首次计算较慢，失败由卡片局部降级展示，不弹全局网络弹窗
        silent: true,
      });
      const data = response.data as EngineSignalsResponse;
      if (Array.isArray(data.items)) allItems.push(...data.items);
    }
    return { items: allItems, cached: allItems.length === 0 ? false : undefined };
  },

  async extractFromImage(file: File): Promise<ExtractFromImageResponse> {
    const formData = new FormData();
    formData.append('file', file);

    const headers: { [key: string]: string | undefined } = { 'Content-Type': undefined };
    const response = await apiClient.post(
      '/api/v1/stocks/extract-from-image',
      formData,
      {
        headers,
        timeout: 60000, // Vision API can be slow; 60s
      },
    );

    const data = response.data as { codes?: string[]; items?: ExtractItem[]; raw_text?: string };
    return {
      codes: data.codes ?? [],
      items: data.items,
      rawText: data.raw_text,
    };
  },

  async parseImport(file?: File, text?: string): Promise<ExtractFromImageResponse> {
    if (file) {
      const formData = new FormData();
      formData.append('file', file);
      const headers: { [key: string]: string | undefined } = { 'Content-Type': undefined };
      const response = await apiClient.post('/api/v1/stocks/parse-import', formData, { headers });
      const data = response.data as { codes?: string[]; items?: ExtractItem[] };
      return { codes: data.codes ?? [], items: data.items };
    }
    if (text) {
      const response = await apiClient.post('/api/v1/stocks/parse-import', { text });
      const data = response.data as { codes?: string[]; items?: ExtractItem[] };
      return { codes: data.codes ?? [], items: data.items };
    }
    throw new Error('请提供文件或粘贴文本');
  },
};
