/**
 * 量化模拟交易 API（/api/v1/sim）
 *
 * 约定：请求体用后端要求的 snake_case，响应经 toCamelCase 转为 camelCase。
 */
import apiClient from './index';
import { toCamelCase } from './utils';
import type {
  SimAccount,
  SimAnalysis,
  SimAutoConfig,
  SimAutoEnabledAllResult,
  SimAutoLog,
  SimAutoStatus,
  SimBacktest,
  SimEquityCurve,
  SimFollowPayload,
  SimFollowPlanItem,
  SimInitAllResult,
  SimIntervention,
  SimInterventionReport,
  SimLedgerEntry,
  SimOrder,
  SimPerformance,
  SimPosition,
  SimStrategy,
  SimStrategyCatalogItem,
  SimStrategySignal,
  SimStrategyTuneResult,
  SimT0Overview,
  SimTrade,
} from '../types/sim';

const BASE = '/api/v1/sim';

// 跟随清单/跟随要现算整条预测链路（量化快照 → 隔日预测精排 → 买点时机），
// 冷缓存时远超默认 90s；单独放宽超时。清单随页签自动加载，静默到面板内提示。
const SIM_FOLLOW_TIMEOUT_MS = 180_000;

/** 下单前校验与委托类型推荐（后端 order_advisor 输出，camelCase 化后） */
export interface SimOrderAdvice {
  ok: boolean;
  errors: string[];
  warnings: string[];
  recommendedOrderType: 'market' | 'limit' | string;
  recommendedQuantity: number | null;
  reasons: string[];
  estimatedNotional: number;
  estimatedFee: number;
  referencePrice: number | null;
  limitBand: {
    limitRate?: number;
    upper?: number | null;
    lower?: number | null;
    basis?: string;
  };
  checks: Record<string, unknown>;
  marketAvailable: boolean;
  holdingQuantity: number;
  availableCash: number;
  cashFrozen?: number;
}

/** 单侧（人工/自动）执行质量指标块 */
export interface SimExecutionSourceBlock {
  orders: number;
  status: {
    counts: Record<string, number>;
    filled: number;
    cancelled: number;
    rejected: number;
    pending: number;
    fillRate: number | null;
    cancelRate: number | null;
    rejectRate: number | null;
  };
  latency: {
    n: number;
    missing: number;
    meanSeconds: number | null;
    medianSeconds: number | null;
    p90Seconds: number | null;
  };
  slippage: {
    n: number;
    missing: number;
    meanBp: number | null;
    medianBp: number | null;
    meanAbsBp: number | null;
    medianAbsBp: number | null;
    p90AbsBp: number | null;
  };
  cost: {
    notional: number;
    fee: number;
    feeBp: number | null;
    realizedPnl: number;
    win: number;
    loss: number;
  };
  bySideType: Record<
    string,
    {
      orders: number;
      fillRate: number | null;
      medianLatencySeconds: number | null;
      medianAbsSlippageBp: number | null;
    }
  >;
}

/** 人工 vs 自动 执行质量对比（后端 execution_analytics 输出） */
export interface SimExecutionComparison {
  totalOrders: number;
  sources: { manual: SimExecutionSourceBlock; auto: SimExecutionSourceBlock };
  rejections: Record<string, Array<{ message: string; count: number }>>;
  daily: Record<
    string,
    Array<{
      date: string;
      orders: number;
      fillRate: number | null;
      medianAbsSlippageBp: number | null;
      medianLatencySeconds: number | null;
    }>
  >;
  sharedSymbols: Array<{
    symbol: string;
    name: string;
    manualOrders: number;
    autoOrders: number;
    manualMedianAbsBp: number | null;
    autoMedianAbsBp: number | null;
    manualFillRate: number | null;
    autoFillRate: number | null;
  }>;
  trailIntegrity: Record<string, number>;
  verdict: {
    overall: string;
    overallLabel: string;
    score: { manual: number; auto: number; tie: number };
    notes: string[];
  };
  method: string;
  trades: Record<string, { trades: number; notional: number; fee: number }>;
  accountId: number;
  windowDays: number;
  sampledOrders: number;
}

