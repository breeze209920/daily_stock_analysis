import apiClient from './index';

export interface BaseResponse {
  success: boolean;
  error?: string;
}

export interface LockedStock {
  id: number;
  code: string;
  name: string;
  locked_at: string;
  lock_price: number;
  buy_price: number;
  volume: number;
  target_price?: number;
  stop_loss_price?: number;
  status: 'active' | 'unlocked';
  priority: string;
  value_level?: 'high' | 'medium' | 'low';
  is_today?: boolean;
  industry?: string;
  total_realized_pnl: number;
  total_fee: number;
  buy_fee: number;
  /** 平仓解锁结算明细（解锁接口返回） */
  settlement?: {
    settle_price: number;
    remaining_volume: number;
    remaining_pnl: number;
    settled_total: number;
  };
  created_at: string;
  updated_at: string;
}

export interface LockedStockReconciliation {
  id: number;
  locked_stock_id: number;
  record_date: string;
  close_price: number;
  daily_pct_chg: number;
  cumulative_pct_chg: number;
  market_value: number;
  pnl_value: number;
  created_at: string;
}

export interface LockedStockLog {
  id: number;
  locked_stock_id: number;
  action: string;
  details: string;
  created_at: string;
}

export interface LockStockRequest {
  code: string;
  name: string;
  lock_price: number;
  buy_price: number;
  volume: number;
  priority?: string;
  value_level?: 'high' | 'medium' | 'low';
  is_today?: boolean;
  industry?: string;
}

export interface UpdateStockRequest {
  buy_price: number;
  lock_price: number;
  volume: number;
  target_price?: number;
  stop_loss_price?: number;
}

export interface LockStockResponse extends BaseResponse {
  data?: LockedStock;
}

export interface GetLockedStocksResponse extends BaseResponse {
  data: LockedStock[];
}

export interface GetReconciliationsResponse extends BaseResponse {
  data: LockedStockReconciliation[];
}

export interface GetLogsResponse extends BaseResponse {
  data: LockedStockLog[];
}

export interface LockedStockTransaction {
  id: number;
  locked_stock_id: number;
  transaction_type: 'buy' | 'sell';
  trade_date: string;
  price: number;
  volume: number;
  fee: number;
  realized_pnl: number;
  notes?: string;
  created_at: string;
}

export interface AddTransactionRequest {
  transaction_type: 'buy' | 'sell';
  trade_date?: string;
  price: number;
  volume: number;
  fee?: number;
  notes?: string;
}

export interface GetTransactionsResponse extends BaseResponse {
  data: LockedStockTransaction[];
}

export interface AddTransactionResponse extends BaseResponse {
  data: LockedStockTransaction;
}

export const lockedStocksApi = {
  lockStock: (req: LockStockRequest) =>
    apiClient.post<LockStockResponse>('/api/v1/locked-stocks/lock', req).then(res => res.data),

  unlockStock: (id: number, settlePrice?: number) =>
    apiClient.post<LockStockResponse>(`/api/v1/locked-stocks/${id}/unlock`, { settle_price: settlePrice }).then(res => res.data),

  // 纯 DB 查询接口（实测 13~81ms），单独限时 8s，避免全局 90s 超时导致弹窗长时间转圈
  getLockedStocks: (status?: string, value_level?: string, is_today?: boolean) =>
    apiClient.get<GetLockedStocksResponse>('/api/v1/locked-stocks', {
      params: { status, value_level, is_today },
      timeout: 8000,
    }).then(res => res.data),

  getReconciliations: (id: number) =>
    apiClient.get<GetReconciliationsResponse>(`/api/v1/locked-stocks/${id}/reconciliations`).then(res => res.data),

  getLogs: (id: number) =>
    apiClient.get<GetLogsResponse>(`/api/v1/locked-stocks/${id}/logs`).then(res => res.data),

  runReconciliation: () =>
    apiClient.post<BaseResponse & { reconciled_count: number }>('/api/v1/locked-stocks/reconcile-all').then(res => res.data),

  updatePriority: (id: number, priority: string) =>
    apiClient.put<LockStockResponse>(`/api/v1/locked-stocks/${id}/priority`, { priority }).then(res => res.data),

  updateStock: (id: number, req: UpdateStockRequest) =>
    apiClient.put<LockStockResponse>(`/api/v1/locked-stocks/${id}`, req).then(res => res.data),

  updateThresholds: (code: string, custom_stop_pct?: number, custom_take_profit_pct?: number) =>
    apiClient.patch<LockStockResponse>(`/api/v1/locked-stocks/${code}/thresholds`, { custom_stop_pct, custom_take_profit_pct }).then(res => res.data),

  deleteStock: (id: number) =>
    apiClient.delete<BaseResponse>(`/api/v1/locked-stocks/${id}`).then(res => res.data),

  getExportUrl: () => {
    return `${apiClient.defaults.baseURL}/api/v1/locked-stocks/export`;
  },

  addTransaction: (id: number, req: AddTransactionRequest) =>
    apiClient.post<AddTransactionResponse>(`/api/v1/locked-stocks/${id}/transactions`, req).then(res => res.data),

  getTransactions: (id: number) =>
    apiClient.get<GetTransactionsResponse>(`/api/v1/locked-stocks/${id}/transactions`).then(res => res.data),
};
