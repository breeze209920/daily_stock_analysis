import apiClient from './index';

export interface ServerTreeEntry {
  name: string;
  type: 'dir' | 'file';
  path: string;
  size: number | null;
  mtime: string | null;
  md5: string | null;
}

export interface ServerTreeResponse {
  root: string;
  path: string;
  version: Record<string, unknown>;
  entries: ServerTreeEntry[];
}

/** 服务器部署信息：目录浏览 + 版本指纹。 */
export const systemApi = {
  /** 清理整个系统缓存（天气 / 股票指数等后端内存缓存）。 */
  clearCache: async (): Promise<void> => {
    await apiClient.post('/api/v1/system/cache/clear');
  },

  /** 浏览服务器部署目录（需登录；hash=true 时对文件计算 md5 便于与本地核对）。 */
  getServerTree: async (path = '', hash = false): Promise<ServerTreeResponse> => {
    const { data } = await apiClient.get<ServerTreeResponse>('/api/v1/system/tree', {
      params: { path, hash },
    });
    return data;
  },
};
