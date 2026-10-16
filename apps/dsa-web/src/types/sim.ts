/**
 * 量化模拟交易模块类型（对应后端 /api/v1/sim，响应已由 api 层转为 camelCase）
 */
import type { JiayiScoreInlineFields, JiayiScoreMeta } from '../api/jiayiScore';

export type SimAccountMode = 'manual' | 'auto' | 'hybrid';

export interface SimEquity {
  cashAvailable: number;
  cashFrozen: number;
  cashTotal: number;
  marketValue: number;
  costValue: number;
  equity: number;
  initialCapital: number;
  netDeposit: number;
  realizedPnl: number;
  unrealizedPnl: number;
  totalPnl: number;
  totalReturnPct: number;
}

export interface SimAccount {
  id: number;
  userId: number;
  name: string;
  mode: SimAccountMode | string;
  status: string;
  note: string;
  initialCapital: number;
  cashAvailable: number;
  cashFrozen: number;
  realizedPnl: number;
  createdAt?: string | null;
  updatedAt?: string | null;
  equity?: SimEquity | null;
}

/** 单个账户初始化失败记录（管理员批量初始化返回） */
export interface SimAccountInitFailure {
  accountId: number;
  error: string;
}

/** 一键初始化全部账户的结果（管理员） */
export interface SimInitAllResult {
  total: number;
  reset: SimAccount[];
  failed: SimAccountInitFailure[];
}

/** 全局自动交易总开关结果（管理员） */
export interface SimAutoEnabledAllResult {
  total: number;
  changed: number;
  enabled: boolean;
}

export interface SimLedgerEntry {
  id: number;
  eventType: string;
  amount: number;
  cashAfter: number;
  frozenAfter: number;
  refType: string;
  refId?: number | null;
  orderId?: number | null;
  symbol: string;
  name: string;
  market: string;
  side: string;
  orderType: string;
  quantity: number;
  quantityFilled: number;
  referencePrice: number;
  avgFillPrice: number;
  orderStatus: string;
  source: string;
  strategyId?: number | null;
  reason: string;
  note: string;
  createdAt?: string | null;
}

export interface SimPosition {
  id: number;
  accountId: number;
  symbol: string;
  name: string;
  market: string;
  quantity: number;
  availableQuantity: number;
  frozenQuantity: number;
  avgCost: number;
  lastPrice: number;
  marketValue: number;
  unrealizedPnl: number;
  pnlPct: number;
  realizedPnl: number;
  updatedAt?: string | null;
}

export interface SimOrder {
  id: number;
  accountId: number;
  symbol: string;
  name: string;
  market: string;
  side: string;
  orderType: string;
  quantity: number;
  limitPrice: number;
  referencePrice: number;
  quantityFilled: number;
  avgFillPrice: number;
  fee: number;
  realizedPnl: number;
  status: string;
  source: string;
  strategyId?: number | null;
  reason: string;
  errorMessage: string;
  createdAt?: string | null;
  updatedAt?: string | null;
  filledAt?: string | null;
  pendingHint?: string | null;
  /** 人工买入建仓单的撤销窗口（仅 manual+buy+filled 给出真实值） */
  manualUndoEligible?: boolean;
  /** 撤销截止时间（ISO，= filled_at + 窗口秒数） */
  manualUndoDeadline?: string | null;
  /** 服务端计算的剩余秒数（前端以 deadline 本地倒计时为准） */
  manualUndoRemainingSeconds?: number | null;
  /** 撤销建仓实际回滚的数量（cancel 返回） */
  revertedQuantity?: number | null;
  /** 是否只回滚了部分（窗口内已部分卖出） */
  revertPartial?: boolean;
  /** 该单是否被「10 分钟内撤销建仓」回滚过 */
  undoReverted?: boolean;
  /** 可读的撤销原因（含回滚数量与差额说明） */
  undoDetail?: string | null;
}

