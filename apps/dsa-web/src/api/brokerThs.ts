import apiClient from './index';

export interface BrokerAccountInfo {
  total_asset: number;
  available_cash: number;
  market_value: number;
  total_profit: number;
}

export interface BrokerPosition {
  symbol: string;
  name: string;
  amount: number;
  available_amount: number;
  cost_price: number;
  current_price: number;
  market_value: number;
  floating_profit: number;
  floating_profit_rate: number;
}

export interface BrokerLoginResponse {
  success: boolean;
  message: string;
  token?: string;
}

export interface BrokerOrderRequest {
  security: string;
  price: number;
  amount: number;
  auto_trade?: boolean;
}

export interface BrokerRiskStatus {
  date: string;
  order_count: number;
  total_amount: number;
  daily_order_limit: number;
  daily_amount_limit: number;
  max_amount_per_order: number;
  cooldown_sec: number;
  allowed_stocks?: string[] | null;
}

export interface BrokerOrderResponse {
  success: boolean;
  message: string;
  order_id?: string | null;
  data?: Record<string, unknown> | null;
}

export interface BrokerEntrust {
  symbol: string;
  name: string;
  entrust_no: string;
  entrust_time: string;
  operation: string;
  price: number;
  amount: number;
  deal_amount: number;
  status: string;
}

export interface BrokerTrade {
  symbol: string;
  name: string;
  deal_no: string;
  deal_time: string;
  operation: string;
  price: number;
  amount: number;
  amount_money: number;
}

export const brokerThsApi = {
  login: async (): Promise<BrokerLoginResponse> => {
    const { data } = await apiClient.post<BrokerLoginResponse>('/api/v1/broker/ths/login', {
      broker_type: 'ths',
    });
    return data;
  },

  getAccount: async (): Promise<BrokerAccountInfo> => {
    const { data } = await apiClient.get<BrokerAccountInfo>('/api/v1/broker/ths/account', { silent: true });
    return data;
  },

  getPositions: async (): Promise<BrokerPosition[]> => {
    const { data } = await apiClient.get<BrokerPosition[]>('/api/v1/broker/ths/positions', { silent: true });
    return data;
  },

  getOrders: async (): Promise<BrokerEntrust[]> => {
    const { data } = await apiClient.get<BrokerEntrust[]>('/api/v1/broker/ths/orders', { silent: true });
    return data;
  },

  getTrades: async (): Promise<BrokerTrade[]> => {
    const { data } = await apiClient.get<BrokerTrade[]>('/api/v1/broker/ths/trades', { silent: true });
    return data;
  },

  buy: async (req: BrokerOrderRequest, autoTrade = false): Promise<BrokerOrderResponse> => {
    const { data } = await apiClient.post<BrokerOrderResponse>('/api/v1/broker/ths/buy', {
      ...req,
      auto_trade: autoTrade,
    });
    return data;
  },

  sell: async (req: BrokerOrderRequest, autoTrade = false): Promise<BrokerOrderResponse> => {
    const { data } = await apiClient.post<BrokerOrderResponse>('/api/v1/broker/ths/sell', {
      ...req,
      auto_trade: autoTrade,
    });
    return data;
  },

  getRisk: async (): Promise<BrokerRiskStatus> => {
    const { data } = await apiClient.get<BrokerRiskStatus>('/api/v1/broker/ths/risk', { silent: true });
    return data;
  },

  cancel: async (entrustNo: string): Promise<BrokerOrderResponse> => {
    const { data } = await apiClient.post<BrokerOrderResponse>('/api/v1/broker/ths/cancel', {
      entrust_no: entrustNo,
    });
    return data;
  },

  cancelAll: async (): Promise<BrokerOrderResponse> => {
    const { data } = await apiClient.post<BrokerOrderResponse>('/api/v1/broker/ths/cancel-all');
    return data;
  },

  sync: async (): Promise<{ success: boolean; message: string }> => {
    // 30s 心跳同步为后台行为，失败仅局部置灰健康状态，不弹全局网络弹窗
    const { data } = await apiClient.post<{ success: boolean; message: string }>('/api/v1/broker/ths/sync', undefined, { silent: true });
    return data;
  },
};