export const simApi = {
  // ---- 账户 / 资金 ----
  /** 取当前登录账号的模拟账户（后端按其账号自动开通，无需手动新建） */
  async getAccount(): Promise<SimAccount> {
    const res = await apiClient.get<Record<string, unknown>>(`${BASE}/account`);
    return toCamelCase<SimAccount>(res.data);
  },

  async deposit(accountId: number, amount: number, note = ''): Promise<SimAccount> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/deposit`,
      { amount, note },
    );
    return toCamelCase<SimAccount>(res.data);
  },

  async withdraw(accountId: number, amount: number, note = ''): Promise<SimAccount> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/withdraw`,
      { amount, note },
    );
    return toCamelCase<SimAccount>(res.data);
  },

  async listLedger(accountId: number, limit = 200): Promise<SimLedgerEntry[]> {
    const res = await apiClient.get<Record<string, unknown>[]>(
      `${BASE}/accounts/${accountId}/ledger`,
      { params: { limit } },
    );
    return toCamelCase<SimLedgerEntry[]>(res.data);
  },

  /** 修改账户信息；传入 initialCapital 时只改写「初始资金」口径，不改可用资金 */
  async updateAccount(
    accountId: number,
    payload: { name?: string; mode?: string; status?: string; note?: string } = {},
    options?: { initialCapital?: number },
  ): Promise<SimAccount> {
    const res = await apiClient.patch<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}`,
      {
        name: payload.name,
        mode: payload.mode,
        status: payload.status,
        note: payload.note,
      },
      { params: { initial_capital: options?.initialCapital } },
    );
    return toCamelCase<SimAccount>(res.data);
  },

  /**
   * 初始化账户（不可逆）：资金回到初始资金、清空全部交易数据，保留策略与自动操盘配置。
   * 默认 stopAuto=true，同时关闭自动操盘并把策略置为已停止。
   */
  async initAccount(
    accountId: number,
    options?: { initialCapital?: number; stopAuto?: boolean },
  ): Promise<SimAccount> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/init`,
      undefined,
      {
        params: {
          initial_capital: options?.initialCapital,
          stop_auto: options?.stopAuto ?? true,
        },
      },
    );
    return toCamelCase<SimAccount>(res.data);
  },

  /** 【管理员】一键初始化全部账户（跨用户，不可逆，不清除策略） */
  async initAllAccounts(initialCapital?: number): Promise<SimInitAllResult> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/init-all`,
      undefined,
      { params: { initial_capital: initialCapital } },
    );
    return toCamelCase<SimInitAllResult>(res.data);
  },

  /** 【管理员】全局自动交易总开关：统一启停所有账户自动操盘（不清数据） */
  async setAllAutoEnabled(enabled: boolean): Promise<SimAutoEnabledAllResult> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/auto/enabled-all`,
      undefined,
      { params: { enabled } },
    );
    return toCamelCase<SimAutoEnabledAllResult>(res.data);
  },

  // ---- 持仓 / 订单 / 成交 ----
  async listPositions(accountId: number): Promise<SimPosition[]> {
    const res = await apiClient.get<Record<string, unknown>[]>(
      `${BASE}/accounts/${accountId}/positions`,
    );
    return toCamelCase<SimPosition[]>(res.data);
  },

  async refreshPositions(accountId: number): Promise<SimPosition[]> {
    const res = await apiClient.post<Record<string, unknown>[]>(
      `${BASE}/accounts/${accountId}/positions/refresh`,
    );
    return toCamelCase<SimPosition[]>(res.data);
  },

  async listOrders(accountId: number, params?: { status?: string; source?: string }): Promise<SimOrder[]> {
    const res = await apiClient.get<Record<string, unknown>[]>(
      `${BASE}/accounts/${accountId}/orders`,
      { params: { status: params?.status, source: params?.source, limit: 300 } },
    );
    return toCamelCase<SimOrder[]>(res.data);
  },

  async createOrder(
    accountId: number,
    payload: {
      symbol: string;
      side: 'buy' | 'sell';
      quantity: number;
      orderType?: 'market' | 'limit';
      limitPrice?: number;
      name?: string;
      reason?: string;
      note?: string;
    },
  ): Promise<SimOrder> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/orders`,
      {
        symbol: payload.symbol,
        side: payload.side,
        quantity: payload.quantity,
        order_type: payload.orderType ?? 'market',
        limit_price: payload.limitPrice ?? 0,
        name: payload.name ?? '',
        reason: payload.reason ?? '',
        note: payload.note ?? '',
      },
    );
    return toCamelCase<SimOrder>(res.data);
  },

  /** 下单前校验与委托类型推荐（无副作用，口径与后端 order_advisor 同源） */
  async orderAdvice(
    accountId: number,
    payload: {
      symbol: string;
      side: 'buy' | 'sell';
      quantity: number;
      orderType?: 'market' | 'limit';
      limitPrice?: number | null;
      name?: string;
    },
  ): Promise<SimOrderAdvice> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/order-advice`,
      {
        symbol: payload.symbol,
        side: payload.side,
        quantity: payload.quantity,
        order_type: payload.orderType ?? 'market',
        limit_price: payload.limitPrice ?? null,
        name: payload.name ?? '',
      },
    );
    return toCamelCase<SimOrderAdvice>(res.data);
  },

  /** 人工 vs 自动「执行质量」对比：成交效率 / 滑点 / 成功率（多维分组） */
  async executionComparison(
    accountId: number,
    params?: { days?: number; limit?: number },
  ): Promise<SimExecutionComparison> {
    const res = await apiClient.get<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/execution-comparison`,
      { params: { days: params?.days ?? 0, limit: params?.limit ?? 5000 } },
    );
    return toCamelCase<SimExecutionComparison>(res.data);
  },

  async cancelOrder(accountId: number, orderId: number): Promise<SimOrder> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/orders/${orderId}/cancel`,
    );
    return toCamelCase<SimOrder>(res.data);
  },

  async settleOrders(accountId: number): Promise<{ filled: SimOrder[]; filledCount: number }> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/orders/settle`,
    );
    return toCamelCase<{ filled: SimOrder[]; filledCount: number }>(res.data);
  },

  async listTrades(accountId: number, limit = 200): Promise<SimTrade[]> {
    const res = await apiClient.get<Record<string, unknown>[]>(
      `${BASE}/accounts/${accountId}/trades`,
      { params: { limit } },
    );
    return toCamelCase<SimTrade[]>(res.data);
  },

  // ---- 跟随交易清单 ----
  /** 跟随清单：每只标的的完整预设参数（买入价/数量/卖出价/逻辑/风险）+ 我的跟随状态 */
  async listFollowPlans(accountId: number, limit = 8): Promise<SimFollowPayload> {
    const res = await apiClient.get<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/follow-plans`,
      { params: { limit }, timeout: SIM_FOLLOW_TIMEOUT_MS, silent: true },
    );
    return toCamelCase<SimFollowPayload>(res.data);
  },

  /** 一键确认跟随：服务端按预设参数下买入限价单，成交后次日自动挂卖单 */
  async followPlan(
    accountId: number,
    symbol: string,
    quantity?: number,
  ): Promise<{ plan: SimFollowPlanItem; order: SimOrder }> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/follow-plans/follow`,
      { symbol, ...(quantity ? { quantity } : {}) },
      { timeout: SIM_FOLLOW_TIMEOUT_MS },
    );
    return toCamelCase<{ plan: SimFollowPlanItem; order: SimOrder }>(res.data);
  },

  /** 取消跟随：撤掉未成交的挂单，计划标记为已取消 */
  async cancelFollowPlan(accountId: number, planId: number): Promise<SimFollowPlanItem> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/follow-plans/${planId}/cancel`,
      {},
    );
    return toCamelCase<SimFollowPlanItem>(res.data);
  },

  /** 删除一条已结束的跟随记录（进行中需先取消） */
  async deleteFollowPlan(accountId: number, planId: number): Promise<{ deleted: number }> {
    const res = await apiClient.delete<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/follow-plans/${planId}`,
    );
    return toCamelCase<{ deleted: number }>(res.data);
  },

  /** 清除全部已结束（已完成 / 已取消）的跟随记录 */
  async clearFollowPlans(accountId: number): Promise<{ deleted: number }> {
    const res = await apiClient.delete<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/follow-plans`,
    );
    return toCamelCase<{ deleted: number }>(res.data);
  },

  // ---- 绩效 / 干预 ----
  async equityCurve(accountId: number, limit = 500): Promise<SimEquityCurve> {
    const res = await apiClient.get<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/equity`,
      { params: { limit } },
    );
    return toCamelCase<SimEquityCurve>(res.data);
  },

  async performance(accountId: number): Promise<SimPerformance> {
    const res = await apiClient.get<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/performance`,
    );
    return toCamelCase<SimPerformance>(res.data);
  },

  async listInterventions(accountId: number, limit = 200): Promise<SimIntervention[]> {
    const res = await apiClient.get<Record<string, unknown>[]>(
      `${BASE}/accounts/${accountId}/interventions`,
      { params: { limit } },
    );
    return toCamelCase<SimIntervention[]>(res.data);
  },

  async interventionReport(accountId: number, limit = 100): Promise<SimInterventionReport> {
    const res = await apiClient.get<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/intervention-report`,
      { params: { limit } },
    );
    return toCamelCase<SimInterventionReport>(res.data);
  },

  // ---- 策略 / 自动操盘 ----
  async strategyCatalog(): Promise<SimStrategyCatalogItem[]> {
    const res = await apiClient.get<Record<string, unknown>[]>(`${BASE}/strategies/catalog`);
    return toCamelCase<SimStrategyCatalogItem[]>(res.data);
  },

  async listSignals(accountId: number, strategyId?: number, limit = 100): Promise<SimStrategySignal[]> {
    const res = await apiClient.get<Record<string, unknown>[]>(
      `${BASE}/accounts/${accountId}/signals`,
      { params: { strategy_id: strategyId, limit } },
    );
    return toCamelCase<SimStrategySignal[]>(res.data);
  },

  // ---- 全自动操盘（账户级：启动后后台按交易时段持续盯盘） ----
  async getAutoStatus(): Promise<SimAutoStatus> {
    const res = await apiClient.get<Record<string, unknown>>(`${BASE}/account/auto`);
    return toCamelCase<SimAutoStatus>(res.data);
  },

  async listAutoLogs(
    accountId: number,
    params?: { limit?: number; status?: string; trigger?: string },
  ): Promise<SimAutoLog[]> {
    const res = await apiClient.get<Record<string, unknown>[]>(
      `${BASE}/accounts/${accountId}/auto/logs`,
      {
        params: {
          limit: params?.limit ?? 100,
          status: params?.status || undefined,
          trigger: params?.trigger || undefined,
        },
      },
    );
    return toCamelCase<SimAutoLog[]>(res.data);
  },

  async updateAutoConfig(config: SimAutoConfig): Promise<SimAutoStatus> {
    const res = await apiClient.patch<Record<string, unknown>>(`${BASE}/account/auto/config`, {
      strategy_type: config.strategyType,
      symbols: config.symbols,
      params: config.params,
      max_position_pct: config.maxPositionPct,
      stop_loss_pct: config.stopLossPct,
      take_profit_pct: config.takeProfitPct,
      universe_size: config.universeSize,
      max_amplitude_pct: config.maxAmplitudePct,
      max_turnover_rate: config.maxTurnoverRate,
      max_change_pct: config.maxChangePct,
      max_total_position_pct: config.maxTotalPositionPct,
      entry_timing_enabled: config.entryTimingEnabled,
      entry_min_score: config.entryMinScore,
      entry_max_day_gain_pct: config.entryMaxDayGainPct,
      entry_max_percentile: config.entryMaxPercentile,
      trailing_take_profit_enabled: config.trailingTakeProfitEnabled,
      trailing_take_profit_trigger_pct: config.trailingTakeProfitTriggerPct,
      trailing_take_profit_drawdown_pct: config.trailingTakeProfitDrawdownPct,
      t0_enabled: config.t0Enabled,
      t0_high_pct: config.t0HighPct,
      t0_low_pct: config.t0LowPct,
      t0_ratio: config.t0Ratio,
      t0_min_spread_pct: config.t0MinSpreadPct,
      t0_settlement_hhmm: config.t0SettlementHhmm,
      t0_max_rounds: config.t0MaxRounds,
      composite_gate_enabled: config.compositeGateEnabled,
      composite_min_score: config.compositeMinScore,
      composite_min_prediction_confidence: config.compositeMinPredictionConfidence,
      composite_require_prediction: config.compositeRequirePrediction,
    });
    return toCamelCase<SimAutoStatus>(res.data);
  },

  async startAuto(config?: SimAutoConfig): Promise<SimAutoStatus> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/account/auto/start`,
      {
        strategy_type: config?.strategyType,
        symbols: config?.symbols,
        params: config?.params,
        max_position_pct: config?.maxPositionPct,
        stop_loss_pct: config?.stopLossPct,
        take_profit_pct: config?.takeProfitPct,
        universe_size: config?.universeSize,
        max_amplitude_pct: config?.maxAmplitudePct,
        max_turnover_rate: config?.maxTurnoverRate,
        max_change_pct: config?.maxChangePct,
        max_total_position_pct: config?.maxTotalPositionPct,
        entry_timing_enabled: config?.entryTimingEnabled,
        entry_min_score: config?.entryMinScore,
        entry_max_day_gain_pct: config?.entryMaxDayGainPct,
        entry_max_percentile: config?.entryMaxPercentile,
        trailing_take_profit_enabled: config?.trailingTakeProfitEnabled,
        trailing_take_profit_trigger_pct: config?.trailingTakeProfitTriggerPct,
        trailing_take_profit_drawdown_pct: config?.trailingTakeProfitDrawdownPct,
        t0_enabled: config?.t0Enabled,
        t0_high_pct: config?.t0HighPct,
        t0_low_pct: config?.t0LowPct,
        t0_ratio: config?.t0Ratio,
        t0_min_spread_pct: config?.t0MinSpreadPct,
        t0_settlement_hhmm: config?.t0SettlementHhmm,
        t0_max_rounds: config?.t0MaxRounds,
        composite_gate_enabled: config?.compositeGateEnabled,
        composite_min_score: config?.compositeMinScore,
        composite_min_prediction_confidence: config?.compositeMinPredictionConfidence,
        composite_require_prediction: config?.compositeRequirePrediction,
      },
    );
    return toCamelCase<SimAutoStatus>(res.data);
  },

  async stopAuto(): Promise<SimAutoStatus> {
    const res = await apiClient.post<Record<string, unknown>>(`${BASE}/account/auto/stop`);
    return toCamelCase<SimAutoStatus>(res.data);
  },

  // ---- 自动做 T（T+0 日内高抛低吸） ----
  async listT0Records(
    accountId: number,
    params?: { tradeDate?: string; symbol?: string; status?: string; limit?: number },
  ): Promise<SimT0Overview> {
    const res = await apiClient.get<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/t0/records`,
      {
        params: {
          trade_date: params?.tradeDate,
          symbol: params?.symbol,
          status: params?.status,
          limit: params?.limit,
        },
      },
    );
    return toCamelCase<SimT0Overview>(res.data);
  },

  /** 立即执行一次自动做 T（需已在操盘配置里开启做 T） */
  async runT0Now(accountId: number): Promise<SimT0Overview> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/t0/run`,
    );
    return toCamelCase<SimT0Overview>(res.data);
  },

  // ---- 策略参数自动寻优（默认只试算，apply=true 才写回） ----
  async tuneStrategy(
    accountId: number,
    strategyId: number,
    options?: { apply?: boolean; symbols?: string[]; minImprovementPct?: number },
  ): Promise<SimStrategyTuneResult> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/strategies/${strategyId}/tune`,
      {
        apply: options?.apply ?? false,
        symbols: options?.symbols,
        min_improvement_pct: options?.minImprovementPct,
      },
    );
    return toCamelCase<SimStrategyTuneResult>(res.data);
  },

  /** 复制策略：沿用原策略类型 / 标的 / 参数与风控比例，名称追加「-副本」，新建为未运行状态 */
  async duplicateStrategy(accountId: number, strategyId: number): Promise<SimStrategy> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/strategies/${strategyId}/duplicate`,
    );
    return toCamelCase<SimStrategy>(res.data);
  },

  // ---- 分析 / 回测 ----
  async analyze(symbol: string): Promise<SimAnalysis> {
    const res = await apiClient.get<Record<string, unknown>>(
      `${BASE}/analysis/${encodeURIComponent(symbol)}`,
    );
    return toCamelCase<SimAnalysis>(res.data);
  },

  async listBacktests(accountId: number): Promise<SimBacktest[]> {
    const res = await apiClient.get<Record<string, unknown>[]>(
      `${BASE}/accounts/${accountId}/backtests`,
    );
    return toCamelCase<SimBacktest[]>(res.data);
  },

  async runBacktest(
    accountId: number,
    payload: {
      strategyType: string;
      symbol: string;
      params?: Record<string, number>;
      initialCapital?: number;
      stopLossPct?: number;
      takeProfitPct?: number;
      name?: string;
    },
  ): Promise<SimBacktest> {
    const res = await apiClient.post<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/backtests`,
      {
        strategy_type: payload.strategyType,
        symbol: payload.symbol,
        params: payload.params ?? {},
        initial_capital: payload.initialCapital ?? 100000,
        stop_loss_pct: payload.stopLossPct ?? 0.08,
        take_profit_pct: payload.takeProfitPct ?? 0.2,
        name: payload.name ?? '',
      },
    );
    return toCamelCase<SimBacktest>(res.data);
  },

  async getBacktest(accountId: number, runId: number): Promise<SimBacktest> {
    const res = await apiClient.get<Record<string, unknown>>(
      `${BASE}/accounts/${accountId}/backtests/${runId}`,
    );
    return toCamelCase<SimBacktest>(res.data);
  },

  async deleteBacktest(accountId: number, runId: number): Promise<void> {
    await apiClient.delete(`${BASE}/accounts/${accountId}/backtests/${runId}`);
  },
};
