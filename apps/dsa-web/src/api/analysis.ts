import apiClient from './index';
import { toCamelCase } from './utils';
import type {
  AnalysisRequest,
  AnalysisResult,
  AnalyzeResponse,
  AnalyzeAsyncResponse,
  AnalysisReport,
  MarketReviewAccepted,
  MarketReviewRequest,
  TaskStatus,
  TaskListResponse,
  ForecastRequest,
  ForecastResponse,
} from '../types/analysis';
import type { RunFlowSnapshot } from '../types/runFlow';

// ============ API Interfaces ============

/**
 * 台账单条：下一交易日预测与实际值对照。
 *
 * `display*` 是**展示口径**（融合后、已按涨跌停裁剪）——面板/卡片显示的就是这一套；
 * `pred*` 是留存时的收缩后口径，`modelRaw*` 为模型原始，三者并列用于归因。
 */
export interface NextDayHistoryItem {
  stockCode: string;
  stockName?: string | null;
  asOfDate: string;
  targetDate: string;
  anchorClose: number;
  /** 展示口径四价（与卡片一致）；融合台账缺失时为 null，前端回退 pred* */
  displayOpen?: number | null;
  displayHigh?: number | null;
  displayLow?: number | null;
  displayClose?: number | null;
  displaySource?: string | null;
  /**
   * 对比基准四价与口径来源（后端「面板优先」口径）。
   *
   * 同一 (标的, 目标日) 有评分快照的 Kronos 面板档时，`base*` 取面板四价、
   * `baseSource='panel'`，偏离/定级也按这套值算；没有面板档的标的退回本行留存口径
   * （`kronos` 实时推理 / `engine` 本地引擎 / `fallback` 兜底）。旧记录缺这些字段。
   */
  baseOpen?: number | null;
  baseHigh?: number | null;
  baseLow?: number | null;
  baseClose?: number | null;
  baseSource?: string | null;
  predOpen?: number | null;
  predHigh?: number | null;
  predLow?: number | null;
  predClose?: number | null;
  rawClose?: number | null;
  confidence?: number | null;
  rangeLow?: number | null;
  rangeHigh?: number | null;
  rangeRisk?: string | null;
  actualOpen?: number | null;
  actualHigh?: number | null;
  actualLow?: number | null;
  actualClose?: number | null;
  devOpenPct?: number | null;
  devHighPct?: number | null;
  devLowPct?: number | null;
  devClosePct?: number | null;
  devCloseAbs?: number | null;
  maxDevField?: string | null;
  /** 定级：精准 / 标准 / 偏离 / 错误；未核对为 null */
  grade?: string | null;
  /**
   * 非空 = 该行已判定「无法核对」（如「停牌/无数据」）：标的当日根本没有行情，
   * 永远不会有实际四价。这类行不该计入「待核对」，否则计数永远归不了零。
   */
  unavailableReason?: string | null;
  predictedAt?: string;
  verifiedAt?: string | null;
}

/** 单个价位的精准率（keys 经 camelcase-keys 转换，如 hit_1pct -> hit1Pct）。 */
export interface NextDayFieldStat {
  label?: string;
  n: number;
  mapeMeanPct?: number;
  mapeMedianPct?: number;
  hit1Pct?: number;
  hit25Pct?: number;
  directionHitRatePct?: number | null;
  anchorMapeMeanPct?: number | null;
  /** 仅最高/最低：预测极值把实际极值包住的占比。 */
  containmentPct?: number;
  predWidthMeanPct?: number;
  actualWidthMeanPct?: number;
  widthRatio?: number | null;
  bothContainedPct?: number;
}

/** 台账精度汇总（含四档定级分布 + 四价分字段精准率）。 */
export interface NextDayHistoryStats {
  verified: number;
  mapeMeanPct?: number;
  mapeMedianPct?: number;
  hitRatePct?: number;
  anchorMapeMeanPct?: number | null;
  directionHitRatePct?: number | null;
  rangeCoveragePct?: number | null;
  grades?: Record<string, number>;
  gradeThresholdsPct?: Record<string, unknown>;
  fieldThresholdsPct?: { hit1Pct?: number; hit25Pct?: number };
  /** open / high / low / close / band；未核对对应字段时 n=0。 */
  fields?: Record<string, NextDayFieldStat>;
  /** 分板块（main / growth / bse）的四价精准率。 */
  byMarket?: Record<string, Record<string, NextDayFieldStat>>;
}

