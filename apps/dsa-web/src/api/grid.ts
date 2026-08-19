import apiClient from './index';

/** 与后端 generate_grid_strategy 实际返回字段一一对应 */
export interface GridLevel {
    level: number;
    buy_price: number;
    sell_price: number;       // 后端字段名： sell_price（不是 sell_target）
    shares_to_buy: number;    // 后端字段名： shares_to_buy（不是 buy_shares）
    drop_from_current: string; // 如 "-2.1%"
}

export interface GridPlan {
    stock_code: string;
    current_price: number;
    atr_value: number;
    grid_step_pct: string;    // 字符串，如 "2.05%"
    grid_levels: GridLevel[]; // 后端使用 grid_levels，不是 levels
    suggestion: string;
}

export interface UnwindingAdvice {
    status: string;
    stock_code: string;
    cost_price: number;
    current_price: number;
    loss_pct: string;
    unwinding_plan: string;
    t0_shares_per_trade?: number;
    expected_daily_spread?: number;
    support_levels?: number[];
    unwinding_stages?: Array<{
        stage: number;
        trigger_price: number;
        drop_from_current: string;
        action: string;
        target_exit: number;
    }>;
    t0_monitoring_added?: boolean;
    risk_warning?: string;
    system_note?: string;
    advice?: string;
}

export const gridApi = {
    generateGrid: (stockCode: string, totalInvestment: number) =>
        apiClient.post<GridPlan>('/api/v1/grid/generate', {
            stock_code: stockCode,
            total_investment: totalInvestment
        }),

    generateUnwinding: (stockCode: string, costPrice: number, currentPrice: number, holdingShares: number) =>
        apiClient.post<UnwindingAdvice>('/api/v1/grid/unwinding', {
            stock_code: stockCode,
            cost_price: costPrice,
            current_price: currentPrice,
            holding_shares: holdingShares
        })
};
