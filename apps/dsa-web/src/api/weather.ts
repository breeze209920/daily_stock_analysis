import apiClient from './index';

export interface MarketWeather {
  status: 'sunny' | 'cloudy' | 'rain' | 'storm';
  description: string;
  temperature: number;
  factors: {
    up_down_ratio: number;
    net_inflow: string;
  };
}

export const weatherApi = {
  getCurrentWeather: async (): Promise<MarketWeather> => {
    const { data } = await apiClient.get('/api/v1/weather/current');
    return data;
  },
};
