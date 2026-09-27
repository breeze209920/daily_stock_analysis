

import React from 'react';
import { createRoot, type Root } from 'react-dom/client';

type NoticeType = 'success' | 'error' | 'info' | 'warning';
type NoticeConfig = {
  message: React.ReactNode;
  description?: React.ReactNode;
  key?: React.Key;
  duration?: number;
  placement?: string;
  className?: string;
  onClick?: () => void;
  [key: string]: any;
};

type Notice = NoticeConfig & {
  id: string;
  type: NoticeType;
};

let notices: Notice[] = [];
let host: HTMLElement | null = null;
let root: Root | null = null;
let noticeSequence = 0;
const dismissTimers = new Map<string, number>();

/**
 * 提示浮窗配色：跟随深浅主题。
 * 深色主题：高饱和深底 + 浅色字；浅色主题：浅底 + 深色语义字，
 * 避免浅色界面里弹出「黑块」浮窗。
 */
const TYPE_STYLES: Record<NoticeType, string> = {
  success: 'border-emerald-500/40 bg-emerald-50/95 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-950/95 dark:text-emerald-100',
  error: 'border-red-500/40 bg-red-50/95 text-red-700 dark:border-red-500/35 dark:bg-red-950/95 dark:text-red-100',
  info: 'border-sky-500/40 bg-sky-50/95 text-sky-700 dark:border-sky-500/30 dark:bg-sky-950/95 dark:text-sky-100',
  warning: 'border-amber-500/40 bg-amber-50/95 text-amber-700 dark:border-amber-500/35 dark:bg-amber-950/95 dark:text-amber-100',
};

function ensureHost(): HTMLElement | null {
  if (typeof document === 'undefined') return null;
  if (host?.isConnected) return host;

  host = document.createElement('div');
  host.setAttribute('data-global-message-host', 'true');
  host.className = 'fixed right-4 top-4 z-[10000] flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2';
  document.body.appendChild(host);
  root = createRoot(host);
  return host;
}

function renderNotices() {
  if (!ensureHost() || !root) return;
  root.render(
    <>
      {notices.map((notice) => (
        <div
          key={notice.id}
          role={notice.type === 'error' ? 'alert' : 'status'}
          onClick={notice.onClick}
          className={`cursor-pointer rounded-xl border px-4 py-3 shadow-2xl backdrop-blur-sm transition-opacity ${TYPE_STYLES[notice.type]} ${notice.className || ''}`}
        >
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <div className="text-sm font-semibold">{notice.message}</div>
              {notice.description ? <div className="mt-1 text-xs opacity-85">{notice.description}</div> : null}
            </div>
            <button
              type="button"
              aria-label="关闭通知"
              className="shrink-0 text-lg leading-none opacity-70 hover:opacity-100"
              onClick={(event) => {
                event.stopPropagation();
                destroyNotice(notice.key ?? notice.id);
              }}
            >
              ×
            </button>
          </div>
        </div>
      ))}
    </>,
  );
}

function removeNotice(id: React.Key) {
  notices = notices.filter((notice) => notice.id !== String(id) && notice.key !== id);
  const timer = dismissTimers.get(String(id));
  if (timer !== undefined) {
    window.clearTimeout(timer);
    dismissTimers.delete(String(id));
  }
  renderNotices();
}

function destroyNotice(id: React.Key) {
  removeNotice(id);
}

function pushNotice(type: NoticeType, args: string | NoticeConfig) {
  const config: NoticeConfig = typeof args === 'string' ? { message: args } : args;
  const id = String(config.key ?? `message-${Date.now()}-${noticeSequence++}`);
  const notice: Notice = { ...config, id, type };

  if (config.key !== undefined) {
    notices = notices.filter((item) => item.key !== config.key);
  }
  notices = [...notices, notice];
  renderNotices();

  const duration = config.duration ?? 4.5;
  if (duration > 0 && typeof window !== 'undefined') {
    const timer = window.setTimeout(() => removeNotice(config.key ?? id), duration * 1000);
    dismissTimers.set(id, timer);
  }
  return () => removeNotice(config.key ?? id);
}

export const MessageContainer: React.FC = () => null;

export const AppMessage = {
  success: (args: string | NoticeConfig) => pushNotice('success', args),
  error: (args: string | NoticeConfig) => pushNotice('error', args),
  info: (args: string | NoticeConfig) => pushNotice('info', args),
  warning: (args: string | NoticeConfig) => pushNotice('warning', args),
  destroy: (key?: React.Key) => {
    if (key === undefined) {
      notices = [];
      dismissTimers.forEach((timer) => window.clearTimeout(timer));
      dismissTimers.clear();
      renderNotices();
      return;
    }
    removeNotice(key);
  },
};

export const notification = AppMessage;
export const message = AppMessage;
