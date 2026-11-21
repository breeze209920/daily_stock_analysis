/**
 * 独立记事本 API（/api/v1/notepad）。
 *
 * 笔记落在登录用户自己的 per-user 库（按账号隔离、随账号备份），
 * 变更走既有 sync 事件推给同账号其它设备。
 */
import apiClient from './index';

const BASE = '/api/v1/notepad';

export interface NoteItem {
  id: number;
  title: string;
  content: string;
  pinned: boolean;
  created_at: string | null;
  updated_at: string | null;
}

const unwrap = <T,>(payload: unknown): T => (payload as { data?: T }).data as T;

export const notepadApi = {
  list: async (params: { keyword?: string; limit?: number } = {}): Promise<NoteItem[]> => {
    const response = await apiClient.get<unknown>(BASE, { params, silent: true });
    return unwrap<{ items: NoteItem[] }>(response)?.items ?? [];
  },

  create: async (body: { title?: string; content?: string; pinned?: boolean }): Promise<NoteItem> => {
    const response = await apiClient.post<unknown>(BASE, body);
    return unwrap<{ item: NoteItem }>(response).item;
  },

  update: async (
    id: number,
    body: { title?: string; content?: string; pinned?: boolean },
  ): Promise<NoteItem> => {
    const response = await apiClient.patch<unknown>(`${BASE}/${id}`, body);
    return unwrap<{ item: NoteItem }>(response).item;
  },

  remove: async (id: number): Promise<void> => {
    await apiClient.delete(`${BASE}/${id}`);
  },

  clear: async (): Promise<number> => {
    const response = await apiClient.delete<unknown>(BASE);
    return unwrap<{ deleted: number }>(response)?.deleted ?? 0;
  },
};
