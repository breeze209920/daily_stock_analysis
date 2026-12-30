/**
 * 甲乙综合评分 API（/api/v1/jiayi-score）
 *
 * 评分快照由后端后台任务批量预计算并落盘，接口只读缓存（毫秒级）；
 * 前端按约定用 SWR 定时刷新，即可同时看到「实时更新」与「数据时间」。
 * 约定：请求参数按后端要求传查询串，响应经 toCamelCase 转为 camelCase。
 */
import type { FusionAttribution } from '../types/analysis';
import apiClient from './index';
import { toCamelCase } from './utils';

// 单一来源：fusion 归因结构与 ForecastSummary.nextDayFusion 共用同一接口。
export type { FusionAttribution } from '../types/analysis';

const BASE = '/api/v1/jiayi-score';

/** 上涨潜力评级：A 强 / B 较强 / C 一般 / D 偏弱（与后端 RATING_BANDS 对应） */
export type JiayiRating = 'A' | 'B' | 'C' | 'D';

/** 四个评分维度：预测面 / 技术面 / 资金面 / 基本面 */
export type JiayiDimensionKey = 'prediction' | 'technical' | 'capital' | 'fundamental';

/** 维度展示顺序（与后端 DIMENSION_LABELS 一致，避免各处硬编码） */
export const JIAYI_DIMENSION_ORDER: JiayiDimensionKey[] = [
  'prediction',
  'technical',
  'capital',
  'fundamental',
];

export const JIAYI_DIMENSION_LABELS: Record<JiayiDimensionKey, string> = {
  prediction: '预测面',
  technical: '技术面',
  capital: '资金面',
  fundamental: '基本面',
};

/** 实时动态三价（属于**当前交易日**，与固定预测的目标交易日可能不同日） */
export interface JiayiLiveDynamic {
  /** 当日开盘价（09:25 集合竞价后确定，之后不再变化） */
  open: number | null;
  high: number | null;
  low: number | null;
  /** 最新价；收盘后即当日收盘价（动态收盘） */
  last: number | null;
  prevClose: number | null;
  changePct: number | null;
  /** 当日均价（VWAP），预估收盘的锚 */
  vwap: number | null;
  /** 连续竞价进度 0~1 */
  sessionProgress: number | null;
  /** 动态预估收盘价（口径见 closeEstimateMethod） */
  closeEstimate: number | null;
  /** vwap_to_last / open_to_last / auction_open / closed / last_only / unavailable */
  closeEstimateMethod: string | null;
  closeEstimateNote: string | null;
  tradeDate: string | null;
  updatedAt: string | null;
  staleSeconds: number | null;
  dataSource: string | null;
  /** 市场阶段：premarket/intraday/lunch_break/postmarket/non_trading */
  session?: string | null;
  /** 快照与固定预测是否同交易日、同前收尺度；false 时不得当当日终值 */
  quoteAligned?: boolean | null;
  /** 对齐守卫标记：date_mismatch / anchor_mismatch / quote_date_unknown / premarket_closed_claim / stale */
  alignmentFlags?: string[];
  /** trade_date 推导来源：provider_timestamp / intraday_clock / effective_trading_date / clock */
  quoteDateSource?: string | null;
}

/** 当天涨跌预判（以动态预估收盘对昨收的偏离为准；不是固定预测） */
/** 「最近 3 期」预测精度摘要（后端按全市场最近 3 个目标日统计） */
export interface FourPriceRecentAccuracy {
  /** 参与统计的期数（最近 N 个目标日，默认 3；台账不足时为实际天数） */
  periods: number;
  /** 参与统计的目标日（倒序，最新在前） */
  targetDates?: string[];
  /** 已核对并参与精度统计的期数 */
  verified: number;
  /** 有预测但还没回填实际值的期数 */
  pending: number;
  /** 停牌/退市等无法核对的期数 */
  unavailable?: number;
  /** 除权/行情错位被剔除出精度统计的期数 */
  excludedQuality?: number;
  /** 四档定级计数（未核对的期数不计入） */
  grades?: Partial<Record<'精准' | '标准' | '偏离' | '错误', number>> | null;
  /** 收盘价 MAPE（%），无已核对样本时为 null */
  mapeClosePct?: number | null;
  /** 收盘偏离 ≤1% 的命中率（%），无已核对样本时为 null */
  hit1Pct?: number | null;
  /** 收盘落在预测区间 [rangeLow, rangeHigh] 的比例（%），无区间样本时为 null */
  rangeCoveragePct?: number | null;
}

/** 「四价强弱榜」的一行：预测四价 + 预期涨跌幅（口径见后端 ledger_four_price_rank） */
export interface FourPriceRankItem {
  stockCode: string;
  stockName: string | null;
  anchorClose: number | null;
  expectedClose: number | null;
  /** 预期涨跌幅（%）= (预测收盘 − 锚定价) / 锚定价 */
  expectedPct: number | null;
  /** 预测开盘 / 最高 / 最低 / 收盘各自相对锚定价的涨幅（%） */
  expectedOpenPct?: number | null;
  expectedHighPct?: number | null;
  expectedLowPct?: number | null;
  expectedClosePct?: number | null;
  /** 同日路径：预测收盘相对预测开盘 / 预测最低（%） */
  openToClosePct?: number | null;
  lowToClosePct?: number | null;
  /** 低→收 × 可成交概率（%）：“低→收”榜单的可成交性参考，不参与名次（名次按原始 lowToClosePct） */
  lowToCloseAdjPct?: number | null;
  /** 可成交概率 0~1（预测最低价当日被打到的概率），加权值派生用 */
  fillProb?: number | null;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  amplitudePct: number | null;
  probUp: number | null;
  /**
   * 历史台账行的来源档位标注，不代表当前可切换口径：engine（确定性引擎）/
   * kronos（面板，历史分层实测 close MAPE 4.9%、高低包住率 38%）/
   * random（随机游走基线）/ fallback（没有全市场量化快照的次新/北交所票）/
   * None（台账未写档位）。当前预测来源口径由 FORECAST_ENGINE_MODE 单选严格决定。
   */
  engineTier: string | null;
  targetDate: string | null;
  predictedAt: string | null;
  /** 已有实际值时的事后偏差（历史目标日才有） */
  devClosePct?: number | null;
  devHighPct?: number | null;
  devLowPct?: number | null;
  /** 该股最近 3 期的预测精度摘要；台账里没有记录时为 null */
  recentAccuracy?: FourPriceRecentAccuracy | null;
  /** 三条涨幅各自的全样本百分位（0~100）：同一份全量样本上归一，可跨排序依据对照 */
  pctPrevClose?: number | null;
  pctOpenToClose?: number | null;
  pctLowToClose?: number | null;
  /** 综合强度 = 可用涨幅百分位的等权平均（0~100）；缺字段的依据不参与 */
  compositeScore?: number | null;
  /** 综合名次（1 起，按 compositeScore 降序，在全量样本内排名） */
  compositeRank?: number | null;
}

