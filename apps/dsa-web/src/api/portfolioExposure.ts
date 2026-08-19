import apiClient from './index';

export interface TopHolding {
  code: string;
  name: string;
  value: number;
  sector: string;
}

export interface SectorExposure {
  [sector: string]: {
    value: number;
    percentage: number;
  };
}

export interface PortfolioExposureData {
  total_value: number;
  sector_exposure: SectorExposure;
  top_holdings: TopHolding[];
}

export const portfolioExposureApi = {
  getExposure: async (priorityFilter?: string): Promise<PortfolioExposureData> => {
    const params = priorityFilter ? { priority_filter: priorityFilter } : {};
    const response = await apiClient.get('/api/v1/portfolio-exposure/exposure', { params });
    return response.data;
  },
};
