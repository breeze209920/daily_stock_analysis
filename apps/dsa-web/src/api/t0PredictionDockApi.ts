import apiClient from './index';

export interface DockPredictionItem {
  id: number;
  code: string;
  name: string;
  entry_signal: string; // e.g. "低吸买入 B", "高抛卖出 S", "放量突破"
  predicted_trend: 'UP' | 'DOWN' | 'NEUTRAL';
  win_probability: number; // e.g. 82.5
  price: number;
  buy_price?: number;
  volume?: number;
  target_price: number;
  stop_loss_price: number;
  today_pnl?: number;
  today_pnl_pct?: number;
  month_pnl?: number;
  month_pnl_pct?: number;
  is_locked_stock?: boolean;
  signal_reason: string;
  status: string;
  date: string;
}

export interface DockPredictionsResponse {
  items: DockPredictionItem[];
  today_total_pnl?: number;
  month_total_pnl?: number;
  updated_at: string;
}

export interface DockTradeSettlement {
  id: number;
  code: string;
  name: string;
  entry_date: string;
  entry_price: number;
  exit_date: string;
  exit_price: number;
  volume: number;
  realized_pnl: number;
  realized_pnl_pct: number;
  status: 'WIN' | 'LOSS' | 'OPEN';
}

export interface DockSettlementSummary {
  total_pnl: number;
  total_pnl_pct: number;
  win_rate: number;
  win_loss_ratio: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  avg_win: number;
  avg_loss: number;
  max_drawdown: number;
}

export interface DockSettlementResponse {
  summary: DockSettlementSummary;
  trades: DockTradeSettlement[];
}

export const t0PredictionDockApi = {
  getPredictions: async (): Promise<DockPredictionsResponse> => {
    const res = await apiClient.get('/api/v1/shadow-trading/dock/predictions');
    return res.data;
  },
  getSettlements: async (): Promise<DockSettlementResponse> => {
    const res = await apiClient.get('/api/v1/shadow-trading/dock/settlements');
    return res.data;
  },
  triggerSettle: async (): Promise<DockSettlementResponse> => {
    const res = await apiClient.post('/api/v1/shadow-trading/dock/settle');
    return res.data;
  },
  clearSettlements: async (): Promise<{ status: string }> => {
    const res = await apiClient.delete('/api/v1/shadow-trading/dock/settlements/all');
    return res.data;
  },
  deleteSettlement: async (id: number): Promise<{ status: string }> => {
    const res = await apiClient.delete(`/api/v1/shadow-trading/dock/settlements/${id}`);
    return res.data;
  },
  /** 按股票代码清理该代码全部预测行：DOCK 只展示最新一条，单删 id 会被同代码旧行「顶回来」。 */
  deletePredictionsByCode: async (
    code: string,
  ): Promise<{ status: string; deleted: number; message?: string }> => {
    const res = await apiClient.delete(
      `/api/v1/shadow-trading/dock/predictions/by-code/${encodeURIComponent(code)}`,
    );
    return res.data;
  },
  /** 一键清空 DOCK 全部卡片：active 持仓 + 全部预测行。 */
  clearAllItems: async (): Promise<{
    status: string;
    deleted_predictions: number;
    deleted_locked_stocks: number;
    message?: string;
  }> => {
    const res = await apiClient.delete('/api/v1/shadow-trading/dock/predictions/all');
    return res.data;
  },
};
