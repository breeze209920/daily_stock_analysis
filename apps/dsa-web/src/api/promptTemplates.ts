import apiClient from './index';

/** 条目类型：LLM 系统提示词，或 Jinja 报告模板。 */
export type PromptKind = 'prompt' | 'template';

/** 覆盖值的时效性状态；`policy` 为 false 表示该条目不做时效性校验。 */
export interface PromptFreshness {
  policy: boolean;
  max_age_days: number | null;
  time_bound: boolean;
  date_tokens: string[];
  latest_date: string | null;
  expires_at: string | null;
  is_stale: boolean;
}

/** 目录条目：`default_content` 为代码内置默认内容，`override_content` 为空表示尚未覆盖。 */
export interface PromptCatalogItem {
  id: string;
  kind: PromptKind;
  group: string;
  title: string;
  description: string;
  source_path: string;
  variables: string[];
  default_content: string;
  override_content: string | null;
  updated_at: string | null;
  updated_by: string | null;
  freshness?: PromptFreshness | null;
}

export interface PromptCatalogResponse {
  items: PromptCatalogItem[];
}

/** 保存 / 恢复版本的返回值（`warnings` 为可选的非阻断提示）。 */
export interface PromptMutationResult {
  version: number;
  warnings?: string[];
}

export interface PromptResetResult {
  version: number;
}

export interface PromptPreviewResult {
  rendered: string;
  errors: string[];
  warnings: string[];
}

export interface PromptVersionSummary {
  id: number;
  created_at: string;
  operator: string | null;
  summary: string | null;
  action: string;
  changed: string | number | null;
}

export interface PromptVersionListResponse {
  items: PromptVersionSummary[];
}

/** Prompt / 报告模板管理接口（全部需要管理员权限；GET 走 silent 避免未授权时弹全局错误框）。 */
export const promptTemplatesApi = {
  getCatalog: async (): Promise<PromptCatalogResponse> => {
    const { data } = await apiClient.get('/api/v1/prompts/catalog', { silent: true });
    return data;
  },

  getPrompt: async (id: string): Promise<PromptCatalogItem> => {
    const { data } = await apiClient.get(`/api/v1/prompts/${encodeURIComponent(id)}`, { silent: true });
    return data;
  },

  updatePrompt: async (id: string, content: string): Promise<PromptMutationResult> => {
    const { data } = await apiClient.put(`/api/v1/prompts/${encodeURIComponent(id)}`, { content });
    return data;
  },

  resetPrompt: async (id: string): Promise<PromptResetResult> => {
    const { data } = await apiClient.post(`/api/v1/prompts/${encodeURIComponent(id)}/reset`);
    return data;
  },

  preview: async (id: string, content: string): Promise<PromptPreviewResult> => {
    const { data } = await apiClient.post(`/api/v1/prompts/${encodeURIComponent(id)}/preview`, { content });
    return data;
  },

  listVersions: async (id: string): Promise<PromptVersionListResponse> => {
    const { data } = await apiClient.get(`/api/v1/prompts/${encodeURIComponent(id)}/versions`, { silent: true });
    return data;
  },

  restoreVersion: async (id: string, versionId: number): Promise<PromptMutationResult> => {
    const { data } = await apiClient.post(
      `/api/v1/prompts/${encodeURIComponent(id)}/versions/${versionId}/restore`,
    );
    return data;
  },
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

/** 读取错误响应体（axios 错误结构），非 HTTP 错误返回 null。 */
function readErrorBody(error: unknown): unknown {
  if (!isRecord(error)) return null;
  const response = error.response;
  if (!isRecord(response)) return null;
  return response.data ?? null;
}

/** 401 / 403 视为管理员权限不足，用于展示「需要管理员权限」而不弹全局错误。 */
export function isPromptAuthError(error: unknown): boolean {
  if (!isRecord(error)) return false;
  const response = error.response;
  if (!isRecord(response)) return false;
  return response.status === 401 || response.status === 403;
}

function toStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((entry) => {
      if (typeof entry === 'string') return entry.trim();
      if (isRecord(entry)) {
        const message = entry.message ?? entry.msg ?? entry.error;
        return typeof message === 'string' ? message.trim() : '';
      }
      return '';
    })
    .filter(Boolean);
}

/**
 * 提取校验错误文案。
 * 后端 422 可能返回 `{errors: []}`、`{detail: string}` 或 `{detail: {errors: []}}`，三种形态都兼容。
 */
export function extractPromptErrors(error: unknown): string[] {
  const data = readErrorBody(error);
  if (typeof data === 'string') {
    return data.trim() ? [data.trim()] : [];
  }
  if (!isRecord(data)) return [];

  const direct = toStringList(data.errors);
  if (direct.length > 0) return direct;

  const detail = data.detail;
  if (typeof detail === 'string' && detail.trim()) return [detail.trim()];
  if (isRecord(detail)) {
    const nested = toStringList(detail.errors);
    if (nested.length > 0) return nested;
    const message = detail.message ?? detail.error;
    if (typeof message === 'string' && message.trim()) return [message.trim()];
  }

  const message = data.message;
  if (typeof message === 'string' && message.trim()) return [message.trim()];
  return [];
}

/** 统一错误文案：优先校验错误，其次错误提示，最后回退到调用方给的兜底文案。 */
export function promptErrorMessage(error: unknown, fallback = ''): string {
  const errors = extractPromptErrors(error);
  if (errors.length > 0) return errors.join('；');
  if (error instanceof Error && error.message.trim()) return error.message.trim();
  return fallback;
}
