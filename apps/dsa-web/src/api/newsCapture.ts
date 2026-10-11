/**
 * 股票资讯速记 API（/api/v1/news-capture）。
 *
 * 数据行与截图都按登录用户隔离（per-user 库 + per-user 媒体目录），
 * 变更通过既有的 sync 事件推给同账号其他设备。
 */
import apiClient from './index';

const BASE = '/api/v1/news-capture';

/** 抓取到的网页原始结构化数据 */
export interface NewsCaptureStructured {
  url?: string;
  requested_url?: string;
  title?: string;
  description?: string;
  site_name?: string;
  canonical?: string;
  published_time?: string;
  snippet?: string;
  fetched_at?: string;
}

/** 从资讯文字里识别出的关联个股 */
export interface NewsCaptureStock {
  code: string;
  name: string;
  /** cn / hk / us */
  market?: string;
}

/** 单条资讯记录 */
export interface NewsCaptureItem {
  id: number;
  title: string;
  url: string;
  source: string;
  note: string;
  tags: string;
  structured: NewsCaptureStructured | null;
  /** 从文字里识别出的关联个股（代码 + 就近名称 + 市场） */
  stocks?: NewsCaptureStock[];
  ocr_text: string;
  /** tesseract（本地离线）/ vision（视觉模型）/ 空 */
  ocr_engine?: string;
  /** ok / empty / unavailable / failed / none */
  ocr_status: string;
  has_image: boolean;
  image_mime: string;
  image_width: number;
  image_height: number;
  image_bytes: number;
  thumb_bytes: number;
  original_bytes: number;
  captured_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  /** 仅上传截图接口返回：压缩收益 */
  storage?: {
    original_bytes: number;
    image_bytes: number;
    thumb_bytes: number;
    ratio: number | null;
    saved_bytes: number;
    mime: string;
  };
}

const unwrap = <T,>(payload: unknown): T => (payload as { data?: T }).data as T;

export const newsCaptureApi = {
  list: async (params: { limit?: number; keyword?: string } = {}): Promise<NewsCaptureItem[]> => {
    const response = await apiClient.get<unknown>(BASE, { params, silent: true });
    return unwrap<{ items: NewsCaptureItem[] }>(response)?.items ?? [];
  },

  create: async (body: {
    title?: string;
    url?: string;
    source?: string;
    note?: string;
    tags?: string;
    structured?: NewsCaptureStructured | null;
  }): Promise<NewsCaptureItem> => {
    const response = await apiClient.post<unknown>(BASE, body);
    return unwrap<{ item: NewsCaptureItem }>(response).item;
  },

  fetchPage: async (url: string): Promise<NewsCaptureStructured> => {
    const response = await apiClient.post<unknown>(`${BASE}/fetch`, { url });
    return unwrap<{ structured: NewsCaptureStructured }>(response).structured;
  },

  update: async (
    id: number,
    body: { title?: string; note?: string; tags?: string },
  ): Promise<NewsCaptureItem> => {
    const response = await apiClient.patch<unknown>(`${BASE}/${id}`, body);
    return unwrap<{ item: NewsCaptureItem }>(response).item;
  },

  remove: async (id: number): Promise<void> => {
    await apiClient.delete(`${BASE}/${id}`);
  },

  clear: async (): Promise<number> => {
    const response = await apiClient.delete<unknown>(BASE);
    return unwrap<{ deleted: number }>(response).deleted ?? 0;
  },

  uploadScreenshot: async (id: number, blob: Blob, runOcr = true): Promise<NewsCaptureItem> => {
    const form = new FormData();
    const extension = (blob.type || 'image/webp').includes('png') ? 'png' : 'webp';
    form.append('file', blob, `screenshot.${extension}`);
    const response = await apiClient.post<unknown>(`${BASE}/${id}/screenshot`, form, {
      params: { run_ocr: runOcr },
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return unwrap<{ item: NewsCaptureItem }>(response).item;
  },

  rerunOcr: async (id: number): Promise<{ success: boolean; ocr_status: string; ocr_text?: string }> => {
    const response = await apiClient.post<unknown>(`${BASE}/${id}/ocr`, {});
    return (response as { data?: { success: boolean; ocr_status: string; ocr_text?: string } }).data
      ?? { success: false, ocr_status: 'unknown' };
  },

  extractStocks: async (id: number): Promise<NewsCaptureStock[]> => {
    const response = await apiClient.post<unknown>(`${BASE}/${id}/stocks/extract`, {});
    return unwrap<{ stocks: NewsCaptureStock[] }>(response)?.stocks ?? [];
  },

  imageUrl: (id: number, thumb = false): string =>
    `${BASE}/${id}/image${thumb ? '?thumb=true' : ''}`,
};
