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
      ...(data.ma5Strategy ? {
        ma5_strategy: {
          entry_status:          data.ma5Strategy.entryStatus,
          entry_reason:          data.ma5Strategy.entryReason,
          ma5_bias_pct:          data.ma5Strategy.ma5BiasPct,
          consecutive_below_ma5: data.ma5Strategy.consecutiveBelowMA5,
        },
      } : {}),
    };

    // Kronos 推理（含首次模型加载）耗时较长，使用独立的超时而非全局 30s。
    // 后端硬上限为 240s（_FORECAST_TIMEOUT_S），前端设为 260s（多留 20s 缓冲）
    // 保证后端先触发超时并返回友好报错，而不是前端率先断开显示网络错误。
    const FORECAST_TIMEOUT_MS = 4 * 60 * 1000 + 20 * 1000; // 260s
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/analysis/forecast',
      requestData,
      { timeout: FORECAST_TIMEOUT_MS, ...(options?.silent ? { silent: true } : {}) },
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