export interface NextDayHistoryPayload {
  days: number;
  count: number;
  items: NextDayHistoryItem[];
  stats: NextDayHistoryStats;
}

/** 实时风控提醒（与 `next_day_live_monitor.build_live_monitor` 的 warnings 同构）。 */
export interface NextDayLiveAlert {
  level: 'danger' | 'warn' | 'info' | string;
  code: string;
  text: string;
}

/** 单只标的的「固定预测 × 当日实时」风控行。 */
export interface NextDayLiveItem {
  stockCode: string;
  stockName?: string | null;
  targetDate?: string | null;
  /** trading=盘中；closed=已收盘；premarket=盘前；unknown=时段未知 */
  phase: 'trading' | 'closed' | 'premarket' | 'unknown' | string;
  /** 已收盘：当日最终值，前端停止刷新 */
  final: boolean;
  riskLevel: 'danger' | 'warn' | 'normal' | 'pending' | 'closed' | string;
  alerts: NextDayLiveAlert[];
  prediction: {
    open?: number | null;
    high?: number | null;
    low?: number | null;
    close?: number | null;
    prevClose?: number | null;
    targetDate?: string | null;
  };
  /** 当前交易日运行高 / 低 / 最新（含行情时间与滞后秒数） */
  track: {
    open?: number | null;
    high?: number | null;
    low?: number | null;
    last?: number | null;
    prevClose?: number | null;
    changePct?: number | null;
    tradeDate?: string | null;
    updatedAt?: string | null;
    staleSeconds?: number | null;
    dataSource?: string | null;
  };
  breach: {
    position?: 'above' | 'below' | 'inside' | null;
    highPct?: number | null;
    lowPct?: number | null;
    lastPct?: number | null;
    rangePositionPct?: number | null;
    bandCovered?: boolean | null;
  };
  /** 收盘后的最终偏差（台账口径：预测−实际；source=actual 优先，live 为行情兜底） */
  finalDeviation?: {
    source: 'actual' | 'live' | string;
    actual: { open?: number | null; high?: number | null; low?: number | null; close?: number | null };
    openPct?: number | null;
    highPct?: number | null;
    lowPct?: number | null;
    closePct?: number | null;
  } | null;
}

export interface NextDayLivePayload {
  targetDate: string;
  session: string;
  isTrading: boolean;
  updatedAt?: string | null;
  /** 后端生成该视图的耗时（毫秒） */
  latencyMs: number;
  summary: {
    monitored: number;
    trading: number;
    closed: number;
    breachedHigh: number;
    breachedLow: number;
    alerting: number;
    pending: number;
  };
  items: NextDayLiveItem[];
}