export type FourPriceSelfCheckLevel = 'ok' | 'warn' | 'fail';

/** 历史档位过滤契约（前端固定 all）：all=全收并带来源徽标；strict=只要引擎/面板两档。
 * 与系统预测来源口径无关——来源由 FORECAST_ENGINE_MODE 单选严格决定。 */
export type FourPriceTier = 'all' | 'strict' | 'kronos';

export interface FourPriceSelfCheckItem {
  key: string;
  /** 检查项名称（样本量 / 写入时序 / 新鲜度 / 写入跨度 / 归一化行 / 字段完整性 / 价格合理性 / 极值分布 / 档位构成） */
  label: string;
  level: FourPriceSelfCheckLevel;
  /** 可读细节（含具体数字，便于人工核对） */
  detail: string;
}

/**
 * 样本 / 台账自检（后端算好回传，前端只展示，不另算一套口径）。
 *
 * 存在的意义：榜单口径是"每只票只取最新一次写入 + 剔除不可用行"，一旦某次全量只跑了一半、
 * 混了隔夜批次或字段大量缺失，排名照样会输出（只是悄悄不可信）。这里把前置条件逐条量化。
 */
export interface FourPriceSelfCheck {
  status: FourPriceSelfCheckLevel;
  checkedAt: string;
  summary: string;
  cohortSize: number;
  rawRows: number;
  usableRows: number;
  prevTargetDate: string | null;
  prevCohortSize: number | null;
  checks: FourPriceSelfCheckItem[];
}

/**
 * 全市场分布 + 榜单聚合。
 *
 * 字段全部由后端算好：榜单只回传前 N 行，前端拿不到全市场分布；若前端按另一口径重算，
 * 口径切换后分布会与名次错位（低→收 名次按可成交概率加权，展示值却是原始涨幅）。
 */
export interface FourPriceRankStats {
  /** 统计所用排序口径（与 FourPriceRank.basis 一致） */
  basis: FourPriceRankBasis;
  /**
   * 涨/跌/平的统计口径，恒为 `prev_close`（次日预测方向），与 `basis` 无关：
   * 低→收 天然恒正，按它统计会得到「涨 100%」的假宽度。
   * 旧后端不返回该字段时，前端按 `prev_close` 处理。
   */
  breadthBasis?: FourPriceRankBasis;
  /** 参与统计的只数（= rankedSize） */
  n: number;
  /** 涨/跌/平固定按「前收→收」：低→收 天然恒正，按它统计会得到「涨 100%」的假宽度 */
  up: number;
  down: number;
  flat: number;
  /** 当前口径的分布：中位 / 均值 / p10 / p90（%） */
  medianPct: number | null;
  meanPct: number | null;
  p10Pct: number | null;
  p90Pct: number | null;
  /** 与口径无关的旁路读数：低→收中位（%）、可成交概率中位（0~1）、预测振幅中位（%） */
  lowToCloseMedianPct: number | null;
  fillProbMedian: number | null;
  /** 振幅优先取台账值；引擎档该列为空时由预测高/低与锚点现算 */
  amplitudeMedianPct: number | null;
  /** 档位构成：engine / kronos / fallback（兜底 + 未标档） */
  tierCounts: Record<string, number>;
  /** 榜单聚合只统计本次实际回传的前 N 行 */
  topN: number;
  gainersMedianPct: number | null;
  gainersMeanPct: number | null;
  losersMedianPct: number | null;
  losersMeanPct: number | null;
  /** 涨榜中位 − 全市场中位（pp）：>0 说明榜头强于市场中枢，而不是全市场普涨 */
  gainersExcessPct: number | null;
  /** 涨榜中位 / 全市场中位；全市场中位 ≤ 0 时无意义，为 null */
  gainersMultiple: number | null;
}

export interface FourPriceRank {
  targetDate: string | null;
  asOf: string | null;
  /** 参与排名的标的数（同名重复写入只算最新一次） */
  cohortSize: number;
  /**
   * 全市场分布 + 榜单聚合（后端在**当前 basis 的同一批可排名行**上算好，前端只展示）。
   *
   * 与名次同源：中位/分位、榜单中位取当前排序口径的字段；涨/跌/平例外，恒按
   * `breadthBasis`（前收→收）统计。低→收中位、可成交概率中位、振幅中位是与口径
   * 无关的旁路读数，用来判断"低点整体挂得深不深"。
   */
  stats?: FourPriceRankStats | null;
  /** 历史档位过滤结果：all（全收）/ strict（已剔除兜底、未标档）；不是预测来源口径 */
  tier?: FourPriceTier | null;
  /** 本次榜单的排序依据（四种之一，均基于同一预测来源口径与同一份全量样本） */
  basis?: FourPriceRankBasis | null;
  /**
   * 实际参与排名的只数（排除排序依据缺失的行，如缺预测开盘）。
   *
   * 与 `cohortSize` 的差值 = 该口径下无法排名（字段缺失）的只数，用于核对覆盖率。
   */
  rankedSize?: number | null;
  /** 本次生效的精度口径：all=全收；high=只保留近 3 期准确率/精准率都达标的票 */
  accuracy?: FourPriceAccuracyFilter | null;
  /** 高精度门槛说明（后端下发），面板直接展示，避免前端另写一套口径 */
  accuracyRule?: string | null;
  /** 高精度过滤剔除的只数（可排名样本里不达标的部分） */
  accuracyExcluded?: number | null;
  /** 高精度过滤后仍可排名的只数（开启过滤时有意义） */
  accuracyFilteredSize?: number | null;
  /** 该目标日里被 strict 口径排除掉的只数（兜底 + 未标档） */
  excludedFallback?: number | null;
  /** 全市场分母（全量四价文件声明的 universe）；文件缺失时为 0 */
  universeSize?: number | null;
  /** 各口径的有效样本量（键为 prevClose/openToClose/lowToClose），用于说明百分位分母 */
  basisSizes?: Record<string, number> | null;
  /** 合并样本 / universe 的覆盖率（%）；universe 未知时为 null */
  coveragePct?: number | null;
  /** 台账里最新的目标日（可能只是盘中监控小批次） */
  latestLedgerTargetDate?: string | null;
  /** 回退时：台账最新日当前可用样本数（台账可用代码 ∪ 全量文件同目标日代码） */
  latestLedgerCohortSize?: number | null;
  /** 回退时：全市场覆盖门槛（universe×90%；universe 未知时取绝对下限） */
  latestLedgerThreshold?: number | null;
  /** 回退时：最新日批次完成进度（%，样本数 ÷ 门槛，封顶 100） */
  latestLedgerProgressPct?: number | null;
  /** 默认目标日是否因最新批次样本不足而回退到最近的全市场批次 */
  targetDateFallback?: boolean | null;
  gainers: FourPriceRankItem[];
  losers: FourPriceRankItem[];
  caliber?: string;
  error?: string;
  /**
   * 台账不可用的语义码：ledger_missing（尚未生成/结构未初始化）、
   * ledger_corrupt（文件损坏）、ledger_unreadable（打不开）、ledger_query_failed（读失败）。
   * 缺失时按通用「读取失败」处理。
   */
  errorCode?: string;
  /** 样本 / 台账自检结果 */
  selfCheck?: FourPriceSelfCheck | null;
}