export interface SimTrade {
  id: number;
  accountId: number;
  orderId?: number | null;
  symbol: string;
  name: string;
  side: string;
  price: number;
  quantity: number;
  notional: number;
  fee: number;
  realizedPnl: number;
  source: string;
  strategyId?: number | null;
  createdAt?: string | null;
}

export interface SimIntervention {
  id: number;
  accountId: number;
  strategyId?: number | null;
  orderId?: number | null;
  actor: string;
  action: string;
  detailJson: string;
  note: string;
  createdAt?: string | null;
}

export interface SimEquityPoint {
  capturedAt?: string | null;
  cash: number;
  marketValue: number;
  equity: number;
  realizedPnl: number;
  unrealizedPnl: number;
  initialCapital: number;
}

export interface SimEquityMetrics {
  initialCapital: number;
  currentEquity: number;
  totalReturnPct: number;
  totalPnl: number;
  maxDrawdownPct: number;
  pointCount: number;
  startedAt?: string | null;
  updatedAt?: string | null;
}

export interface SimEquityCurve {
  items: SimEquityPoint[];
  metrics: Partial<SimEquityMetrics>;
  current: Partial<SimEquity>;
}

export interface SimTradeStats {
  tradeCount: number;
  closedCount: number;
  winCount: number;
  lossCount: number;
  winRatePct: number;
  grossProfit: number;
  grossLoss: number;
  profitFactor: number | null;
  totalFee: number;
  realizedPnl: number;
}

export interface SimPerformance {
  metrics: Partial<SimEquityMetrics>;
  current: Partial<SimEquity>;
  trades: SimTradeStats;
}

export interface SimSourceSummary {
  source: string;
  orderCount: number;
  filledCount: number;
  filledQuantity: number;
  notional: number;
  realizedPnl: number;
  fee: number;
}

export interface SimInterventionReport {
  auto: SimSourceSummary;
  manual: SimSourceSummary;
  items: SimOrder[];
}

export interface SimStrategyCatalogItem {
  type: string;
  label: string;
  description: string;
  defaults: Record<string, number>;
}

export interface SimStrategy {
  id: number;
  accountId: number;
  name: string;
  strategyType: string;
  strategyLabel: string;
  symbols: string[];
  params: Record<string, number>;
  status: string;
  autoTrade: boolean;
  maxPositionPct: number;
  stopLossPct: number;
  takeProfitPct: number;
  lastRunAt?: string | null;
  lastSignal: string;
  errorMessage: string;
  createdAt?: string | null;
}

export interface SimStrategySignal {
  id: number;
  strategyId: number;
  accountId: number;
  symbol: string;
  action: string;
  quantity: number;
  price: number;
  reason: string;
  indicators: Record<string, unknown>;
  executedOrderId?: number | null;
  createdAt?: string | null;
}

export interface SimAutoRunResult {
  accountId: number;
  executed: SimOrder[];
  signals: Array<Record<string, unknown>>;
  errors: Array<Record<string, unknown>>;
  autoSelected?: Array<Record<string, unknown>>;
  summary?: string;
  equity: Partial<SimEquity>;
}

/** 「四价强弱榜」溯源：模拟盘选股以该榜为基准后，榜内候选才带这段信息 */
export interface SimFourPriceTrace {
  /** 榜位（预期涨幅第 N 名） */
  rank: number;
  /** 榜单口径的预期涨幅 =(预测收盘−锚定价)/锚定价（%） */
  expectedPct: number;
  /** 收涨概率（%），榜单没给则为 null */
  probUp: number | null;
  /** 引擎档 / 面板档 */
  engineTier: string | null;
  anchorClose: number;
  expectedClose: number;
  targetDate: string | null;
  predictedAt: string | null;
}

