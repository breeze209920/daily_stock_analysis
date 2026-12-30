import { palette } from '../theme/tokens';
/**
 * Analysis-related type definitions.
 * Aligned with the API schema.
 */

// ============ Shared attribution types ============

/**
 * 融合归因字段（Kronos 基准 + 多维市场支持 + 新闻动态 → 最终展示四价）。
 *
 * 单一来源：``ForecastSummary.nextDayFusion`` 与 ``JiayiPrediction.fusion``
 * 使用同一份结构；API 层只 re-export，不再重复声明。
 */
export interface FusionAttribution {
  market?: {
    source?: string;
    support?: number;
    gatedSupport?: number;
    avgScore?: number | null;
    score?: number | null;
    used?: string[] | boolean;
    coverage?: number;
    confidence?: string;
    gate?: number;
    hardVetoes?: string[];
  };
  news?: { impact?: number; raw?: number | null; newsCount?: number; factors?: string[] };
  combinedSupport?: number;
  adjustPct?: number;
  atrPct?: number;
  weights?: Record<string, number>;
}

// ============ Request Types ============

export type StockReportType = 'simple' | 'detailed' | 'full' | 'brief';
export type ReportType = StockReportType | 'market_review';
export type AnalysisPhase = 'auto' | 'premarket' | 'intraday' | 'postmarket';

export interface AnalysisRequest {
  stockCode?: string;
  stockCodes?: string[];
  reportType?: StockReportType;
  forceRefresh?: boolean;
  asyncMode?: boolean;
  analysisPhase?: AnalysisPhase;
  stockName?: string;
  originalQuery?: string;
  selectionSource?: 'manual' | 'autocomplete' | 'import' | 'image';
  notify?: boolean;
  skills?: string[];
  reportLanguage?: ReportLanguage;
}

export interface ForecastRequest {
  stockCode: string;
  lookback?: number;
  predLen?: number;
  modelType?: string;
  temperature?: number;
  topP?: number;
  sampleCount?: number;
  applyPriceLimit?: boolean;
  /** 仅取本地确定性引擎/兜底结果，用于首屏快速预览，跳过 Kronos 推理 */
  fastOnly?: boolean;
  /** MA5 五规则策略快照，供后端 LLM 综合趋势判定注入，保证与界面 MA5 横幅口径一致 */
  ma5Strategy?: {
    entryStatus?: 'allowed' | 'caution' | 'forbidden';
    entryReason?: string;
    ma5BiasPct?: number | null;
    consecutiveBelowMA5?: number;
  };
}