export type FourPriceRankBasis =
  | 'prev_close'
  | 'open_to_close'
  | 'low_to_close'
  /** 三口径百分位等权平均（0~100）：与单口径榜共用同一份全量样本，可跨口径比较 */
  | 'composite';

/**
 * 精度口径：`all` 全收；`high` 只要近 3 期「准确率 + 精准率」都达标的票。
 *
 * 门槛由后端下发（`FourPriceRank.accuracyRule`），前端只负责展示，
 * 避免「面板说一套、后端筛一套」。
 */
export type FourPriceAccuracyFilter = 'all' | 'high';

/**
 * 「四价强弱榜」：从生产台账里取四价最优涨幅 / 最差跌幅前 N。
 *
 * 榜单名固定为「四价强弱榜」（替代原先通用的"台账选股"）。数据只读台账，
 * 每只票只取最新一次写入；默认取最近一个达到全市场覆盖的目标日（跳过盘中监控小批次），
 * 可显式传 targetDate 回看。
 */
export const getFourPriceRank = async (
  params: {
    targetDate?: string;
    limit?: number;
    tier?: FourPriceTier;
    basis?: FourPriceRankBasis;
    accuracy?: FourPriceAccuracyFilter;
  } = {},
): Promise<FourPriceRank> => {
  const { data } = await apiClient.get('/api/v1/jiayi-score/four-price-rank', {
    params: {
      ...(params.targetDate ? { target_date: params.targetDate } : {}),
      ...(params.limit ? { limit: params.limit } : {}),
      ...(params.tier && params.tier !== 'all' ? { tier: params.tier } : {}),
      ...(params.basis ? { basis: params.basis } : {}),
      ...(params.accuracy && params.accuracy !== 'all' ? { accuracy: params.accuracy } : {}),
    },
    silent: true,
  });
  // 后端返回 snake_case（`stock_code` / `expected_pct` …），与其它端点一致走 toCamelCase
  // —— 漏了这一步，榜单里每行的 `stockCode/expectedPct` 都会是 undefined（静默空榜）。
  return toCamelCase<FourPriceRank>(data);
};

/**
 * 「四价强弱榜」**全量**导出（CSV）的下载地址。
 *
 * 为什么需要它：列表接口的 `limit` 上限是 50（面板只展示前 5 / 后 5），而"想看全量
 * 5000+ 只的预期涨跌、自己排序或按档位过滤"只能靠导出。口径与 `getFourPriceRank`
 * 完全一致（后端同一段 SQL / 同一个 `_row_to_item`），不另算一套。
 */
export const fourPriceRankCsvUrl = (
  targetDate?: string | null,
  tier?: FourPriceTier | null,
  basis?: FourPriceRankBasis | null,
  accuracy?: FourPriceAccuracyFilter | null,
): string => {
  const params = new URLSearchParams();
  if (targetDate) params.set('target_date', targetDate);
  if (tier && tier !== 'all') params.set('tier', tier);
  // 默认口径（前收→收）不写进 URL，保持旧下载链接契约不变
  if (basis && basis !== 'prev_close') params.set('basis', basis);
  if (accuracy && accuracy !== 'all') params.set('accuracy', accuracy);
  const query = params.toString();
  return `/api/v1/jiayi-score/four-price-rank.csv${query ? `?${query}` : ''}`;
};

export interface JiayiTodayBias {
  label: 'up' | 'down' | 'flat' | 'unknown';
  changePct: number | null;
  strength: 'strong' | 'weak' | null;
  basis: string | null;
  note: string | null;
  /** 剩余时段波动（%，随机游走口径）：给「预估涨跌」一个量级，而不是只有一个点估计 */
  sigmaRemainingPct?: number | null;
  /** 「收在昨收之上」的正态近似概率（0~1）；缺剩余波动时不给（不是 0.5 兜底） */
  upProbability?: number | null;
  /** 预估收盘的 ±1σ 区间 [低, 高] */
  closeBand?: [number, number] | null;
  /** 概率/波动的口径说明 */
  uncertaintyNote?: string | null;
}

/**
 * 当日四价的**实时预测**（随行情刷新）——与「收盘后生成、当天不再变」的固定预测是两回事。
 *
 * 口径：开盘=集合竞价结果（已确定）；最高/最低=以固定预测的当日振幅为基准、按剩余时段
 * 波动空间从现价向两侧铺开并与已实现极值取包络（收盘时收敛到实际值）；收盘=动态预估。
 */