/** 自动选股候选（来自每日量化快照）+ 甲乙综合评分（后端注入，命中快照才有） */
export interface SimAutoCandidate extends JiayiScoreInlineFields {
  code: string;
  name: string;
  close: number;
  probabilityPct: number;
  riskRewardRatio: number;
  trendScore: number;
  amountYi: number;
  amplitudePct: number;
  turnoverRate: number;
  changePct: number;
  riskLevel: string;
  grade: string;
  score: number;
  entryScore?: number;
  entryLabel?: string;
  entryReasons?: string[];
  reason: string;
  /** fourPrice=榜内标的（基准优先）；其它/缺省=量化精排补齐 */
  source?: string;
  /** 选股基准溯源（榜内标的才有） */
  fourPrice?: SimFourPriceTrace | null;
}

export interface SimFourPriceRankMeta {
  available?: boolean;
  disabled?: boolean;
  targetDate?: string | null;
  asOf?: string | null;
  cohortSize?: number;
  caliber?: string;
  error?: string | null;
}

export interface SimAutoSnapshotMeta {
  available?: boolean;
  tradeDate?: string;
  generatedAt?: string;
  universeSize?: number;
  dataSource?: string;
}

export interface SimAutoStatus {
  enabled: boolean;
  startedAt?: string | null;
  lastTickAt?: string | null;
  lastSummary: string;
  tickSeconds: number;
  running: boolean;
  strategy: SimStrategy | null;
  universeMode: 'auto' | 'manual' | string;
  universeSize: number;
  riskLimits: SimAutoRiskLimits;
  entryPolicy: SimAutoEntryPolicy;
  exitPolicy: SimAutoExitPolicy;
  t0: { config: SimT0Config; stats: SimT0Stats };
  candidates: SimAutoCandidate[];
  snapshot: SimAutoSnapshotMeta;
  /** 选股基准：fourPrice=四价强弱榜为基准；quant=退回纯量化精排 */
  selectionBasis?: 'four_price' | 'quant' | string;
  /** 榜单元信息（目标日 / 台账写入时间 / 样本数） */
  fourPriceRank?: SimFourPriceRankMeta | null;
  /** 甲乙综合评分快照元信息（数据时间 / 覆盖情况） */
  compositeMeta?: JiayiScoreMeta | null;
}

export interface SimAutoLog {
  id: number;
  accountId: number;
  userId: number;
  strategyId?: number | null;
  trigger: string;
  status: 'completed' | 'partial' | 'failed' | string;
  startedAt?: string | null;
  finishedAt?: string | null;
  durationMs: number;
  tradeDate: string;
  universeSize: number;
  candidateCount: number;
  signalCount: number;
  executedCount: number;
  filledCount: number;
  errorCount: number;
  t0Opened: number;
  t0Closed: number;
  summary: string;
  t0Summary: string;
  config: {
    strategies?: SimStrategy[];
    heldCodes?: string[];
    snapshot?: SimAutoSnapshotMeta;
  };
  candidates: SimAutoCandidate[];
  signals: SimStrategySignal[];
  executed: SimOrder[];
  errors: Array<Record<string, unknown>>;
  equity: Partial<SimEquity>;
  errorMessage: string;
  createdAt?: string | null;
}

export interface SimAutoRiskLimits {
  minAmountYi?: number;
  maxAmplitudePct?: number;
  maxTurnoverRate?: number;
  maxChangePct?: number;
}

export interface SimAutoEntryPolicy {
  enabled?: boolean;
  minScore?: number;
  maxDayGainPct?: number;
  maxPercentile?: number;
}

export interface SimAutoExitPolicy {
  trailingEnabled?: boolean;
  trailingTriggerPct?: number;
  trailingDrawdownPct?: number;
}

/** 自动做 T（T+0 日内高抛低吸）配置 */
export interface SimT0Config {
  enabled: boolean;
  highPct: number;
  lowPct: number;
  ratio: number;
  minSpreadPct: number;
  settlementHhmm: string;
  maxRounds: number;
}

export interface SimT0Stats {
  rounds: number;
  closed: number;
  open: number;
  expired: number;
  success: number;
  successRatePct: number;
  totalPnl: number;
}

