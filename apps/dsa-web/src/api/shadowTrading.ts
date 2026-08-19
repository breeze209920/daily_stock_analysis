import apiClient from './index';

export interface EquityCurveDataPoint {
  date: string;
  equity: number;
  floating_pnl: number;
  realized_pnl: number;
}

export interface ShadowTradingData {
  curve: EquityCurveDataPoint[];
  initial_capital: number;
}

export const shadowTradingApi = {
  getEquityCurve: async (): Promise<ShadowTradingData> => {
    const response = await apiClient.get('/api/v1/shadow-trading/equity_curve');
    return response.data;
  },
  triggerSync: async (): Promise<{ status: string; message: string }> => {
    const response = await apiClient.post('/api/v1/shadow-trading/sync');
    return response.data;
  },
};
