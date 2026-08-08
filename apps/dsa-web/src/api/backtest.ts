import apiClient from './index';
import { toCamelCase } from './utils';
import type {
  AsyncBacktestSubmitRequest,
  AsyncBacktestSubmitResponse,
  AsyncBacktestStatusResponse,
} from '../types/backtest';

// ============ API ============

export const backtestApi = {
  /**
   * 提交异步量化回测任务
   */
  submitAsyncBacktest: async (params: AsyncBacktestSubmitRequest): Promise<AsyncBacktestSubmitResponse> => {
    // 后端接收的字段名是 snake_case
    const requestData = {
      strategy_name: params.strategyName,
      code: params.code,
      start_date: params.startDate,
      end_date: params.endDate,
      params: params.params,
    };
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/backtest/submit',
      requestData,
    );
    return toCamelCase<AsyncBacktestSubmitResponse>(response.data);
  },

  /**
   * 获取异步量化回测任务状态
   */
  getBacktestTaskStatus: async (taskId: string): Promise<AsyncBacktestStatusResponse> => {
    const response = await apiClient.get<AsyncBacktestStatusResponse>(
      `/api/v1/backtest/status/${taskId}`,
      // 1.5s 状态轮询为后台行为，失败由面板内提示，不弹全局网络弹窗
      { silent: true },
    );
    // 这里 result 可能是原样的，取决于后端的返回。我们直接返回 response.data 即可。
    return response.data;
  }
};
