import apiClient from './index';

/** 清理整个系统缓存（天气 / 股票指数等后端内存缓存）。 */
export const systemApi = {
  clearCache: async (): Promise<void> => {
    await apiClient.post('/api/v1/system/cache/clear');
  },
};
