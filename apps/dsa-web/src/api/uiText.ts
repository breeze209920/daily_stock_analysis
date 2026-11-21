import apiClient from './index';

/** 界面文案覆盖（服务端只存覆盖值，默认文案始终来自前端代码，作为 fallback）。 */
export type UiTextOverridesByLanguage = Record<'zh' | 'en', Record<string, string>>;

export interface UiTextBundle {
  version: number;
  updated_at: string | null;
  entries: Partial<UiTextOverridesByLanguage>;
}

export interface UiTextVersionSummary {
  id: number;
  created_at: string;
  operator: string | null;
  summary: string | null;
  changed_keys_count: number;
}

export interface UiTextVersionDetail extends UiTextVersionSummary {
  snapshot: Partial<UiTextOverridesByLanguage>;
}

export interface UiTextEntryPayload {
  key: string;
  language: 'zh' | 'en';
  text: string;
}

/** 后端文案键目录条目（默认文案由后端代码内置）。 */
export interface UiTextCatalogItem {
  key: string;
  group: 'notify' | 'bot' | string;
  default_text: string;
  override: Record<'zh' | 'en', string>;
}

export interface UiTextCatalogResponse {
  items: UiTextCatalogItem[];
}

/** 后端通知 / 机器人回复文案目录（免鉴权只读接口）。 */
export async function fetchUiTextCatalog(): Promise<UiTextCatalogResponse> {
  const { data } = await apiClient.get('/api/v1/ui-text/catalog', { silent: true });
  return data;
}

/** 文案配置后台接口（保存 / 重置 / 版本历史）。 */
export const uiTextApi = {
  getBundle: async (): Promise<UiTextBundle> => {
    const { data } = await apiClient.get('/api/v1/ui-text/bundle', { silent: true });
    return data;
  },

  saveEntries: async (items: UiTextEntryPayload[], summary?: string): Promise<{ version: number; updated_at: string | null }> => {
    const { data } = await apiClient.post('/api/v1/ui-text/entries', { items, summary });
    return data;
  },

  resetEntries: async (keys: string[], summary?: string): Promise<{ version: number; updated_at: string | null }> => {
    const { data } = await apiClient.post('/api/v1/ui-text/reset', { keys, summary });
    return data;
  },

  listVersions: async (limit = 50): Promise<{ items: UiTextVersionSummary[]; total: number }> => {
    const { data } = await apiClient.get('/api/v1/ui-text/versions', { params: { limit } });
    return data;
  },

  getVersion: async (id: number): Promise<UiTextVersionDetail> => {
    const { data } = await apiClient.get(`/api/v1/ui-text/versions/${id}`);
    return data;
  },

  restoreVersion: async (id: number): Promise<{ version: number; updated_at: string | null }> => {
    const { data } = await apiClient.post(`/api/v1/ui-text/versions/${id}/restore`);
    return data;
  },
};