export interface JiayiDynamicForecast {
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  /** 剩余时段的波动空间（价位单位；收盘后为 null） */
  remainingExtent: number | null;
  /** 当日振幅估计（= 全天最高−最低的预期值）；盘前退回固定区间宽度 */
  amplitude?: number | null;
  /** intraday = 已实现振幅外推；fixed_band = 盘前借用固定区间；change_only = 涨跌幅兜底 */
  amplitudeSource?: 'intraday' | 'intraday_big_move' | 'fixed_band' | 'change_only' | 'none' | string;
  /** 现价相对固定预测区间的位置：inside / above / below（跑出区间时只作对照） */
  breakout?: { position?: string | null; note?: string | null } | null;
  /** 连续竞价进度 0~1 */
  progress: number;
  /** remaining_vol = 按剩余时段收缩；closed = 已收盘取实际；last_only = 缺区间退化为已实现极值 */
  method: string;
  closed: boolean;
  /** 每格的口径说明（后端给，前端只展示，避免两处各写一套算法解释） */
  caliber: { open: string; high: string; low: string; close: string };
  /** 各动态预测点位的最新可信度（0~100，随行情、新鲜度与异常过滤变化） */
  confidence?: {
    open: number | null;
    high: number | null;
    low: number | null;
    close: number | null;
    overall: number;
    note: string;
  } | null;
  /** 后端 OHLC 顺序、涨跌停与价格边界守卫结果 */
  guard?: {
    ok: boolean;
    issues: string[];
    limitUp: number | null;
    limitDown: number | null;
  } | null;
  /** 异常行情过滤记录 */
  dataQuality?: {
    anomalyCount: number;
    anomalies: Array<{
      code: string;
      field: string;
      raw: unknown;
      adjusted: unknown;
    }>;
    guardOk: boolean;
    guardIssues: string[];
  } | null;
  /** 历史技术面校准参数（固定 Kronos 四价之外的实时层） */
  technicalAdjustment?: {
    available: boolean;
    calibrationSource?: 'ensemble' | 'technical' | 'none' | string;
    amplitudeMultiplier: number;
    directionalBias: number;
    closeBiasPct: number;
    closeCalibrated: boolean;
    note: string | null;
  } | null;
}

export interface JiayiTechnicalContext {
  available: boolean;
  reason?: string | null;
  source?: string;
  bars?: number;
  asOf?: string | null;
  generatedAt?: string | null;
  confidence?: number | null;
  rangeRegime?: string | null;
  signals?: string[];
  pattern?: {
    label: string;
    bias: number;
    bodyPct: number;
    upperShadowPct: number;
    lowerShadowPct: number;
  } | null;
  sentiment?: {
    score: number;
    label: string;
    consensus: number;
    volumeRatio: number | null;
  } | null;
  calibration?: {
    amplitudeMultiplier: number;
    directionalBias: number;
    closeBiasPct: number;
    reason: string;
  } | null;
  indicators?: {
    ma?: { ma5?: number | null; ma10?: number | null; ma20?: number | null; alignment?: string; label?: string };
    macd?: { dif?: number | null; dea?: number | null; hist?: number | null; status?: string; label?: string };
    rsi?: { value?: number | null; status?: string; label?: string };
    kdj?: { k?: number | null; d?: number | null; j?: number | null; status?: string; label?: string };
    boll?: {
      middle?: number | null;
      upper?: number | null;
      lower?: number | null;
      widthPct?: number | null;
      position?: number | null;
      status?: string;
    };
    atrPct?: number | null;
    rangeMedianPct?: number | null;
  } | null;
}

export interface JiayiMarketContext {
  available: boolean;
  score?: number | null;
  label?: string | null;
  coverage?: number | null;
  upRatioPct?: number | null;
  avgChangePct?: number | null;
  sentimentScore?: number | null;
  sentimentLabel?: string | null;
  externalPosture?: string | null;
  externalScore?: number | null;
  northboundNetBuyYi?: number | null;
  indexChangePct?: number | null;
  signals?: string[];
  reason?: string | null;
}

export interface JiayiIndustryContext {
  available: boolean;
  score?: number | null;
  label?: string | null;
  coverage?: number | null;
  level1Name?: string | null;
  level2Name?: string | null;
  changePct?: number | null;
  mainNetInflowYi?: number | null;
  marginNetBuyYi?: number | null;
  relativeStrengthPct?: number | null;
  reason?: string | null;
}

export interface JiayiEnsembleEvidence {
  key: 'prior' | 'technical' | 'industry' | 'market' | 'path' | string;
  layer: string;
  score: number | null;
  weight: number | null;
  contribution: number | null;
  available: boolean;
  detail: string;
}

export interface JiayiForecastContext {
  market?: JiayiMarketContext | null;
  industry?: JiayiIndustryContext | null;
  technical?: JiayiTechnicalContext | null;
  ensemble?: {
    available: boolean;
    label: string;
    regime: 'risk_on' | 'risk_off' | 'mixed' | string;
    score: number | null;
    rawScore: number | null;
    confidence: number;
    coverage: number | null;
    agreement: number | null;
    dispersion: number | null;
    weights: Record<string, number | null>;
    evidence: JiayiEnsembleEvidence[];
    dominantSignal?: JiayiEnsembleEvidence | null;
    summary: string;
    calibration?: {
      amplitudeMultiplier: number;
      directionalBias: number;
      closeBiasPct: number;
      reason: string;
    } | null;
  } | null;
  /** 五类因子 + 日内衍生特征的逐项贡献（因子明细，供核对与权重迭代） */
  contributions?: Array<{
    key: string;
    category: string;
    value: number | null;
    weight: number;
    contribution: number;
    detail: string;
  }>;
  dimensionHints?: Record<string, string>;
}

/** 动态预测四价 vs 固定预测的偏离（%） */
export interface JiayiDynamicCompare {
  openPct: number | null;
  highPct: number | null;
  lowPct: number | null;
  closePct: number | null;
  comparable: boolean;
}

/** 固定预测 × 实时动态的对照（仅在两者同交易日时给出数值） */
export interface JiayiLiveCompare {
  comparable: boolean;
  openPct: number | null;
  highPct: number | null;
  lowPct: number | null;
  lastPct: number | null;
  /** 实时价落在固定预测区间内的位置（%，可越界为负/超 100） */
  rangePositionPct: number | null;
  breached: 'above' | 'below' | null;
  bandCovered: boolean | null;
}

export interface JiayiLiveWarning {
  level: 'danger' | 'warn' | 'info';
  code: string;
  text: string;
}

