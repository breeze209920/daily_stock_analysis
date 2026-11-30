import { useCallback, useEffect, useRef } from 'react';
import { useOptionalAuth } from '../contexts/AuthContext';
import { platformApi, type PlatformActivityItem } from '../api/platform';

const BATCH_INTERVAL_MS = 5_000;
const BATCH_MAX_SIZE = 50;

const ACTIVITY_QUEUE_KEY = 'dsa:activity:queue';

type ActivityDraft = {
  activity_type: string;
  target?: string | null;
  title?: string | null;
  metadata?: Record<string, unknown> | null;
};

function loadQueue(): ActivityDraft[] {
  try {
    const raw = localStorage.getItem(ACTIVITY_QUEUE_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr : [];
  } catch {
    return [];
  }
}

function saveQueue(queue: ActivityDraft[]): void {
  try {
    localStorage.setItem(ACTIVITY_QUEUE_KEY, JSON.stringify(queue));
  } catch {
    /* ignore */
  }
}

/**
 * 活动记录自动埋点 + 批量上传。
 *
 * - track() 立即把活动写入 localStorage 队列（防止丢数据）
 * - 每 5s 或队列满 50 条时批量上传到服务端
 * - 上传成功后清空本地队列
 * - 未登录时不入队（避免匿名数据污染）
 */
export function useActivityTracker(): {
  track: (activity: ActivityDraft) => void;
} {
  const auth = useOptionalAuth();
  const isAuthed = Boolean(auth?.platformUser);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const flushingRef = useRef(false);

  const track = useCallback(
    (activity: ActivityDraft) => {
      if (!isAuthed) return;
      const queue = loadQueue();
      queue.push(activity);
      saveQueue(queue);
    },
    [isAuthed],
  );

  const flush = useCallback(async () => {
    if (!isAuthed || flushingRef.current) return;
    const queue = loadQueue();
    if (queue.length === 0) return;
    flushingRef.current = true;
    try {
      // 分批上传，每批最多 BATCH_MAX_SIZE 条
      while (queue.length > 0) {
        const batch = queue.splice(0, BATCH_MAX_SIZE);
        await platformApi.batchCreateUserActivity(batch);
        saveQueue(queue);
      }
    } catch {
      /* 上传失败保留队列，下次重试 */
    } finally {
      flushingRef.current = false;
    }
  }, [isAuthed]);

  // 定时批量上传
  useEffect(() => {
    if (!isAuthed) {
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      return;
    }
    timerRef.current = setInterval(() => void flush(), BATCH_INTERVAL_MS);
    return () => {
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [isAuthed, flush]);

  // 页面隐藏/关闭前尝试上传
  useEffect(() => {
    if (!isAuthed) return;
    const onHide = () => void flush();
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') void flush();
    };
    window.addEventListener('pagehide', onHide);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.removeEventListener('pagehide', onHide);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [isAuthed, flush]);

  return { track };
}

export type { ActivityDraft, PlatformActivityItem };
