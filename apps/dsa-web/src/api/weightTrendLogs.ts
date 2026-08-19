import apiClient from './index';
import type { WeightTrendLogsResponse } from '../types/weightTrendLogs';

export const weightTrendLogsApi = {
  /** 获取全链路权重评分趋势日志 */
  getLogs: async (params?: {
    stock_code?: string;
    dimension?: string;
    time_range?: 'today' | '3d' | '7d' | 'all' | string;
    only_alerts?: boolean;
    limit?: number;
  }): Promise<WeightTrendLogsResponse | null> => {
    try {
      const res = await apiClient.get<WeightTrendLogsResponse>('/api/v1/weight-trends/logs', {
        params: params || {},
      });
      return res.data;
    } catch {
      return null;
    }
  },
};