/** 9:25 盘面重判（Open-anchored Rejudge）：开盘价为已实现事实，H/L/C 为条件估计 */
export interface JiayiRejudge {
  available?: boolean;
  version?: string;
  /** 9:25 / progress_25 / closed 等检查点标识 */
  checkpoint?: string | null;
  /** rejudge_v1 / rejudge_roll / closed */
  method?: string;
  progress?: number;
  openRealized?: boolean;
  closed?: boolean;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  prevClose?: number | null;
  gapPct?: number | null;
  expectedAmplitudePct?: number | null;
  amplitudePrice?: number | null;
  remainingExtent?: number | null;
  sigmaRemaining?: number | null;
  /** 先验失准门控：passed / failed / unavailable；weight ∈ {0, 0.25, 0.5} */
  gate?: {
    status?: string;
    weight?: number;
    gapErrPct?: number | null;
    recentMapePct?: number | null;
    reasons?: string[];
    note?: string | null;
  } | null;
  prior?: {
    used?: boolean;
    weight?: number;
    predOpen?: number | null;
    predHigh?: number | null;
    predLow?: number | null;
    predClose?: number | null;
  } | null;
  archetype?: {
    key?: string;
    label?: string;
    upFrac?: number;
    dnFrac?: number;
    driftFrac?: number;
    basis?: string;
  } | null;
  closeRangeP50?: [number, number] | null;
  closeRangeP80?: [number, number] | null;
  /** 重判置信度 0~1（证据等级与门控决定上限，代理竞价封顶 0.60） */
  confidence?: number | null;
  limitUp?: number | null;
  limitDown?: number | null;
  dataQuality?: {
    auction?: 'real' | 'proxy' | 'missing' | string;
    quoteFresh?: boolean;
    bidAskAvailable?: boolean;
    fundFlowAvailable?: boolean;
  } | null;
  caliber?: Record<string, string> | null;
  contributions?: Array<{ factor?: string; effect?: string; detail?: string }>;
  evidence?: Array<{
    key?: string;
    label?: string;
    level?: string;
    direction?: string;
    value?: string;
    text?: string;
  }>;
  notes?: string[];
}

export interface JiayiLiveMonitor {
  predictionStatus: 'ok' | 'unavailable';
  predictionTargetDate: string | null;
  liveAvailable: boolean;
  session: string;
  isTrading: boolean;
  dynamic: JiayiLiveDynamic;
  todayBias: JiayiTodayBias;
  compare: JiayiLiveCompare;
  /** 当日四价的实时预测（随行情刷新） */
  dynamicForecast?: JiayiDynamicForecast;
  /** 动态预测四价 vs 固定预测的偏离 */
  dynamicCompare?: JiayiDynamicCompare;
  /** 9:25 盘面重判段（可选）：未接入时为空，前端自动隐藏 */
  rejudge?: JiayiRejudge | null;
  /** 实时层使用的历史技术面上下文；不可用时不影响固定预测 */
  technicalContext?: JiayiTechnicalContext | null;
  /** 大盘、行业、个股技术与盘中路径的五层证据链 */
  forecastContext?: JiayiForecastContext | null;
  /** 计算引擎耗时与数据质量元信息 */
  engine?: {
    version?: string;
    computedAt?: string;
    computeMs?: number;
    quoteAgeMs?: number | null;
    outlierFilter?: string;
    guardOk?: boolean;
    /** 全链路计算耗时（ms），与 engine.computeMs 交叉核对 */
    pipelineLatencyMs?: number;
    /** 增量计算是否生效 */
    incremental?: boolean;
    /** ML 钩子是否参与（默认关闭） */
    mlActive?: boolean;
  } | null;
  /** 全链路实时处理元信息（数据源→特征→预测→打分→校验→风控→信号） */
  pipeline?: {
    latencyMs?: number | null;
    budgetMs?: number | null;
    budgetOk?: boolean | null;
    stages?: Array<{ key: string; label: string; status: string; latencyMs: number; detail: string }>;
    risk?: { passed: boolean; blockedBy?: string[] } | null;
    dedupKey?: string | null;
    version?: string;
  } | null;
  /** 回测 / 实盘有效性的区分结论（两套标准，见后端 validation_standards） */
  validation?: {
    mode?: string;
    backtestEffective?: boolean;
    liveEffective?: boolean;
    standards?: Record<string, unknown>;
    note?: string;
  } | null;
  /** 风控后输出的关注级信号（非下单指令） */
  signal?: {
    action?: string;
    label?: string;
    score?: number;
    confidence?: number;
    suppressed?: boolean;
    suppressedBy?: string[];
    isOrderInstruction?: boolean;
  } | null;
  warnings: JiayiLiveWarning[];
}

export interface JiayiLiveMonitorItem {
  stockCode: string;
  stockName?: string | null;
  prediction?: Record<string, unknown> | null;
  predictionTradeDate?: string | null;
  monitor: JiayiLiveMonitor;
}

export interface JiayiLiveMonitorResult {
  items: JiayiLiveMonitorItem[];
  missing: string[];
  fetchedAt: string | null;
}

/** 交易决策辅助模式：short=短线 T+2（下下个交易日）/ long=中长线 5~20 交易日 */
export type DecisionAssistMode = 'short' | 'long';

/** 决策辅助的目标情景四价（参考区间，不是收益承诺） */
export interface DecisionAssistTarget {
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  changePct: number | null;
  dateHint: string | null;
}

/** 决策辅助回执。诚实性契约：abstain/非 actionable 时 feasibility 必为 insufficient。 */
export interface DecisionAssist {
  available: boolean;
  code: string;
  mode: DecisionAssistMode;
  horizonDays: number;
  asOf: string | null;
  basePrice: number | null;
  target: DecisionAssistTarget;
  t1: Record<string, number | null> | null;
  holding: {
    horizonDays: number;
    scenarioCenter: number;
    scenarioLow: number;
    scenarioHigh: number;
    bandPct: number;
    note: string;
  } | null;
  /** 上涨概率，经实证标定钳制在 0.38~0.62（弱信号，非模型置信度） */
  upProbability: number;
  directionLabel: string;
  /** 方向是否可据以行动；false 时绝不显示任何买入倾向 */
  actionable: boolean;
  abstain: boolean;
  /** 情景区间相对基准价的偏离（%），参考值 */
  upsidePct: number | null;
  downsidePct: number | null;
  closeChangePct: number | null;
  rewardRiskRatio: number | null;
  /** watch=统计略占优可观察 / neutral=中性 / insufficient=数据不足以支持决策 */
  feasibility: 'watch' | 'neutral' | 'insufficient';
  feasibilityCn: string;
  reasons: string[];
  confidence: { level: string; score: number } | null;
  method: string | null;
  factors: Record<string, number | string> | null;
  disclaimer: string;
  source?: string;
  reason?: string;
  /** 日线断档检测明细：缺失最新交易日或相邻 K 线跳日时随降级回执返回 */
  dataGaps?: {
    ok?: boolean;
    stale?: boolean;
    missing_latest?: string[];
    internal_gaps?: string[];
    last_date?: string | null;
    expected_latest_date?: string | null;
  } | null;
}

