import apiClient from './index';
import type { DragonCatchScreenResponse } from '../types/dragonCatch';

export const dragonCatchApi = {
  /** 获取当日精选 Top 3 擒龙首板龙头 */
  getTop3Dragons: async (): Promise<DragonCatchScreenResponse | null> => {
    try {
      const res = await apiClient.get<DragonCatchScreenResponse>('/api/v1/dragon-catch/top3');
      return res.data;
    } catch {
      return null;
    }
  },

  /** 自定义参数执行擒龙选股 */
  screenDragon: async (params?: {
    max_price?: number;
    max_circ_mv?: number;
    min_limit_count_6m?: number;
    max_hist_continuous_limit?: number;
    min_seal_ratio?: number;
  }): Promise<DragonCatchScreenResponse | null> => {
    try {
      const res = await apiClient.post<DragonCatchScreenResponse>('/api/v1/dragon-catch/screen', params || {});
      return res.data;
    } catch {
      return null;
    }
  },
};
