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
  prompt_count: number;
  model_type: string;
  steps: {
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
    stars: number;
    reason: string;
    short_term: string;
    mid_term: string;
    long_term: string;
    risk: string;
    advice: string;
    price: number;
    change_pct: number;
  }[];
  error?: string;
}

export const screeningApi = {
  getPrompts: async (): Promise<ScreeningPrompt[]> => {
    const response = await apiClient.get<ScreeningPrompt[]>('/api/v1/screening/prompts');
    return response.data;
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

  execute: async (promptIds?: string[], modelType?: string | null, weather?: Record<string, unknown>): Promise<{ task_id: string }> => {
    const response = await apiClient.post<{ task_id: string }>('/api/v1/screening/execute', { prompt_ids: promptIds, model_type: modelType, weather });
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
      const response = await apiClient.get<ScreeningTaskStatus>('/api/v1/screening/tasks/latest');
      return response.data;
    } catch (error: any) {
      if (error.response?.status === 404) {
        throw new Error('No tasks found');
      }
      throw new Error('Failed to get latest task status');
    }
  },

  controlTask: async (taskId: string, action: 'pause' | 'resume' | 'skip' | 'stop'): Promise<void> => {
    await apiClient.post(`/api/v1/screening/tasks/${taskId}/control`, { action });
  },
};