/** 次日预测四价（甲乙K线分析口径；open/high/low/close 为融合后展示值，已按涨跌停裁剪） */
export interface JiayiPrediction {
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  prevClose: number | null;
  confidence: number | null;
  probUp: number | null;
  /** 校准前的原始上涨概率（%）；与 probUp 同源，便于区分「模型输出」与「校准结果」 */
  probRaw?: number | null;
  /** 概率校准口径：identity / isotonic:<version> */
  probCalibration?: string | null;
  /** L3 收盘区间（只考核覆盖率，与四价展示分离） */
  rangeLow?: number | null;
  rangeHigh?: number | null;
  /** 区间覆盖目标（0.8 = 80%） */
  rangeLevel?: number | null;
  rangeSource?: string | null;
  /** L4 全市场横截面相对强弱：只描述排名，不承诺方向 */
  relStrengthPct?: number | null;
  relStrengthRank?: number | null;
  relStrengthBand?: string | null;
  relStrengthN?: number | null;
  /**
   * L4 行业中性相对强弱：只在同一行业内比较，抵消板块普涨带来的整体偏强。
   * 组内样本不足或行业未收录时为 null（调用方整条不渲染）。
   */
  relStrengthIndustryPct?: number | null;
  relStrengthIndustryRank?: number | null;
  relStrengthIndustryBand?: string | null;
  relStrengthIndustryN?: number | null;
  relStrengthIndustryName?: string | null;
  changePct: number | null;
  /**
   * panel = Kronos 大模型面板口径；engine = 本地确定性引擎口径；
   * listing-prior = 新股统计先验（上市 1~19 个交易日、日线不足引擎门槛时的降级档）
   */
  source: 'panel' | 'engine' | 'listing-prior';
  /** 降级标记：新股统计先验为 true（仅供观察，不参与定级/交易信号） */
  degraded?: boolean;
  /** 先验元数据：板块 / 上市第 N 个交易日 / 样本量 / 合并层级 */
  priorMeta?: {
    board?: string;
    age?: number | null;
    sample?: number | null;
    level?: string;
    version?: string;
    window?: Record<string, unknown>;
  } | null;
  /** 路径校准后的原始开盘价（收敛前），仅供对照 */
  rawOpen: number | null;
  /** 路径校准后的原始最高价（收敛前），仅供对照 */
  rawHigh: number | null;
  /** 路径校准后的原始最低价（收敛前），仅供对照 */
  rawLow: number | null;
  /** 路径校准后的原始收盘价（收敛前），仅供对照 */
  rawClose: number | null;
  /** 模型原始四价（涨跌停裁剪/路径校准前），仅供对照与归因 */
  modelRawOpen?: number | null;
  modelRawHigh?: number | null;
  modelRawLow?: number | null;
  modelRawClose?: number | null;
  /** 旧收敛口径四价（clamp/定值收缩后），仅供对照与回滚 */
  calibratedOpen?: number | null;
  calibratedHigh?: number | null;
  calibratedLow?: number | null;
  calibratedClose?: number | null;
  /** 融合归因：Kronos 原始 + 多维市场支持 + 新闻动态 → 最终展示四价。 */
  fusion?: FusionAttribution | null;
  /**
   * 锚点日（四价所依据的最后交易日收盘，YYYY-MM-DD）。
   * 与四价同源，供详情页渲染「数据截至」——避免日期取自 K 线接口、四价取自
   * 评分快照而互相打架（实测 2026-10-10：卡片显示「数据截至 09-30 / 预测 10-08」，
   * 而四价实际锚定 10-09、目标 10-12）。
   */
  asOfDate?: string | null;
  /** 目标交易日（四价所预测的交易日，YYYY-MM-DD），与四价同源 */
  targetDate?: string | null;
  /**
   * 入库台账标记：为 true 时四价/锚点/L3 已被次日预测台账（next_day_forecasts）
   * 入库值覆盖，与四强榜同源；调用方据此走「同源」展示分支，不再回落实时推理值。
   */
  ledgerSynced?: boolean;
  /** 口径说明：四价为融合口径（Kronos 基准 + 市场/新闻修正，已按涨跌停裁剪） */
  note: string;
}

/** 单个维度：分值 / 权重 / 依据；proxy=true 表示代理口径（如基本面仅流通市值） */
export interface JiayiScoreDimension {
  score: number | null;
  label: string;
  weight: number;
  baseWeight: number;
  proxy: boolean;
  reasons: string[];
}

/**
 * 结构化基本面指标（真实行情 / 财报口径）。
 * 仅当基本面维度非代理口径时后端才下发；字段采用「有值才出现」策略，故均可缺省。
 */
export interface JiayiFundamentals {
  /** 净资产收益率（%，年报加权口径） */
  roe?: number | null;
  /** ROE 报告期（如 2025-12-31，仅取年报） */
  roeReportDate?: string | null;
  /** 动态市盈率 */
  pe?: number | null;
  /** 市盈率（TTM）；缺失时前端回落到 pe */
  peTtm?: number | null;
  /** 市净率 */
  pb?: number | null;
  /** 股息率（%） */
  dividendYield?: number | null;
  /** 总市值（亿元） */
  marketCapYi?: number | null;
  /** 流通市值（亿元） */
  circMvYi?: number | null;
  /** 行情日期（YYYYMMDD） */
  quoteDate?: string | null;
  /** 数据来源标识，如 tencent_quote+eastmoney_roe */
  source?: string | null;
}

/** 评级档位 */
export interface JiayiRatingBand {
  floor: number;
  rating: string;
  label: string;
}

/** 快照覆盖情况 */
export interface JiayiScoreCounts {
  total?: number;
  predictionPanel?: number;
  predictionEngine?: number;
  predictionMissing?: number;
  fundamentalCovered?: number;
}

/** 快照元信息：数据时间 / 覆盖情况 / TTL / 权重 / 评级档 */
export interface JiayiScoreMeta {
  available: boolean;
  generatedAt: string | null;
  tradeDate: string | null;
  counts: JiayiScoreCounts;
  ttlSeconds: number;
  weights: Record<string, number>;
  ratingBands: JiayiRatingBand[];
}

/**
 * 最小四价形状：供「四价口径对照」表逐行渲染（Kronos 面板 / 本地引擎 / 相互辅助）。
 * `source` 可选——融合自带的引擎侧不重复标注来源；新股统计先验（`listing-prior`）
 * 也可能直接作为对照行传入，故一并允许。
 */
export interface FourPrices {
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  source?: 'panel' | 'engine' | 'listing-prior';
}