export interface ForecastSummary {
  lastClose:      number;
  predFinalClose: number;
  predChangePct:  number;
  predMaxClose:   number;
  predMinClose:   number;
  upDays:         number;
  downDays:       number;
  upRatio:        number;
  nextDayGapPct?: number;
  maxIntradayAmplitudePct?: number;
  direction?:     'up' | 'down' | 'range';
  confidence?:    number;
  dispersionPct?: number;
  predMaxIdx?:    number;
  predMinIdx?:    number;
  reliableHorizon?: number;
  expectedProfitRatio?: number;
  dataSource?:    string;
  /** 预测精准性专项：方向是否被技术面共识校准降级（true=原强方向已降级为观望） */
  directionRevised?: boolean;
  /** 方向降级原因（未降级时为 null） */
  directionReviseReason?: string | null;
  /** 下一交易日独立预测统计（不再用多日终点替代次日结论） */
  nextDayOpen?: number;
  nextDayHigh?: number;
  nextDayLow?: number;
  nextDayClose?: number;
  nextDayChangePct?: number;
  nextDayProbUp?: number;
  /** 校准前的原始上涨概率（L4 留痕，缺失表示未启用校准）。 */
  nextDayProbRaw?: number;
  /** 概率校准口径：identity / isotonic:<version>。 */
  nextDayProbCalibration?: string;
  nextDayDirection?: 'up' | 'down' | 'range';
  nextDayConfidence?: number;
  nextDayConfidenceComponents?: Record<string, unknown>;
  nextDayAction?: 'buy' | 'sell' | 'hold';
  nextDayActionLabel?: string;
  nextDayActionReason?: string;
  nextDayRawOpen?: number;
  nextDayRawHigh?: number;
  nextDayRawLow?: number;
  nextDayRawClose?: number;
  nextDayModelRawOpen?: number;
  nextDayModelRawHigh?: number;
  nextDayModelRawLow?: number;
  nextDayModelRawClose?: number;
  nextDayRegime?: {
    board?: string;
    limitUpCount?: number;
    isLimitUp?: boolean;
    volBucket?: string;
  } | null;
  nextDayFusion?: FusionAttribution | null;
  /** L3 收盘区间（只考核覆盖率，与四价展示严格分离）。 */
  nextDayRangeLow?: number;
  nextDayRangeHigh?: number;
  /** 区间覆盖目标（0.8 = 80%）。 */
  nextDayRangeLevel?: number;
  /** 区间口径来源：sigma-quantile:<version> / degraded。 */
  nextDayRangeSource?: string;
  /** L4 横截面相对强弱：只描述在当日全部预测里的排名，不承诺绝对方向。 */
  nextDayRelStrengthPct?: number;
  nextDayRelStrengthRank?: number;
  nextDayRelStrengthBand?: string;
  nextDayRelStrengthN?: number;
  /**
   * L4 行业中性相对强弱：只在同一行业内比较，抵消板块普涨带来的整体偏强。
   * 组内样本不足或行业未收录时缺省，展示层整条不渲染。
   */
  nextDayRelStrengthIndustryPct?: number;
  nextDayRelStrengthIndustryRank?: number;
  nextDayRelStrengthIndustryBand?: string;
  nextDayRelStrengthIndustryN?: number;
  nextDayRelStrengthIndustryName?: string;
  nextDayConsensusScore?: number;
  nextDayDataQualityScore?: number;
  /** 次日预测盘中振幅 (高-低)/开（%） */
  nextDayPredAmplitudePct?: number;
  /** 近 20 个交易日实际盘中振幅中位数（%，取预测起点之前） */
  nextDayRecentAmplitudePct?: number;
  /** 近 20 日振幅中位 ÷ 预测振幅；>1 表示实际波动超出模型区间 */
  nextDayAmplitudeRatio?: number;
  /** 次日高低点区间风险：high = 实际波动显著超出模型区间（仅提示，不改预测价） */
  nextDayRangeRisk?: 'high' | 'normal' | null;
  pathCalibrated?: boolean;
  pathCalibrationFactor?: number;
  bullBearRatio?: number;
  bullScore?: number;
  bearScore?: number;
  confidenceComponents?: {
    rawConfidence?: number;
    calibratedConfidence?: number;
    evidenceScore?: number;
    sampleComponent?: number;
    consensusComponent?: number;
    qualityComponent?: number;
    agreementComponent?: number;
    dispersionComponent?: number;
    profile?: Record<string, unknown>;
  };
  horizonProfile?: Record<string, unknown>;
  horizonForecasts?: Record<string, {
    horizon: number;
    label: string;
    predClose: number;
    changePct: number;
    predHigh: number;
    predLow: number;
    probUp?: number | null;
    confidence: number;
    bullBearRatio: number;
    intervalLow: number;
    intervalHigh: number;
  }>;
  intervalWidthPct?: number;
  empiricalCalibration?: Record<string, {
    empiricalFactor?: number | null;
    biasCorrectionPct?: number | null;
  }>;
  dataFreshness?: {
    asOfDate?: string | null;
    effectiveTradingDate?: string | null;
    lagTradingDays?: number | null;
    isStale?: boolean;
    marketPhase?: string;
    switchedToNextTradingDay?: boolean;
    generatedAt?: string | null;
    /** 盘中实时取数失败、已回落至上一交易日收盘（锚点过期）；此时预测被标记为降级 */
    intradayDegraded?: boolean | null;
    /** 降级原因文案（未降级时为 null） */
    intradayDegradedReason?: string | null;
    /**
     * 锚点就是「今天」且今天尚未收盘 —— 即用未完成的当日 bar 去推下一交易日。
     * 后端显式给出该标记，展示层据此**硬性拦截**：收盘前不出现任何下一交易日预测价。
     */
    anchorUnfinishedToday?: boolean | null;
  };
  performance?: {
    dataSeconds?: number;
    inferenceSeconds?: number;
    totalSeconds?: number;
    cacheTtlSeconds?: number;
  };
}

