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
    const response = await fetch('/api/v1/screening/prompts');
    if (!response.ok) throw new Error('Failed to fetch prompts');
    return response.json();
  },

  createPrompt: async (data: Partial<ScreeningPrompt>): Promise<ScreeningPrompt> => {
    const response = await fetch('/api/v1/screening/prompts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!response.ok) throw new Error('Failed to create prompt');
    return response.json();
  },

  updatePrompt: async (id: string, data: Partial<ScreeningPrompt>): Promise<ScreeningPrompt> => {
    const response = await fetch(`/api/v1/screening/prompts/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!response.ok) throw new Error('Failed to update prompt');
    return response.json();
  },

  deletePrompt: async (id: string): Promise<void> => {
    const response = await fetch(`/api/v1/screening/prompts/${id}`, {
      method: 'DELETE',
    });
    if (!response.ok) throw new Error('Failed to delete prompt');
  },

  reorderPrompts: async (promptIds: string[]): Promise<void> => {
    const response = await fetch('/api/v1/screening/prompts/reorder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt_ids: promptIds }),
    });
    if (!response.ok) throw new Error('Failed to reorder prompts');
  },

  execute: async (promptIds?: string[], modelType?: string | null, weather?: Record<string, unknown>): Promise<{ task_id: string }> => {
    const response = await fetch('/api/v1/screening/execute', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt_ids: promptIds, model_type: modelType, weather }),
    });
    if (!response.ok) throw new Error('Failed to start screening execution');
    return response.json();
  },

  getTaskStatus: async (taskId: string): Promise<ScreeningTaskStatus> => {
    const response = await fetch(`/api/v1/screening/tasks/${taskId}`);
    if (!response.ok) {
      const err = new Error('Failed to get task status') as Error & { httpStatus?: number };
      err.httpStatus = response.status;
      throw err;
    }
    return response.json();
  },

  getLatestTask: async (): Promise<ScreeningTaskStatus> => {
    const response = await fetch('/api/v1/screening/tasks/latest');
    if (!response.ok) {
      if (response.status === 404) {
        throw new Error('No tasks found');
      }
      throw new Error('Failed to get latest task status');
    }
    return response.json();
  },

  controlTask: async (taskId: string, action: 'pause' | 'resume' | 'skip' | 'stop'): Promise<void> => {
    const response = await fetch(`/api/v1/screening/tasks/${taskId}/control`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action }),
    });
    if (!response.ok) throw new Error(`Failed to ${action} task`);
  },
};
