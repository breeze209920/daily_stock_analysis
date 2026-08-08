import React, { useState } from 'react';
import { Bell, CheckCircle2 } from 'lucide-react';
import { Popover, Badge, Button, Spin, Empty } from 'antd';
import useSWR from 'swr';
import { notificationsApi } from '../../api/notifications';
import type { NotificationItem } from '../../api/notifications';
import dayjs from 'dayjs';
import relativeTime from 'dayjs/plugin/relativeTime';

dayjs.extend(relativeTime);

export const NotificationCenter: React.FC = () => {
  const [open, setOpen] = useState(false);
  const { data, mutate, isLoading } = useSWR('/api/v1/alerts/notifications?channel=web', () =>
    notificationsApi.getNotifications(1, 50)
  );

  const notifications = data?.items || [];
  const unreadCount = notifications.filter((n: NotificationItem) => !n.success).length;

  const handleMarkAsRead = async (id: number) => {
    await notificationsApi.markAsRead(id);
    mutate();
  };

  const handleMarkAllAsRead = async () => {
    await notificationsApi.markAllAsRead();
    mutate();
  };

  const content = (
    <div className="w-80 max-h-96 flex flex-col">
      <div className="flex justify-between items-center p-3 border-b border-border/60">
        <span className="font-semibold text-foreground">消息通知</span>
        {unreadCount > 0 && (
          <Button
            type="text"
            size="small"
            className="text-xs text-primary hover:text-primary-hover"
            onClick={handleMarkAllAsRead}
          >
            全部已读
          </Button>
        )}
      </div>
      <div className="flex-1 overflow-y-auto p-2 space-y-2">
        {isLoading ? (
          <div className="p-4 text-center">
            <Spin size="small" />
          </div>
        ) : notifications.length === 0 ? (
          <Empty description="暂无通知" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          notifications.map((notif: NotificationItem) => {
            let title = '通知';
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

            const isUnread = !notif.success;
            let dotColor = 'bg-blue-500';
            if (level === 1) dotColor = 'bg-red-500';
            if (level === 2) dotColor = 'bg-orange-500';

            return (
              <div
                key={notif.id}
                className={`relative p-3 rounded-xl border transition-colors ${
                  isUnread
                    ? 'border-primary/20 bg-primary/5 hover:bg-primary/10'
                    : 'border-border/40 bg-card hover:bg-hover'
                }`}
              >
                <div className="flex justify-between items-start mb-1">
                  <div className="flex items-center gap-2">
                    {isUnread && <span className={`w-2 h-2 rounded-full ${dotColor}`} />}
                    <span className="font-medium text-sm text-foreground">{title}</span>
                  </div>
                  <span className="text-[10px] text-muted-text">
                    {dayjs(notif.created_at).fromNow()}
                  </span>
                </div>
                {content && <p className="text-xs text-secondary-text mt-1">{content}</p>}
                {isUnread && (
                  <button
                    onClick={() => handleMarkAsRead(notif.id)}
                    className="absolute top-2 right-2 text-muted-text hover:text-primary transition-colors"
                    title="标记为已读"
                  >
                    <CheckCircle2 className="w-4 h-4" />
                  </button>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );

  return (
    <Popover
      content={content}
      trigger="click"
      open={open}
      onOpenChange={setOpen}
      placement="bottomRight"
      overlayClassName="notification-popover"
    >
      <button
        type="button"
        className="relative inline-flex h-10 w-10 items-center justify-center rounded-xl border border-border/70 bg-card/70 text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
      >
        <Badge count={unreadCount} size="small" offset={[-2, 2]}>
          <Bell className="h-5 w-5" />
        </Badge>
      </button>
    </Popover>
  );
};