export interface ForecastKLineBar {
  date:   string;
  open:   number;
  high:   number;
  low:    number;
  close:  number;
  volume: number;
  upperBound?: number;
  lowerBound?: number;
  upperBound95?: number;
  lowerBound95?: number;
  sampleStdPct?: number;
  probUp?: number;
  turnPoint?: 'peak' | 'trough' | null;
  reliableHorizon?: boolean;
}

/** Kronos 走查式自评估结果（POST /analysis/forecast/evaluate） */
export interface ForecastEvaluation {
  success: boolean;
  stockCode?: string;
  modelType?: string;
  lookback?: number;
  predLen?: number;
  sampleCount?: number;
  temperature?: number;
  maxSteps?: number;
  evalStride?: number;
  evaluatedSteps?: number;
  skippedSteps?: number;
  window?: { startDate?: string; endDate?: string };
  metrics?: {
    directionAccuracy?: number | null;
    nextDayHitRate?: number | null;
    nextDayMape?: number | null;
    nextDayMae?: number | null;
    overallMape?: number | null;
    overallBiasPct?: number | null;
    winRate?: number | null;
    avgGainPct?: number | null;
    avgLossPct?: number | null;
    profitFactor?: number | null;
    avgHoldReturnPct?: number | null;
    avgPredReturnPct?: number | null;
    avgEdgePct?: number | null;
    maxDrawdownPct?: number | null;
  };
  horizons?: Array<{
    horizon: number;
    mape?: number | null;
    mae?: number | null;
    biasPct?: number | null;
    coverage86?: number | null;
    coverage95?: number | null;
  }>;
  error?: string;
}

export interface ForecastQuality {
  consensusScore?: number;
  consensusDetail?: string;
  marketRegime?: string;
  regimeRiskLevel?: string;
  dataAnomalies?: string[];
  dataQualityScore?: number;
  reliableHorizon?: number;
  adjustedConfidence?: number;
  dataSource?: string;
}

/** Kronos 多维度预测剧本（三情景 + 关键价位 + 操作倾向） */
export interface ForecastScenario {
  keyLevels?: {
    support?: number[];
    resistance?: number[];
    predHigh?: number;
    predLow?: number;
    vwapEst?: number;
  };
  scenarios?: Array<{
    tag: string;
    label: string;
    prob?: number | null;
    target?: number | null;
    desc: string;
  }>;
  advice?: {
    bias: string;
    action: string;
    score: number;
    ui_climax?: boolean;
    reason: string;
    range?: { low: number; high: number };
  };
  reliability?: {
    reliableHorizon?: number;
    consensusScore?: number | null;
    marketRegime?: string;
    regimeRiskLevel?: string;
    dataSource?: string;
    note?: string;
  };
}

export interface ForecastResponse {
  success: boolean;
  stockCode?: string;
  stockName?: string;
  modelType?: string;
  historicalData?: ForecastKLineBar[];
  predictedData?: ForecastKLineBar[];
  summary?: ForecastSummary;
  quality?: ForecastQuality;
  scenario?: ForecastScenario;
  aiJudgment?: string;
  evaluation?: ForecastEvaluation;
  /** 预测来源分层：kronos(AI大模型) / engine(本系统量化引擎) / random(随机游走) / fallback(最简兜底) */
  engineTier?: 'kronos' | 'engine' | 'random' | 'fallback' | string;
  /** 本系统引擎 v3.x 信号快照（Tier 1 组合研判透传：评分/动作/偏置/climax 旗标） */
  engineSignal?: {
    score: number;
    ui_climax?: boolean;
    action?: string;
    actionCn?: string;
    bias?: string;
    confidence?: number;
    climaxFlags?: number;
    climaxDetail?: string;
    weeklyTrend?: string;
  };
  /** 降级原因（仅降级预测时存在） */
  degradedReason?: string;
  /** 本次预测实际采用的历史数据截止交易日 */
  asOfDate?: string;
  /** 预测生成时间（含时区） */
  generatedAt?: string;
  /** 下一交易日（预测区间首个交易日，跳过周末与节假日） */
  nextTradingDate?: string;
  dataFreshness?: ForecastSummary['dataFreshness'];
  /**
   * 本交易日（今天）的预测四价：来自上一交易日收盘后生成的全量四价 / 次日预测台账。
   * 盘中锚点未收盘时次日预测被拦截，未分析个股（无评分快照）用它展示「今天该有的四价」。
   */
  todayPrediction?: {
    open?: number | null;
    high?: number | null;
    low?: number | null;
    close?: number | null;
    prevClose?: number | null;
    targetDate?: string | null;
    asOfDate?: string | null;
    source?: string | null;
  } | null;
  /** 原始模型推理参数：请求值、实际生效值与质量下限调整 */
  inferenceParams?: {
    requested?: {
      lookback?: number;
      predLen?: number;
      temperature?: number;
      topP?: number;
      sampleCount?: number;
    };
    effective?: {
      lookback?: number;
      predLen?: number;
      temperature?: number;
      topP?: number;
      sampleCount?: number;
    };
    adjustments?: Record<string, { requested?: number; effective?: number; reason?: string }>;
  } | null;
  error?: string;
}


