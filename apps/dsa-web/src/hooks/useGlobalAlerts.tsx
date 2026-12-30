import { useEffect, useRef } from 'react';
import useSWR from 'swr';
import { notificationsApi, type NotificationItem } from '../api/notifications';
import { notification } from '../components/common/Message';
import { useNavigate } from 'react-router-dom';
import { useStockPoolStore } from '../stores/stockPoolStore';
import { pollIntervalMs } from '../utils/realtime';
import { uiText } from '../i18n/translate';

export function useGlobalAlerts() {
  const navigate = useNavigate();
  // 未读提醒轮询：盘中 15s、收盘后 60s（提醒本身由后台分钟级评测产出，没必要一直 10s）
  const { data, mutate } = useSWR(
    '/api/v1/alerts/notifications?channel=web',
    () => notificationsApi.getNotifications(1, 10),
    { refreshInterval: () => pollIntervalMs(15_000, 60_000) }
  );

  const seenIdsRef = useRef<Set<number>>(new Set());

  useEffect(() => {
    if (!data?.items) return;
    
    data.items.forEach((notif: NotificationItem) => {
      // If we haven't seen it and it's unread
      if (!seenIdsRef.current.has(notif.id) && !notif.success) {
        seenIdsRef.current.add(notif.id);

        let title = '系统通知';
        let content = '';
        let level = 3;
        try {
          if (notif.diagnostics) {
            const diag = JSON.parse(notif.diagnostics);
            title = diag.title || title;
            content = diag.content || '';
            level = diag.level || 3;
          }
        } catch {
          // ignore
        }

        // Only pop up toast for level 1 (Critical) or level 2 (Warning)
        if (level === 1 || level === 2) {
          const type = level === 1 ? 'error' : 'warning';
          
          notification[type]({
            message: title,
            alert: true,
            description: content,
            duration: 10,
            placement: 'topRight',
            btn: (
              <button 
                className="text-cyan text-sm font-semibold hover:underline"
                onClick={() => {
                  notificationsApi.markAsRead(notif.id).then(() => mutate());
                  notification.destroy(notif.id.toString());
                  // 原 /locked-stocks 路由并不存在（死链）；锁定个股就在首页 T+0 实时监控矩阵里
                  useStockPoolStore.getState().markT0Nav();
                  navigate('/');
                }}
              >
                {uiText('auto.hooks.1')}
              </button>
            ),
            key: notif.id.toString(),
            onClose: () => {
              // mark read on close? maybe not automatically, let them do it from center if missed
            }
          });
        }
      }
    });
  }, [data, navigate, mutate]);
}