/** 一次做 T 记录；result 只按真实成交价与费用结算（对错为实） */
export interface SimT0Record {
  id: number;
  symbol: string;
  name: string;
  tradeDate: string;
  direction: string;
  status: string;
  openSide: string;
  openPrice: number;
  openQuantity: number;
  openPercentile: number;
  openOrderId?: number | null;
  openedAt?: string | null;
  closeSide: string;
  closePrice: number;
  closeQuantity: number;
  closePercentile: number;
  closeOrderId?: number | null;
  closedAt?: string | null;
  spreadPct: number;
  feeTotal: number;
  pnl: number;
  result: string;
  note: string;
}

export interface SimT0Overview {
  config: SimT0Config;
  stats: SimT0Stats;
  records: SimT0Record[];
}

export interface SimStrategyTuneMetrics {
  totalReturnPct: number;
  maxDrawdownPct: number;
  trades: number;
  symbols: number;
}

export interface SimStrategyTuneCandidate {
  params: Record<string, number>;
  inSample: SimStrategyTuneMetrics;
  score: number;
  outOfSample?: SimStrategyTuneMetrics;
  improvementPct?: number;
}

/** 策略参数自动寻优结果（默认只试算，applied=true 表示已写回） */
export interface SimStrategyTuneResult {
  strategyId: number;
  strategyType: string;
  applied: boolean;
  reason: string;
  symbols: string[];
  inSampleBars: number;
  evaluated: number;
  current: { params: Record<string, number>; inSample: SimStrategyTuneMetrics; outOfSample: SimStrategyTuneMetrics };
  best: SimStrategyTuneCandidate | null;
  recommended: SimStrategyTuneCandidate | null;
  candidates: SimStrategyTuneCandidate[];
}

export interface SimAutoConfig {
  strategyType?: string;
  symbols?: string[];
  params?: Record<string, number>;
  maxPositionPct?: number;
  stopLossPct?: number;
  takeProfitPct?: number;
  universeSize?: number;
  maxAmplitudePct?: number;
  maxTurnoverRate?: number;
  maxChangePct?: number;
  maxTotalPositionPct?: number;
  entryTimingEnabled?: boolean;
  entryMinScore?: number;
  entryMaxDayGainPct?: number;
  entryMaxPercentile?: number;
  trailingTakeProfitEnabled?: boolean;
  trailingTakeProfitTriggerPct?: number;
  trailingTakeProfitDrawdownPct?: number;
  t0Enabled?: boolean;
  t0HighPct?: number;
  t0LowPct?: number;
  t0Ratio?: number;
  t0MinSpreadPct?: number;
  t0SettlementHhmm?: string;
  t0MaxRounds?: number;
  compositeGateEnabled?: boolean;
  compositeMinScore?: number;
  compositeMinPredictionConfidence?: number;
  compositeRequirePrediction?: boolean;
}

export interface SimAnalysis {
  symbol: string;
  name: string;
  available: boolean;
  error?: string | null;
  price?: number | null;
  lastClose?: number | null;
  changePct?: number | null;
  bias: string;
  score: number;
  reasons: string[];
  indicators: {
    ma5?: number;
    ma10?: number;
    ma20?: number;
    ma60?: number;
    rsi14?: number;
    atr14?: number;
    volatility20?: number;
    volumeRatio?: number;
    return5?: number;
    return20?: number;
    macd?: { dif?: number; dea?: number; hist?: number };
    boll?: { upper?: number; mid?: number; lower?: number };
  };
  prediction: {
    available?: boolean;
    upProbability?: number | null;
    forecastTrend?: string;
    predictedChangePct3d?: number | null;
    targetPrice3d?: number | null;
    currentPrice?: number | null;
    reasons?: string[];
    confidence?: number | null;
    confidenceComponents?: Record<string, unknown>;
    horizonProfile?: Record<string, unknown>;
    horizonForecasts?: Record<string, {
      horizon: number;
      label: string;
      predClose: number;
      changePct: number;
      confidence: number;
      bullBearRatio: number;
      intervalLow: number;
      intervalHigh: number;
    }>;
    empiricalCalibration?: Record<string, {
      empiricalFactor?: number | null;
      biasCorrectionPct?: number | null;
    }>;
    intervalWidthPct?: number | null;
    bullBearRatio?: number | null;
    dataFreshness?: {
      asOfDate?: string | null;
      effectiveTradingDate?: string | null;
      lagTradingDays?: number | null;
      isStale?: boolean;
      marketPhase?: string;
      switchedToNextTradingDay?: boolean;
    };
    asOfDate?: string | null;
    generatedAt?: string;
    updatedAt?: string;
  };
  bars: number;
  updatedAt: string;
}