/**
 * 「面板 ↔ 引擎相互辅助」融合四价（方案 D，单一权威实现见后端
 * `next_day_fusion.fuse_panel_engine`）。两档独立模型口径不同，故四价不必相同；
 * 此处给出二者互相辅助后的融合结果与归因。
 */
export interface JiayiFusedPrediction {
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  /** aligned_weighted = 同向且背离小 → 加权平均；divergent_panel_pull = 背离超阈值 → 面板为主向引擎回拉 */
  mode: 'aligned_weighted' | 'divergent_panel_pull';
  consistency: 'aligned' | 'divergent';
  /** 收盘背离（面板收 − 引擎收）/ 前收，百分比，带符号 */
  divergencePct: number | null;
  panelWeight: number;
  pullLambda: number;
  divergenceTolPct: number;
  /** 逐列 |面板 − 引擎| */
  perPriceDiff: { open: number; high: number; low: number; close: number };
  /** 是否触发涨跌停裁剪 */
  clipped: boolean;
  baseSource: string;
  panel: { open: number; high: number; low: number; close: number };
  engine: { open: number; high: number; low: number; close: number };
}

/** 单只标的的综合评分条目 */
export interface JiayiScoreItem {
  code: string;
  name: string;
  tradeDate: string | null;
  /** 0~100；全量四价标的按现成四价与量化快照补评 */
  compositeScore: number | null;
  rating: JiayiRating | null;
  ratingLabel: string;
  prediction: JiayiPrediction | null;
  /**
   * full_four_price_supplement = 未进入批量评分池，但已按全量四价补评。
   * 旧快照缺该字段；只有历史遗留的无可用四价条目才可能没有综合分。
   */
  scoreMode?: 'full_four_price_supplement' | string | null;
  /** 补评输入与覆盖情况，供界面与排障追溯；不参与分数二次计算 */
  scoreBasis?: {
    priceSource?: string | null;
    priceAsOfDate?: string | null;
    targetDate?: string | null;
    quantSnapshotCovered?: boolean;
    quantSnapshotDate?: string | null;
    pooledFourPrice?: boolean;
    kronosCalled?: boolean;
    dimensionsAvailable?: JiayiDimensionKey[];
  } | null;
  /**
   * 「面板 ↔ 引擎相互辅助」融合四价（方案 D）。
   * 仅当两档（Kronos 面板 + 本地引擎）同时在场时后端才输出，否则为 null。
   */
  fusedPrediction?: JiayiFusedPrediction | null;
  /** 结构化基本面指标；代理口径或快照缺失时为 null */
  fundamentals: JiayiFundamentals | null;
  dimensions: Partial<Record<JiayiDimensionKey, JiayiScoreDimension>>;
  /** 归一化后的实际权重（缺失维度不占权重） */
  weightsUsed: Partial<Record<JiayiDimensionKey, number>>;
  missingDimensions: JiayiDimensionKey[];
  missingLabels: string[];
  /** 各维依据汇总 */
  reasons: string[];
}

/** 按代码批量取的结果 */
export interface JiayiScoreLookup {
  items: Record<string, JiayiScoreItem>;
  /** 未收录（快照中不存在）的代码 */
  missing: string[];
  meta: JiayiScoreMeta | null;
}

/**
 * 列表接口（打板梯队 / 自动选股候选）内联注入的评分字段。
 * 后端注入是「命中评分快照才写」，故各字段均可缺省（整体也可能不存在）。
 */
export interface JiayiScoreInlineFields {
  prediction?: JiayiPrediction | null;
  compositeScore?: number | null;
  rating?: JiayiRating | null;
  ratingLabel?: string | null;
  scoreDimensions?: Partial<Record<JiayiDimensionKey, JiayiScoreDimension>> | null;
  scoreReasons?: string[] | null;
  missingDimensions?: JiayiDimensionKey[] | null;
  /** 结构化基本面指标（PE/PB/ROE/股息率/市值） */
  fundamentals?: JiayiFundamentals | null;
}

interface JiayiStocksResponse {
  success: boolean;
  data: { items: Record<string, JiayiScoreItem>; missing: string[] };
  meta: JiayiScoreMeta;
}

/**
 * 把列表接口内联的评分字段适配成完整条目，便于复用 JiayiScoreCard。
 * 无综合分且无评级时返回 null（调用方按「暂无评分」降级展示）。
 */
export function inlineScoreToItem(
  fields: JiayiScoreInlineFields | null | undefined,
  code: string,
  name = '',
): JiayiScoreItem | null {
  if (!fields || (fields.compositeScore == null && !fields.rating)) return null;
  return {
    code,
    name,
    tradeDate: null,
    compositeScore: fields.compositeScore ?? 0,
    rating: fields.rating ?? 'D',
    ratingLabel: fields.ratingLabel ?? '',
    prediction: fields.prediction ?? null,
    fundamentals: fields.fundamentals ?? null,
    dimensions: fields.scoreDimensions ?? {},
    weightsUsed: {},
    missingDimensions: fields.missingDimensions ?? [],
    missingLabels: [],
    reasons: fields.scoreReasons ?? [],
  };
}

/** 去重 / 去空白，避免同代码重复请求与空查询 */
const normalizeCodes = (codes: string[]): string[] =>
  Array.from(new Set(codes.map((code) => String(code || '').trim()).filter(Boolean)));

/**
 * 调用方**正在展示**的那组固定预测四价（含所锚定的前收盘与预测交易日）。
 *
 * 传它的意义：卡片上方的固定预测可能来自详情页那一轮推理而不是评分快照，
 * 动态行若固定读快照，同一张卡就会出现两组预测数字、偏差还算在读者看不到的那组数上。
 * 由调用方把自己显示的那组交给后端，偏差/区间/突破判定就与卡片同源。
 */
export interface JiayiLiveReference {
  open?: number | null;
  high?: number | null;
  low?: number | null;
  close?: number | null;
  prevClose?: number | null;
  /** 这组四价预测的交易日（YYYY-MM-DD），用于判定能否与实时行情对照 */
  targetDate?: string | null;
}

/** 只把「真有值」的字段发出去：缺的项不发，后端据此知道哪几项无从对照，不会拿别处的数补位 */
const liveReferenceParams = (
  reference?: JiayiLiveReference | null,
): Record<string, number | string> => {
  const params: Record<string, number | string> = {};
  if (!reference) return params;
  const putPrice = (key: string, value?: number | null) => {
    if (typeof value === 'number' && Number.isFinite(value)) params[key] = value;
  };
  putPrice('ref_open', reference.open);
  putPrice('ref_high', reference.high);
  putPrice('ref_low', reference.low);
  putPrice('ref_close', reference.close);
  putPrice('ref_prev_close', reference.prevClose);
  const target = typeof reference.targetDate === 'string' ? reference.targetDate.trim() : '';
  if (target) params.ref_target_date = target.slice(0, 10);
  return params;
};