export interface MarketReviewRequest {
  sendNotification?: boolean;
  reportLanguage?: ReportLanguage;
}

export interface MarketReviewAccepted {
  status: 'accepted';
  message: string;
  sendNotification: boolean;
  traceId?: string;
  taskId?: string;
}

// ============ Report Types ============

export type ReportLanguage = 'zh' | 'en' | 'ko';

export type MarketPhaseValue =
  | 'premarket'
  | 'intraday'
  | 'lunch_break'
  | 'closing_auction'
  | 'postmarket'
  | 'non_trading'
  | 'unknown';

export interface MarketPhaseSummary {
  market?: string | null;
  phase: MarketPhaseValue;
  marketLocalTime?: string | null;
  sessionDate?: string | null;
  effectiveDailyBarDate?: string | null;
  isTradingDay?: boolean | null;
  isMarketOpenNow?: boolean | null;
  isPartialBar?: boolean | null;
  minutesToOpen?: number | null;
  minutesToClose?: number | null;
  triggerSource?: string | null;
  analysisIntent?: string | null;
  warnings: string[];
}

/** Report metadata */
export interface ReportMeta {
  id?: number;  // Analysis history record ID, present for persisted reports
  queryId: string;
  stockCode: string;
  stockName: string;
  reportType: ReportType;
  reportLanguage?: ReportLanguage;
  createdAt: string;
  currentPrice?: number;
  changePct?: number;
  modelUsed?: string;  // Display-only model snapshot from persisted history; not used for runtime model selection
  marketPhaseSummary?: MarketPhaseSummary | null;
}

/** Sentiment label */
export type SentimentLabel =
  | '极度悲观'
  | '悲观'
  | '中性'
  | '乐观'
  | '极度乐观'
  | 'Very Bearish'
  | 'Bearish'
  | 'Neutral'
  | 'Bullish'
  | 'Very Bullish'
  | '매우 비관'
  | '비관'
  | '중립'
  | '낙관'
  | '매우 낙관';

export type DecisionAction = 'buy' | 'add' | 'hold' | 'reduce' | 'sell' | 'watch' | 'avoid' | 'alert';

/** Report summary section */
export interface ReportSummary {
  analysisSummary: string;
  operationAdvice: string;
  action?: DecisionAction | null;
  actionLabel?: string | null;
  trendPrediction: string;
  sentimentScore: number;
  sentimentLabel?: SentimentLabel;
}

export interface ReportStrategy {
  idealBuy?: string;
  secondaryBuy?: string;
  stopLoss?: string;
  takeProfit?: string;
  riskControls?: Record<string, string>;
}

export type ComprehensiveDirection = 'bullish' | 'bearish' | 'neutral' | 'unknown';
export type ComprehensiveStatus = 'available' | 'partial' | 'stale' | 'unavailable';

export interface ComprehensiveAnalysisDimension {
  key: string;
  label: string;
  score?: number | null;
  direction: ComprehensiveDirection;
  directionLabel?: string;
  status: ComprehensiveStatus;
  summary: string;
  sources: string[];
  evidence: string[];
  warnings: string[];
}

export interface ComprehensiveAnalysisRecommendation {
  action: 'buy' | 'add' | 'hold' | 'reduce' | 'sell' | 'watch' | 'avoid' | 'alert';
  label: string;
  score?: number | null;
  confidence: 'high' | 'medium' | 'low' | string;
  confidenceLabel?: string;
  position: string;
  thesis: string;
  entryStrategy: string;
  exitStrategy: string;
  hardVetoes: string[];
}