export const analysisApi = {
  /**
   * Predict future K-lines using Kronos.
   * @param data Forecast request payload
   */
  forecast: async (data: ForecastRequest, options?: { silent?: boolean }): Promise<ForecastResponse> => {
    data = { ...data };
    const requestData = {
      stock_code:        data.stockCode,
      lookback:          data.lookback          ?? 400,
      // 修复 #6 P1：与后端 Schema 默认值对齐（原 pred_len=120, temperature=1.0, sample_count=1）
      pred_len:          data.predLen           ?? 5,
      model_type:        data.modelType         ?? 'kronos-mini',
      temperature:       data.temperature       ?? 0.5,
      top_p:             data.topP              ?? 0.9,
      sample_count:      data.sampleCount       ?? 3,
      apply_price_limit: data.applyPriceLimit   ?? true,
      ...(data.fastOnly ? { fast_only: true } : {}),
      ...(data.ma5Strategy ? {
        ma5_strategy: {
          entry_status:          data.ma5Strategy.entryStatus,
          entry_reason:          data.ma5Strategy.entryReason,
          ma5_bias_pct:          data.ma5Strategy.ma5BiasPct,
          consecutive_below_ma5: data.ma5Strategy.consecutiveBelowMA5,
        },
      } : {}),
    };

    // 首次模型加载通常 10–30s。后端硬上限 90s，前端留 10s 缓冲；
    // 避免异常任务让“Kronos 推理中”持续数分钟，始终给用户明确的失败与重试出口。
    // 预测属于只读计算，连接类网络故障允许拦截器自动重试；超时仍不重试，避免重复推理。
    const FORECAST_TIMEOUT_MS = 100_000;
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/forecast',
      requestData,
      {
        timeout: FORECAST_TIMEOUT_MS,
        retryOnNetworkError: true,
        ...(options?.silent ? { silent: true } : {}),
      },
    );

    return toCamelCase<ForecastResponse>(response.data);
  },
  /**
   * Trigger stock analysis.
   * @param data Analysis request payload
   * @returns Sync mode returns AnalysisResult; async mode returns accepted task payloads
   */
  analyze: async (data: AnalysisRequest): Promise<AnalyzeResponse> => {
    const requestData = {
      stock_code: data.stockCode,
      stock_codes: data.stockCodes,
      report_type: data.reportType || 'detailed',
      force_refresh: data.forceRefresh || false,
      async_mode: data.asyncMode || false,
      analysis_phase: data.analysisPhase || 'auto',
      stock_name: data.stockName,
      original_query: data.originalQuery,
      selection_source: data.selectionSource,
      skills: data.skills,
      report_language: data.reportLanguage,
      ...(data.notify !== undefined && { notify: data.notify }),
    };

    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/analyze',
      requestData
    );

    const result = toCamelCase<AnalyzeResponse>(response.data);

    // Ensure the sync analysis report payload is converted recursively.
    if ('report' in result && result.report) {
      result.report = toCamelCase<AnalysisReport>(result.report);
    }

    return result;
  },

  /**
   * Trigger analysis in async mode.
   * @param data Analysis request payload
   * @returns Accepted task payloads; throws DuplicateTaskError on 409
   */
  analyzeAsync: async (data: AnalysisRequest): Promise<AnalyzeAsyncResponse> => {
    const requestData = {
      stock_code: data.stockCode,
      stock_codes: data.stockCodes,
      report_type: data.reportType || 'detailed',
      force_refresh: data.forceRefresh || false,
      async_mode: true,
      analysis_phase: data.analysisPhase || 'auto',
      stock_name: data.stockName,
      original_query: data.originalQuery,
      selection_source: data.selectionSource,
      skills: data.skills,
      report_language: data.reportLanguage,
      ...(data.notify !== undefined && { notify: data.notify }),
    };

    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/analyze',
      requestData,
      {
        // Allow 202 accepted responses in addition to standard success codes.
        validateStatus: (status) => status === 200 || status === 202 || status === 409,
      }
    );

    // Handle duplicate submission compatibility.
    if (response.status === 409) {
      const errorData = toCamelCase<{
        error: string;
        message: string;
        stockCode: string;
        existingTaskId: string;
      }>(response.data);
      throw new DuplicateTaskError(errorData.stockCode, errorData.existingTaskId, errorData.message);
    }

    return toCamelCase<AnalyzeAsyncResponse>(response.data);
  },

  /**
   * Trigger market review in background mode.
   */
  triggerMarketReview: async (data: MarketReviewRequest = {}): Promise<MarketReviewAccepted> => {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/market-review',
      {
        send_notification: data.sendNotification ?? true,
        report_language: data.reportLanguage,
      },
      {
        validateStatus: (status) => status === 202 || status === 409,
      }
    );

    if (response.status === 409) {
      const detail = response.data?.detail;
      const message = detail && typeof detail === 'object' && 'message' in detail
        ? String((detail as { message?: unknown }).message || '')
        : String(response.data?.message || '');
      throw new Error(message || '大盘复盘正在执行中，请稍后再试');
    }

    return toCamelCase<MarketReviewAccepted>(response.data);
  },

  /**
   * Get async task status.
   * @param taskId Task ID
   */
  getStatus: async (taskId: string): Promise<TaskStatus> => {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/analysis/status/${taskId}`,
      // 状态轮询为后台行为，失败仅由调用方局部提示，避免打断浏览
      { silent: true },
    );

    const data = toCamelCase<TaskStatus>(response.data);

    // Ensure nested result payloads are converted recursively.
    if (data.result) {
      data.result = toCamelCase<AnalysisResult>(data.result);
      if (data.result.report) {
        data.result.report = toCamelCase<AnalysisReport>(data.result.report);
      }
    }

    return data;
  },

  /**
   * Get task list.
   * @param params Filter parameters
   */
  getTasks: async (params?: {
    status?: string;
    limit?: number;
  }): Promise<TaskListResponse> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/analysis/tasks',
      { params, silent: true },
    );

    const data = toCamelCase<TaskListResponse>(response.data);

    return data;
  },

  /**
   * Get a run-flow snapshot for an active analysis task.
   * @param taskId Task ID
   */
  getTaskFlow: async (taskId: string): Promise<RunFlowSnapshot> => {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/analysis/tasks/${encodeURIComponent(taskId)}/flow`
    );

    return toCamelCase<RunFlowSnapshot>(response.data);
  },

  /**
   * Get the SSE stream URL.
   */
  getTaskStreamUrl: (): string => {
    // Read API base URL from the shared client.
    const baseUrl = apiClient.defaults.baseURL || '';
    return `${baseUrl}/api/v1/analysis/tasks/stream`;
  },

  /**
   * Cancel an active analysis task.
   * @param taskId Task ID
   */
  cancelTask: async (taskId: string): Promise<{ taskId: string; status: string; message: string }> => {
    const response = await apiClient.post<Record<string, unknown>>(
      `/api/v1/analysis/cancel/${encodeURIComponent(taskId)}`
    );
    return toCamelCase<{ taskId: string; status: string; message: string }>(response.data);
  },

  /**
   * Force-release the market review execution lock.
   * Use when a previous review task crashed and left the lock stuck.
   */
  forceReleaseMarketReviewLock: async (): Promise<{ status: string; wasLocked: boolean; message: string }> => {
    const response = await apiClient.delete<Record<string, unknown>>(
      '/api/v1/analysis/market-review/lock'
    );
    return toCamelCase<{ status: string; wasLocked: boolean; message: string }>(response.data);
  },

  /**
   * 「下一交易日预测」历史留存台账：近 N 天预测 vs 实际对照（含偏离与定级）。
   * 台账不可修改、滚动保留一月；目标日收盘后由后台自动回填实际值。
   */
  nextDayHistory: async (days = 30, code = ''): Promise<NextDayHistoryPayload> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/kronos/next-day-history',
      { params: { days, ...(code ? { code } : {}) } },
    );
    const payload = toCamelCase<{ success: boolean; data: NextDayHistoryPayload }>(response.data);
    return payload.data;
  },

  /** 台账 CSV 下载地址（供 `<a download>` 直接使用）。 */
  nextDayHistoryCsvUrl: (days = 30, code = ''): string =>
    `/api/v1/kronos/next-day-history.csv?days=${days}${code ? `&code=${encodeURIComponent(code)}` : ''}`,

  /**
   * 入库后实时风控：预测区间 × 当前交易日运行高 / 低 / 最新。
   *
   * 只读，不触发推理；行情时间超过 120s 时后端会带 `live_stale` 提醒。
   * 收盘后返回 `phase=closed`、`final=true`，调用方应停止轮询。
   */
  nextDayLive: async (code = '', targetDate = ''): Promise<NextDayLivePayload> => {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/kronos/next-day-live',
      {
        params: {
          ...(code ? { code } : {}),
          ...(targetDate ? { target_date: targetDate } : {}),
        },
        timeout: 20000,
      },
    );
    const payload = toCamelCase<{ success: boolean; data: NextDayLivePayload }>(response.data);
    return payload.data;
  },
};

// ============ Custom Error Classes ============

/**
 * Duplicate task error.
 */
export class DuplicateTaskError extends Error {
  stockCode: string;
  existingTaskId: string;

  constructor(stockCode: string, existingTaskId: string, message?: string) {
    super(message || `股票 ${stockCode} 正在分析中`);
    this.name = 'DuplicateTaskError';
    this.stockCode = stockCode;
    this.existingTaskId = existingTaskId;
  }
}