export const jiayiScoreApi = {
  /** 按代码批量取综合评分；codes 为空时不发请求，直接返回空结果 */
  async getStocks(codes: string[]): Promise<JiayiScoreLookup> {
    const wanted = normalizeCodes(codes);
    if (wanted.length === 0) {
      return { items: {}, missing: [], meta: null };
    }
    const response = await apiClient.get<Record<string, unknown>>(`${BASE}/stocks`, {
      params: { codes: wanted.join(',') },
      silent: true,
    });
    const parsed = toCamelCase<JiayiStocksResponse>(response.data);
    return {
      items: parsed?.data?.items ?? {},
      missing: parsed?.data?.missing ?? [],
      meta: parsed?.meta ?? null,
    };
  },

  /** 仅取快照元信息（数据时间 / 覆盖情况 / 权重 / 评级档） */
  async getMeta(): Promise<JiayiScoreMeta | null> {
    const response = await apiClient.get<Record<string, unknown>>(`${BASE}/meta`, { silent: true });
    const parsed = toCamelCase<{ success: boolean; data: JiayiScoreMeta }>(response.data);
    return parsed?.data ?? null;
  },

  /** 全量评分快照（含 items，供排障）；一般场景请用 getStocks */
  async getSnapshot(): Promise<{ items: Record<string, JiayiScoreItem>; meta: JiayiScoreMeta | null }> {
    const response = await apiClient.get<Record<string, unknown>>(`${BASE}/snapshot`, { silent: true });
    const parsed = toCamelCase<{ success: boolean; data: JiayiScoreMeta & { items?: Record<string, JiayiScoreItem> } }>(
      response.data,
    );
    const data = parsed?.data ?? null;
    return { items: data?.items ?? {}, meta: data };
  },

  /**
   * 「固定预测四价 × 实时动态高低收」——供「甲乙K线分析预测」卡片的实时动态行。
   *
   * 与 `getStocks` 的关键差异：返回值里除固定预测外，还有**当前交易日**的实时高/低/最新，
   * 以及两者的偏差、区间位置与风险提示。是否可比（预测目标日 == 实时交易日）由后端判定，
   * 前端只负责区分展示，不做二次推断。
   *
   * `reference` 传「本卡片正在展示的那组固定预测四价」时，后端的偏差与风险提示即以它为准——
   * 保证同一张卡上的预测数字只有一组。
   */
  /**
   * 交易决策辅助：短线 T+2 / 中长线 5~20 日的数据支撑参考。
   *
   * 后端取历史日线 + 技术因子生成，失败时返回 available=false，不抛错；
   * 调用方据此展示「数据不足」而非编造买入建议。
   */
  async getDecisionAssist(
    code: string,
    mode: DecisionAssistMode,
    options?: { horizon?: number; latestPrice?: number | null; refresh?: boolean },
  ): Promise<DecisionAssist | null> {
    const wanted = normalizeCodes([code])[0];
    if (!wanted) return null;
    const params: Record<string, string | number | boolean> = { code: wanted, mode };
    if (options?.horizon !== undefined) params.horizon = options.horizon;
    if (options?.latestPrice != null && options.latestPrice > 0) params.latest_price = options.latestPrice;
    if (options?.refresh) params.refresh = true;
    const response = await apiClient.get<Record<string, unknown>>(`${BASE}/decision-assist`, {
      params,
      silent: true,
    });
    const parsed = toCamelCase<{ success: boolean; data?: DecisionAssist }>(response.data);
    return parsed?.data ?? null;
  },

  async getLiveMonitor(
    codes: string[],
    reference?: JiayiLiveReference | null,
  ): Promise<JiayiLiveMonitorResult> {
    const wanted = normalizeCodes(codes);
    if (wanted.length === 0) {
      return { items: [], missing: [], fetchedAt: null };
    }
    // Backend caps a single request at 20 codes; chunk so the multi-stock
    // monitor has no artificial list-size ceiling.
    const chunks: string[][] = [];
    for (let index = 0; index < wanted.length; index += 20) {
      chunks.push(wanted.slice(index, index + 20));
    }
    const requestChunk = async (chunk: string[]) => {
      const response = await apiClient.get<Record<string, unknown>>(`${BASE}/live`, {
        params: { codes: chunk.join(','), ...liveReferenceParams(reference) },
        silent: true,
      });
      return toCamelCase<{
        success: boolean;
        data?: {
          items?: JiayiLiveMonitorItem[];
          missing?: string[];
          fetchedAt?: string | null;
        };
      }>(response.data);
    };
    const settleChunk = async (chunk: string[]) => {
      try {
        return { ok: true as const, chunk, parsed: await requestChunk(chunk) };
      } catch (error) {
        return { ok: false as const, chunk, error };
      }
    };
    // 分片互不影响：某一批失败不应把其余批次已经拿到的行情一起丢掉。
    const firstRound = await Promise.all(chunks.map(settleChunk));
    const failedChunks = firstRound
      .filter((result) => !result.ok)
      .map((result) => result.chunk);
    // 失败批次只重试一次，避免批量监控在高频刷新下放大上游压力。
    const retryRound = failedChunks.length > 0
      ? await Promise.all(failedChunks.map(settleChunk))
      : [];
    const settled = [...firstRound, ...retryRound];
    const parsedChunks = settled
      .filter((result): result is Extract<typeof result, { ok: true }> => result.ok)
      .map((result) => result.parsed);
    if (parsedChunks.length === 0) {
      const failure = settled.find((result) => !result.ok);
      if (failure && !failure.ok) throw failure.error;
      return { items: [], missing: [], fetchedAt: null };
    }
    const items = parsedChunks.flatMap((parsed) => (
      Array.isArray(parsed?.data?.items) ? parsed.data.items : []
    ));
    const missing = parsedChunks.flatMap((parsed) => (
      Array.isArray(parsed?.data?.missing) ? parsed.data.missing : []
    ));
    const fetchedAt = parsedChunks
      .map((parsed) => parsed?.data?.fetchedAt)
      .filter((value): value is string => Boolean(value))
      .sort()
      .at(-1) ?? null;
    return {
      items,
      missing,
      fetchedAt,
    };
  },
};