export interface ComprehensiveAnalysisData {
  version: string;
  generatedAt?: string;
  overall: {
    score?: number | null;
    direction: ComprehensiveDirection;
    directionLabel?: string;
    confidence: string;
    confidenceLabel?: string;
    coverage: number;
    availableDimensions: number;
    totalDimensions: number;
    summary: string;
  };
  dimensions: Record<string, ComprehensiveAnalysisDimension>;
  recommendation: ComprehensiveAnalysisRecommendation;
  dataAlignment: {
    status: ComprehensiveStatus;
    sources: string[];
    warnings: string[];
    missingDimensions: string[];
  };
}

export interface RelatedBoard {
  name: string;
  code?: string;
  type?: string;
}

export interface SectorRankingItem {
  name: string;
  code?: string;
  changePct?: number;
  source?: string;
  updatedAt?: string;
}

export interface SectorRankings {
  top?: SectorRankingItem[];
  bottom?: SectorRankingItem[];
}

export interface MarketReviewPayloadSection {
  key?: string;
  title: string;
  markdown: string;
}

export interface MarketReviewIndex {
  code: string;
  name: string;
  current?: number;
  change?: number;
  changePct?: number;
  open?: number;
  high?: number;
  low?: number;
  volume?: number;
  amount?: number;
  amplitude?: number;
}

export interface MarketReviewBreadth {
  upCount?: number;
  downCount?: number;
  flatCount?: number;
  limitUpCount?: number;
  limitDownCount?: number;
  totalAmount?: number;
  turnoverUnit?: string;
}

export interface MarketReviewPayload {
  version?: number;
  kind?: 'market_review' | string;
  region?: string;
  language?: ReportLanguage | string;
  title?: string;
  rootTitle?: string;
  generatedAt?: string;
  date?: string;
  marketScope?: string;
  marketLight?: Record<string, unknown>;
  breadth?: MarketReviewBreadth;
  indices?: MarketReviewIndex[];
  sectors?: SectorRankings;
  concepts?: SectorRankings;
  news?: Array<Record<string, unknown>>;
  sections?: MarketReviewPayloadSection[];
  markets?: Record<string, MarketReviewPayload>;
  markdownReport?: string;
  /** 复盘时点：pre_open=开盘前研判 / post_close=收盘后复盘 */
  reviewSession?: 'pre_open' | 'post_close' | string;
  /** 时点展示文案（后端本地化） */
  reviewSessionLabel?: string;
  /** 数据采集时刻（ISO 8601，北京时间） */
  collectedAt?: string;
}

export type AnalysisContextPackBlockStatus =
  | 'available'
  | 'missing'
  | 'not_supported'
  | 'fallback'
  | 'stale'
  | 'estimated'
  | 'partial'
  | 'fetch_failed';

export interface AnalysisContextPackOverviewSubject {
  code: string;
  stockName?: string | null;
  market?: string | null;
}

export interface AnalysisContextPackOverviewBlock {
  key: string;
  label: string;
  status: AnalysisContextPackBlockStatus;
  source?: string | null;
  warnings: string[];
  missingReasons: string[];
}

export interface AnalysisContextPackOverviewCounts {
  available: number;
  missing: number;
  notSupported: number;
  fallback: number;
  stale: number;
  estimated: number;
  partial: number;
  fetchFailed: number;
}

export interface AnalysisContextPackOverviewMetadata {
  triggerSource?: string | null;
  newsResultCount?: number | null;
}

export type AnalysisContextPackDataQualityLevel = 'good' | 'usable' | 'limited' | 'poor';

export interface AnalysisContextPackOverviewDataQuality {
  overallScore?: number | null;
  level?: AnalysisContextPackDataQualityLevel | null;
  blockScores: Record<string, number>;
  limitations: string[];
}

export interface AnalysisContextPackOverview {
  packVersion: string;
  createdAt?: string | null;
  subject: AnalysisContextPackOverviewSubject;
  blocks: AnalysisContextPackOverviewBlock[];
  counts: AnalysisContextPackOverviewCounts;
  dataQuality?: AnalysisContextPackOverviewDataQuality | null;
  warnings: string[];
  metadata: AnalysisContextPackOverviewMetadata;
}

export interface SignalAttribution {
  technical_indicators?: number;
  news_sentiment?: number;
  fundamentals?: number;
  market_conditions?: number;
  global_market_impact?: number;
  macro_risk_alignment?: number;
  strongest_bullish_signal?: string;
  strongest_bearish_signal?: string;
}

