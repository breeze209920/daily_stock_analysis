import apiClient from './index';

export interface MarketWeather {
  status: 'sunny' | 'cloudy' | 'rain' | 'storm';
  description: string;
  temperature: number;
  factors: {
    up_down_ratio: number;
    net_inflow: string;
  };
  selected_stocks: Array<{
    code: string;
    name: string;
    price: number;
    change_pct: number;
    change_amount: number;
    type: 'top' | 'favorite';
  }>;
}

export const weatherApi = {
  getCurrentWeather: async (): Promise<MarketWeather> => {
    // 天气雷达被动刷新：失败静默，保留上一次数据
    const { data } = await apiClient.get('/api/v1/weather/current', { silent: true });
    return data;
  },
};
