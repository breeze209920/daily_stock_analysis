import apiClient from './index';

export interface NotificationItem {
  id: number;
  triggerId: number;
  channel: string;
  success: boolean; // is_read for web channel
  created_at: string;
  diagnostics: string; // JSON containing title, content, level
}

export interface NotificationListResponse {
  items: NotificationItem[];
  total: number;
  page: number;
  page_size: number;
}

export const notificationsApi = {
  getNotifications: async (page = 1, pageSize = 20) => {
    const res = await apiClient.get<NotificationListResponse>('/api/v1/alerts/notifications', {
      params: { channel: 'web', page, page_size: pageSize },
      // 消息中心 10s 后台轮询：失败静默，避免频繁打断浏览
      silent: true,
    });
    return res.data;
  },

  markAsRead: async (id: number) => {
    const res = await apiClient.post<{ success: boolean }>(`/api/v1/notifications/${id}/read`);
    return res.data;
  },

  markAllAsRead: async () => {
    const res = await apiClient.post<{ success: boolean }>('/api/v1/notifications/read_all');
    return res.data;
  },
};