export interface AnalysisDashboard {
  signal_attribution?: SignalAttribution;
  // Other fields can be added here if needed
}

/** Details section */
export interface ReportDetails {
  newsContent?: string;
  rawResult?: Record<string, unknown> & { dashboard?: AnalysisDashboard };
  contextSnapshot?: Record<string, unknown> & { marketReviewPayload?: MarketReviewPayload };
  analysisContextPackOverview?: AnalysisContextPackOverview | null;
  financialReport?: Record<string, unknown>;
  dividendMetrics?: Record<string, unknown>;
  belongBoards?: RelatedBoard[];
  sectorRankings?: SectorRankings;
  conceptRankings?: SectorRankings;
}

/** Full analysis report */
export interface AnalysisReport {
  meta: ReportMeta;
  summary: ReportSummary;
  strategy?: ReportStrategy;
  comprehensiveAnalysis?: ComprehensiveAnalysisData | null;
  details?: ReportDetails;
}

// ============ Analysis Result Types ============

export type RunDiagnosticStatus = 'normal' | 'degraded' | 'failed' | 'unknown';

export type RunDiagnosticComponentStatus =
  | 'ok'
  | 'degraded'
  | 'failed'
  | 'unknown'
  | 'not_configured'
  | 'skipped';

export interface RunDiagnosticComponent {
  key: string;
  label: string;
  status: RunDiagnosticComponentStatus;
  message: string;
  details?: Record<string, unknown>;
}

export interface RunDiagnosticSummary {
  traceId?: string;
  taskId?: string;
  queryId?: string;
  stockCode?: string;
  triggerSource?: string;
  status: RunDiagnosticStatus;
  statusLabel: string;
  reason: string;
  components: Record<string, RunDiagnosticComponent>;
  copyText: string;
}

/** Sync analysis response */
export interface AnalysisResult {
  queryId: string;
  traceId?: string;
  stockCode: string;
  stockName: string;
  report: AnalysisReport;
  diagnosticSummary?: RunDiagnosticSummary;
  createdAt: string;
}

/** Async task accepted response */
export interface TaskAccepted {
  taskId: string;
  traceId?: string;
  status: 'pending' | 'processing';
  message?: string;
  analysisPhase?: AnalysisPhase;
}

export interface BatchTaskAcceptedItem {
  taskId: string;
  traceId?: string;
  stockCode: string;
  status: 'pending' | 'processing';
  message?: string;
  analysisPhase?: AnalysisPhase;
}

export interface BatchDuplicateTaskItem {
  stockCode: string;
  existingTaskId: string;
  message: string;
}

export interface BatchTaskAcceptedResponse {
  accepted: BatchTaskAcceptedItem[];
  duplicates: BatchDuplicateTaskItem[];
  message: string;
}

export type AnalyzeAsyncResponse = TaskAccepted | BatchTaskAcceptedResponse;

export type AnalyzeResponse = AnalysisResult | AnalyzeAsyncResponse;

/** Task status */
export interface TaskStatus {
  taskId: string;
  traceId?: string;
  status: 'pending' | 'processing' | 'completed' | 'failed' | 'cancel_requested' | 'cancelled';
  progress?: number;
  result?: AnalysisResult;
  marketReviewReport?: string;
  marketReviewPayload?: MarketReviewPayload;
  error?: string;
  stockName?: string;
  originalQuery?: string;
  selectionSource?: string;
  analysisPhase?: AnalysisPhase | null;
  skills?: string[];
}

/** Task details used by task list and SSE events */
export interface TaskInfo {
  taskId: string;
  traceId?: string;
  stockCode: string;
  stockName?: string;
  status: 'pending' | 'processing' | 'completed' | 'failed' | 'cancel_requested' | 'cancelled';
  progress: number;
  message?: string;
  reportType: string;
  createdAt: string;
  startedAt?: string;
  completedAt?: string;
  error?: string;
  originalQuery?: string;
  selectionSource?: string;
  analysisPhase?: AnalysisPhase;
  skills?: string[];
}

/** Task list response */
export interface TaskListResponse {
  total: number;
  pending: number;
  processing: number;
  tasks: TaskInfo[];
}

/** Duplicate task error response */
export interface DuplicateTaskError {
  error: 'duplicate_task';
  message: string;
  stockCode: string;
  existingTaskId: string;
}

