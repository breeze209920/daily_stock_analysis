import apiClient from './index';

export interface ScreeningPrompt {
  _id: string;
  name: string;
  category: string;
  content: string;
  is_active: boolean;
  is_system: boolean;
  sort_order: number;
}

export interface ScreeningTaskStatus {
  _id: string;
  status: 'pending' | 'processing' | 'paused' | 'stopped' | 'completed' | 'failed';
  message?: string;
  created_at?: string;
  /** 最近一次写入时间：历史任务缺 created_at 时，最新一条的判定与展示都靠它兜底 */
  updated_at?: string;
  completed_at?: string | null;
  prompt_count?: number;
  model_type: string;
  price_min?: number | null;
  price_max?: number | null;
  /** 用户自定义筛选指令（自由文本，最高优先级硬约束） */
  custom_instructions?: string | null;
  /** 筛选方向（yaogu/steady/t0/custom/sparrow），与快捷方向模板对齐 */
  direction?: string | null;
  strategy?: string;
  strategy_name?: string;
  market_regime?: {
    regime?: string;
    label?: string;
    position?: string;
    take_profit_pct?: number;
    basis?: string;
  };
  weather?: { status?: string; description?: string } | null;
  market_snapshot?: {
    up_count?: number;
    down_count?: number;
    indices?: { name: string; change_percent: number }[];
  } | null;
  steps?: {
    prompt_id: string;
    prompt_name: string;
    duration_seconds: number;
    response: string;
    error: string | null;
  }[];
  final_stocks?: {
    code: string;
    name: string;
    score: number;
    ui_climax?: boolean;
    stars: number;
    reason: string;
    short_term: string;
    mid_term: string;
    long_term: string;
    risk: string;
    advice: string;
    price: number;
    change_pct: number;
    /** 麻雀战法详情（确定性筛选输出） */
    sparrow?: {
      signal: string;
      score: number;
    ui_climax?: boolean;
      regime?: string;
      trade_card?: {
        buy_price_low: number;
        buy_price_high: number;
        take_profit_price: number;
        take_profit_pct: number;
        stop_loss_price: number;
        position_advice?: string;
      };
      vetoes?: { rule: string; reason: string }[];
    };
  }[];
  error?: string;
  /** 回归评估摘要（GET /tasks/{id}/evaluate 成功后写回任务文档） */
  evaluation?: {
    evaluated_at?: string;
    recommend_date?: string;
    valid_stocks_count?: number;
    win_rate_1d?: number;
    win_rate_3d?: number;
    win_rate_5d?: number;
    avg_return_1d?: number;
    avg_return_3d?: number;
    avg_return_5d?: number;
    avg_max_drawdown?: number;
    best_performer?: { code?: string; name?: string; return_3d?: number } | null;
    worst_performer?: { code?: string; name?: string; return_3d?: number } | null;
    score_return_correlation?: number;
  } | null;
  evaluated_stocks?: {
    code: string;
    name: string;
    recommend_price: number;
    price_1d: number;
    price_3d: number;
    price_5d: number;
    return_1d: number;
    return_3d: number;
    return_5d: number;
    max_drawdown: number;
  }[];
  data_context?: {
    stock_count: number;
    hotspot_count: number;
    hotspots: { topic: string; summary: string }[];
    top_stocks: { code: string; name: string; score: number;
    ui_climax?: boolean; features?: string[] }[];
    source?: string;
    status?: string;
    error?: string | null;
  };
}

export interface ScreeningTaskSummary {
  _id: string;
  status: ScreeningTaskStatus['status'];
  message?: string;
  prompt_count?: number;
  model_type?: string;
  price_min?: number | null;
  price_max?: number | null;
  direction?: string | null;
  final_stock_count?: number;
  created_at?: string;
  completed_at?: string | null;
  error?: string | null;
  evaluation?: {
    evaluated_at?: string;
    recommend_date?: string;
    valid_stocks_count?: number;
    win_rate_1d?: number;
    win_rate_3d?: number;
    win_rate_5d?: number;
    avg_return_1d?: number;
    avg_return_3d?: number;
    avg_return_5d?: number;
  } | null;
  weather?: { status?: string; description?: string } | null;
  market_snapshot?: {
    up_count?: number;
    down_count?: number;
    indices?: { name: string; change_percent: number }[];
  } | null;
}