export interface SimBacktest {
  id: number;
  accountId: number;
  name: string;
  strategyType: string;
  strategyLabel: string;
  symbols: string[];
  params: Record<string, number>;
  startDate: string;
  endDate: string;
  initialCapital: number;
  finalEquity: number;
  metrics: Record<string, number>;
  status: string;
  errorMessage: string;
  createdAt?: string | null;
  equityCurve?: Array<{ date: string; equity: number; close: number }> | null;
  trades?: Array<Record<string, unknown>> | null;
}

// ── 跟随交易清单（/api/v1/sim/accounts/{id}/follow-plans）─────────────────────
/**
 * 一只标的的完整预设交易参数：全部由服务端算好（标的、低位买入价、数量、
 * 次日抛出价、防守位、逻辑、风险、预测口径与数据时间），前端只负责展示与确认。
 */
export interface SimFollowPreset {
  symbol: string;
  name: string;
  close: number;
  buyPrice: number;
  buyQuantity: number;
  buyAmount: number;
  sellPrice: number;
  sellAmount: number;
  expectedProfitAmount: number;
  expectedProfitPct: number;
  stopPrice: number;
  predLow: number;
  predHigh: number;
  predSource: string;
  predSourceLabel: string;
  score: number;
  entryScore: number;
  entryLabel: string;
  entryReasons: string[];
  probabilityPct: number;
  riskRewardRatio: number;
  trendScore: number;
  amplitudePct: number;
  turnoverRate: number;
  changePct: number;
  grade: string;
  logic: string;
  risk: string;
  lotSize: number;
  budget: number;
  budgetPct: number;
  generatedAt: string;
  followed?: SimFollowPlanItem | null;
  followedStatus?: string | null;
  followedStatusLabel?: string | null;
}

/** 已跟随的计划记录（含跟随那一刻冻结的预设参数，可事后逐项核对）。 */
export interface SimFollowPlanItem {
  id: number;
  accountId: number;
  symbol: string;
  name: string;
  status: string;
  statusLabel: string;
  buyPrice: number;
  buyQuantity: number;
  sellPrice: number;
  stopPrice: number;
  buyTargetDate: string;
  sellTargetDate: string;
  source: string;
  sourceLabel: string;
  buyOrderId?: number | null;
  sellOrderId?: number | null;
  filledBuyPrice: number;
  filledSellPrice: number;
  realizedPnl: number;
  closedAt?: string | null;
  note: string;
  createdAt?: string | null;
  updatedAt?: string | null;
  preset: Partial<SimFollowPreset>;
}

export interface SimFollowPayload {
  accountId: number;
  generatedAt: string;
  tradeDate: string;
  dataSource: string;
  /** 候选缓存是否就绪；false = 后台正在生成清单（首次约 1 分钟），此时 plans 为空 */
  candidatesReady?: boolean;
  budgetPerPlan: number;
  budgetPct: number;
  lotSize: number;
  stopLossPct: number;
  tolerancePct: number;
  equity: Record<string, number>;
  plans: SimFollowPreset[];
  followed: SimFollowPlanItem[];
}