// ============ History Types ============

/** History item summary */
export interface HistoryItem {
  id: number;  // Record primary key ID, always present for persisted history items
  queryId: string;  // Linked analysis query ID
  stockCode: string;
  stockName?: string;
  reportType?: ReportType;
  trendPrediction?: string;
  analysisSummary?: string;
  sentimentScore?: number;
  operationAdvice?: string;
  action?: DecisionAction | null;
  actionLabel?: string | null;
  currentPrice?: number;
  changePct?: number;
  volumeRatio?: number;
  turnoverRate?: number;
  modelUsed?: string;  // Display-only model snapshot from persisted history; runtime provider/model/base URL still come from analyzer configuration
  marketPhaseSummary?: MarketPhaseSummary | null;
  sectors?: SectorRankings | null;
  createdAt: string;
}

export type StockHistoryRange = 'all' | '30d' | '90d';

export interface StockHistoryFilters {
  range: StockHistoryRange;
  model: string;
  sort: 'desc' | 'asc';
}

/** History list response */
export interface HistoryListResponse {
  total: number;
  page: number;
  limit: number;
  items: HistoryItem[];
}

/** News item */
export interface NewsIntelItem {
  title: string;
  snippet: string;
  url: string;
}

/** News response */
export interface NewsIntelResponse {
  total: number;
  items: NewsIntelItem[];
}

/** History filter parameters */
export interface HistoryFilters {
  stockCode?: string;
  reportType?: ReportType;
  startDate?: string;
  endDate?: string;
}

/** History pagination parameters */
export interface HistoryPagination {
  page: number;
  limit: number;
}

// ============ Stock Bar Types ============

export interface StockBarItem {
  id: number;
  stockCode: string;
  stockName?: string;
  reportType?: string;
  sentimentScore?: number;
  operationAdvice?: string;
  action?: DecisionAction | null;
  actionLabel?: string | null;
  analysisCount: number;
  lastAnalysisTime?: string;
  modelUsed?: string;
  industry?: string;
  marketPhaseSummary?: MarketPhaseSummary | null;
  /**
   * 公共池条目（本账户没有这条记录）：`id` 取负（池行 id 的相反数），
   * 点开要走"读池"而不是 `/history/{id}`；卡面上也会标一个「公共池」角标。
   */
  poolOnly?: boolean;
  /** 池条目的来源：user=别的账户分析完写回 / warmup=池预热 / backfill=历史回填 */
  poolSource?: string | null;
  /**
   * 本账户有记录、但**公共池里那份更新**时，池报告的生成时间。
   *
   * 只在真正更新时才有值（卡面据此显示「池↻更新」小标）；卡片的点击行为不变（仍看本账户这份），
   * "要不要改成直接看更新的那份"是产品口径，留给用户定（2026-10-17 用户诉求 ④）。
   */
  poolNewerAt?: string | null;
}

export interface StockBarResponse {
  total: number;
  items: StockBarItem[];
}

// ============ Error Types ============

export interface ApiError {
  error: string;
  message: string;
  detail?: Record<string, unknown>;
}

// ============ Helper Functions ============

/** Get sentiment label by score */
export const getSentimentLabel = (score: number, language: ReportLanguage = 'zh'): SentimentLabel => {
  if (language === 'en') {
    if (score <= 20) return 'Very Bearish';
    if (score <= 40) return 'Bearish';
    if (score <= 60) return 'Neutral';
    if (score <= 80) return 'Bullish';
    return 'Very Bullish';
  }
  if (language === 'ko') {
    if (score <= 20) return '매우 비관';
    if (score <= 40) return '비관';
    if (score <= 60) return '중립';
    if (score <= 80) return '낙관';
    return '매우 낙관';
  }
  if (score <= 20) return '极度悲观';
  if (score <= 40) return '悲观';
  if (score <= 60) return '中性';
  if (score <= 80) return '乐观';
  return '极度乐观';
};

/** Get sentiment color by score */
export const getSentimentColor = (score: number): string => {
  if (score <= 20) return palette('red-09'); // red-500
  if (score <= 40) return palette('orange-11'); // orange-500
  if (score <= 60) return palette('amber-01'); // yellow-500
  if (score <= 80) return palette('green-10'); // green-500
  return palette('green-05'); // emerald-500
};