export interface ScreeningStats {
  status: 'success' | 'no_data';
  total_tasks: number;
  evaluated_count: number;
  avg_win_rate_1d?: number;
  avg_win_rate_3d?: number;
  avg_win_rate_5d?: number;
  avg_return_1d?: number;
  avg_return_3d?: number;
  avg_return_5d?: number;
  best_task?: { win_rate_3d: number; created_at?: string } | null;
  weather_buckets?: { status: string; label: string; count: number; win3d: number }[];
  recent_win_rate_3d?: number[];
}

export const screeningApi = {
  getPrompts: async (): Promise<ScreeningPrompt[]> => {
    // 被动加载：失败静默（页面有内联错误态）
    const response = await apiClient.get<any>('/api/v1/screening/prompts', { silent: true });
    return Array.isArray(response.data) ? response.data : (response.data?.items || []);
  },

  createPrompt: async (data: Partial<ScreeningPrompt>): Promise<ScreeningPrompt> => {
    const response = await apiClient.post<ScreeningPrompt>('/api/v1/screening/prompts', data);
    return response.data;
  },

  updatePrompt: async (id: string, data: Partial<ScreeningPrompt>): Promise<ScreeningPrompt> => {
    const response = await apiClient.put<ScreeningPrompt>(`/api/v1/screening/prompts/${id}`, data);
    return response.data;
  },

  deletePrompt: async (id: string): Promise<void> => {
    await apiClient.delete(`/api/v1/screening/prompts/${id}`);
  },

  reorderPrompts: async (promptIds: string[]): Promise<void> => {
    await apiClient.post('/api/v1/screening/prompts/reorder', { prompt_ids: promptIds });
  },

  execute: async (
    promptIds?: string[],
    modelType?: string | null,
    weather?: Record<string, unknown>,
    priceMin?: number | null,
    priceMax?: number | null,
    customInstructions?: string | null,
    direction?: string | null,
  ): Promise<{ task_id: string }> => {
    const response = await apiClient.post<{ task_id: string }>('/api/v1/screening/execute', {
      prompt_ids: promptIds,
      model_type: modelType,
      weather,
      price_min: priceMin,
      price_max: priceMax,
      custom_instructions: customInstructions,
      direction,
    });
    return response.data;
  },

  getTaskStatus: async (taskId: string): Promise<ScreeningTaskStatus> => {
    try {
      const response = await apiClient.get<ScreeningTaskStatus>(`/api/v1/screening/tasks/${taskId}`);
      return response.data;
    } catch (error: any) {
      if (error.response?.status) {
        const err = new Error('Failed to get task status') as Error & { httpStatus?: number };
        err.httpStatus = error.response.status;
        throw err;
      }
      throw error;
    }
  },

  getLatestTask: async (): Promise<ScreeningTaskStatus> => {
    try {
      // 首页卡片 10s 轮询：失败静默，保留上一次结果
      const response = await apiClient.get<ScreeningTaskStatus>('/api/v1/screening/tasks/latest', { silent: true });
      return response.data;
    } catch (error: any) {
      if (error.response?.status === 404) {
        throw new Error('No tasks found');
      }
      throw new Error('Failed to get latest task status');
    }
  },

  listTasks: async (limit = 20): Promise<{ tasks: ScreeningTaskSummary[]; total: number }> => {
    const response = await apiClient.get<{ tasks: ScreeningTaskSummary[]; total: number }>(
      `/api/v1/screening/tasks?limit=${limit}`,
    );
    return response.data;
  },

  getStats: async (): Promise<ScreeningStats> => {
    const response = await apiClient.get<ScreeningStats>('/api/v1/screening/stats', { silent: true });
    return response.data || { status: 'no_data', total_tasks: 0, evaluated_count: 0 };
  },

  deleteTask: async (taskId: string): Promise<void> => {
    await apiClient.delete(`/api/v1/screening/tasks/${taskId}`);
  },

  controlTask: async (taskId: string, action: 'pause' | 'resume' | 'skip' | 'stop'): Promise<void> => {
    await apiClient.post(`/api/v1/screening/tasks/${taskId}/control`, { action });
  },

  evaluateTask: async (taskId: string): Promise<any> => {
    const response = await apiClient.get<any>(`/api/v1/screening/tasks/${taskId}/evaluate`);
    return response.data;
  },
};

/** 筛选方向标准 key → 中文标签（用于留存个股栏时贴标） */
export const SCREENING_DIRECTION_LABELS: Record<string, string> = {
  yaogu: '妖股',
  steady: '稳步上涨',
  t0: 'T+0',
  custom: '自定义',
  sparrow: '麻雀战法',
};

export const screeningDirectionLabel = (direction?: string | null): string | undefined =>
  direction ? SCREENING_DIRECTION_LABELS[direction] : undefined;
