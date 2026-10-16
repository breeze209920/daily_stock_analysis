/**
 * 分钟级动态预测（盘中盯盘）API（/api/v1/intraday）
 *
 * 与「个股次日预测」卡片里的固定预测严格区分：
 *   · 固定预测：收盘后生成、当天不再变化、目标交易日=下一交易日；
 *   · 这里：以个股自身 1m/5m K线为输入，预测**未来数根K线**方向并给出执行纪律
 *     （入场区间 / 止损 / 目标 / 建议仓位），随行情变化，盘中持续刷新。
 *
 * 约定：请求参数按后端要求传查询串，响应经 toCamelCase 转为 camelCase；
 * 服务端带 TTL 缓存 + 单飞，面板按 30s（盘中）轮询不会重复打数据源。
 */
import apiClient from './index';
import { toCamelCase } from './utils';

const BASE = '/api/v1/intraday';

/** 市场状态（regime）：trend_up / trend_down / range / range_weak 等 */
export interface IntradayMarketRegime {
  regime: string | null;
  label?: string | null;
  score?: number | null;
  confidence?: number | null;
}

/** 市场情绪：panic / cautious / neutral / optimistic */
export interface IntradayMarketSentiment {
  level: string | null;
  label?: string | null;
  advanceRatio?: number | null;
  block?: boolean | null;
  statsSource?: string | null;
}

/** 入场门槛与建议仓位（由市场环境 + 情绪 + 个股分数共同决定） */
export interface IntradayEntryPlan {
  /** 分数门槛（市场环境/情绪抬升后的实际门槛；Infinity 场景后端转 null 并写 notes） */
  envFloor?: number | null;
  /** 量比门槛 */
  volFloor?: number | null;
  /** 当前是否满足全部入场条件（分数 + 量比 + 时段 + 交叉铁律） */
  eligible?: boolean;
  /** 满足门槛时的建议仓位（%） */
  positionPct?: number | null;
  notes?: string[];
}

export interface IntradayStockRow {
  code: string;
  name?: string | null;
  price?: number | null;
  score?: number | null;
  bias?: string | null;
  action?: string | null;
  probabilityUp?: number | null;
  pattern?: string | null;
  volRatio?: number | null;
  stopLoss?: number | null;
  targetPrice?: number | null;
  rrRatio?: number | null;
  expectedMovePct?: number | null;
  turnoverCross?: string | null;
  holding?: boolean;
  /** engine_cycle = 复用盘中调度刚算过的观测；realtime = 本次实时计算 */
  source?: 'engine_cycle' | 'realtime' | string;
  observedAt?: string | null;
  entry?: IntradayEntryPlan;
  /** 单只取数/预测失败时的原因（不阻断整块） */
  error?: string | null;
}

/** 运行状态：确认这条线到底有没有在跑（纯内存，不触发取数） */
export interface IntradayStatus {
  enabled: boolean;
  inSession: boolean;
  session: string;
  pollIntervalSeconds: number;
  klineInterval: string;
  snapshotTtlSeconds: number;
  observationTtlSeconds: number;
  observedStocks: number;
  cycles: number;
  lastRunAt: string | null;
  lastDurationMs: number | null;
  lastWatched: number | null;
  lastSignals: number | null;
  lastError: string | null;
  lastErrorAt: string | null;
  skippedOutsideSession: number;
}

export interface IntradaySignalRow {
  id?: number;
  code: string;
  name?: string | null;
  /** entry_buy / exit_stop / exit_take_profit / exit_signal / reduce */
  signalType: string;
  action?: string | null;
  score?: number | null;
  bias?: string | null;
  currentPrice?: number | null;
  entryLow?: number | null;
  entryHigh?: number | null;
  stopLoss?: number | null;
  targetPrice?: number | null;
  rrRatio?: number | null;
  expectedMovePct?: number | null;
  pattern?: string | null;
  reason?: string | null;
  session?: string | null;
  regime?: string | null;
  volRatio?: number | null;
  positionPct?: number | null;
  turnoverCross?: string | null;
  tradeDate?: string | null;
  createdAt?: string | null;
}

export interface IntradayWatchPayload {
  snapshot: {
    generatedAt: string;
    market: {
      regime: IntradayMarketRegime;
      sentiment: IntradayMarketSentiment;
    };
    stocks: IntradayStockRow[];
    /** 本次结果的缓存信息（命中与否 / 数据年龄 / TTL） */
    cache?: { hit: boolean; ageSeconds: number; ttlSeconds: number } | null;
    session?: string;
    inSession?: boolean;
  };
  status: IntradayStatus;
  watchCount: number;
  signals?: IntradaySignalRow[];
}

export const intradayApi = {
  /**
   * 盯盘快照（只读）。缺省 codes = 后端盯盘池（锁仓 + INTRADAY_WATCH_CODES）；
   * refresh=true 绕过服务端 TTL 缓存（面板点「刷新」时用）。
   */
  async getWatch(options?: {
    codes?: string[];
    refresh?: boolean;
    includeSignals?: boolean;
    signalsLimit?: number;
  }): Promise<IntradayWatchPayload | null> {
    const params: Record<string, string | boolean | number> = {};
    const codes = (options?.codes ?? []).map((c) => c.trim()).filter(Boolean);
    if (codes.length > 0) params.codes = codes.join(',');
    if (options?.refresh) params.refresh = true;
    if (options?.includeSignals === false) params.include_signals = false;
    if (typeof options?.signalsLimit === 'number') params.signals_limit = options.signalsLimit;
    const response = await apiClient.get<Record<string, unknown>>(`${BASE}/watch`, {
      params,
      // 冷启动（首次构造引擎 + 拉分钟K）较慢；失败由面板局部降级，不弹全局错误
      timeout: 60_000,
      silent: true,
    });
    const parsed = toCamelCase<{ success: boolean; data?: IntradayWatchPayload }>(response.data);
    return parsed?.data ?? null;
  },

  /** 信号台账（最近 N 个自然日，按时间倒序） */
  async getSignals(days = 1, limit = 50): Promise<IntradaySignalRow[]> {
    const response = await apiClient.get<Record<string, unknown>>(`${BASE}/signals`, {
      params: { days, limit },
      silent: true,
    });
    const parsed = toCamelCase<{ success: boolean; data?: { items?: IntradaySignalRow[] } }>(
      response.data,
    );
    return parsed?.data?.items ?? [];
  },
};
