/**
 * apiClient（最小可用实现）
 *
 * 目标路径：apps/dsa-web/src/api/index.ts（工程里通常已存在）
 * 接入时：删除本文件，直接用工程既有 apiClient。
 * 本实现返回 Promise<ApiEnvelope<T>>，与 holdingsBridge.ts 的 unwrap 约定一致。
 */
export interface ApiEnvelope<T> {
  code: number;
  data: T;
  msg: string;
}

const apiClient = {
  async get<T>(url: string): Promise<T> {
    const r = await fetch(url, { credentials: 'include' });
    if (!r.ok) throw new Error(`GET ${url} ${r.status}`);
    return r.json() as Promise<T>;
  },
  async post<T>(url: string, body: unknown): Promise<T> {
    const r = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify(body),
    });
    if (!r.ok) throw new Error(`POST ${url} ${r.status}`);
    return r.json() as Promise<T>;
  },
};

export default apiClient;
