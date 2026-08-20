import { useEffect, useRef } from 'react';
import useSWR from 'swr';
import { notificationsApi, type NotificationItem } from '../api/notifications';
import { notification } from '../components/common/Message';
import { useNavigate } from 'react-router-dom';

export function useGlobalAlerts() {
  const navigate = useNavigate();
  // Poll every 10 seconds for new alerts
  const { data, mutate } = useSWR(
    '/api/v1/alerts/notifications?channel=web',
    () => notificationsApi.getNotifications(1, 10),
    { refreshInterval: 10000 }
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
            description: content,
            duration: 10,
            placement: 'topRight',
            btn: (
              <button 
                className="text-cyan text-sm font-semibold hover:underline"
                onClick={() => {
                  notificationsApi.markAsRead(notif.id).then(() => mutate());
                  notification.destroy(notif.id.toString());
                  navigate('/locked-stocks');
                }}
              >
                去查看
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
