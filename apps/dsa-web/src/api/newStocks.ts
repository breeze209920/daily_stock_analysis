import apiClient from './index';
import { toCamelCase } from './utils';
import type {
  ApiEnvelope,
  NewStockAlertsResponse,
  NewStockItem,
  NewStockListParams,
  NewStockListResponse,
  NewStockRefreshResult,
  NewStockReviewPayload,
  NewStockStats,
} from '../types/newStocks';

/** 新股识别与提醒相关接口封装（响应统一 camelCase，提醒类轮询走 silent） */
export const newStocksApi = {
  /** 拉取新股清单（支持状态筛选） */
  async list(params: NewStockListParams = {}): Promise<NewStockListResponse> {
    const response = await apiClient.get<Record<string, unknown>>('/api/v1/new-stocks/list', {
      params: {
        status: params.status ?? 'all',
        limit: params.limit ?? 100,
      },
    });
    return toCamelCase<ApiEnvelope<NewStockListResponse>>(response.data).data;
  },

  /** 获取单只新股详情 */
  async get(code: string): Promise<NewStockItem> {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/new-stocks/${encodeURIComponent(code)}`,
    );
    return toCamelCase<ApiEnvelope<NewStockItem>>(response.data).data;
  },

  /** 触发一次新股识别扫描 */
  async refresh(lookbackDays?: number): Promise<NewStockRefreshResult> {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/new-stocks/refresh',
      lookbackDays === undefined ? {} : { lookbackDays },
    );
    return toCamelCase<ApiEnvelope<NewStockRefreshResult>>(response.data).data;
  },

  /** 今日到期提醒（后台轮询，静默失败） */
  async alertsToday(): Promise<NewStockAlertsResponse> {
    const response = await apiClient.get<Record<string, unknown>>('/api/v1/new-stocks/alerts/today', {
      silent: true,
    });
    return toCamelCase<ApiEnvelope<NewStockAlertsResponse>>(response.data).data;
  },

  /** 识别准确率统计（静默失败） */
  async stats(): Promise<NewStockStats> {
    const response = await apiClient.get<Record<string, unknown>>('/api/v1/new-stocks/stats', {
      silent: true,
    });
    return toCamelCase<ApiEnvelope<NewStockStats>>(response.data).data;
  },

  /** 提交人工复核（通过 / 驳回 / 修正上市日） */
  async review(code: string, payload: NewStockReviewPayload): Promise<NewStockItem> {
    const response = await apiClient.post<Record<string, unknown>>(
      `/api/v1/new-stocks/${encodeURIComponent(code)}/review`,
      payload,
    );
    return toCamelCase<ApiEnvelope<NewStockItem>>(response.data).data;
  },
};
