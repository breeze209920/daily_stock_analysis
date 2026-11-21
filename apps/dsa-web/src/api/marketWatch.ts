import apiClient from './index';

export const marketWatchApi = {
  generateT0Signals: async () => {
    const res = await apiClient.post<{ message: string }>('/api/v1/market-watch/generate-t0-signals');
    return res.data;
  },
};
