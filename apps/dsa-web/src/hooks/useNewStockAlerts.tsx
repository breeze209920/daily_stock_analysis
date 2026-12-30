import { useEffect } from 'react';
import useSWR from 'swr';
import { newStocksApi } from '../api/newStocks';
import { notification } from '../components/common';
import { useIpoStore } from '../stores/ipoStore';
import type { NewStockNotice } from '../types/newStocks';
import { playBeep } from '../utils/beep';
import { sendNotification } from '../utils/notificationUtils';

/** 今日新股提醒的 SWR key（页面与本 hook 共享同一份缓存） */
export const NEW_STOCK_ALERTS_SWR_KEY = 'new-stocks-alerts-today';

export interface UseNewStockAlertsResult {
  notices: NewStockNotice[];
  tradingDate: string | null;
  isLoading: boolean;
}

/**
 * 新股到期提醒订阅：每 60s 轮询 `alerts/today`，对「新出现」的 notice（按 key 去重，
 * 用 ipoStore.seenNoticeKeys 持久化）依次触发应用内 toast、提示音与系统通知。
 */
export function useNewStockAlerts(): UseNewStockAlertsResult {
  const { data, isLoading } = useSWR(
    NEW_STOCK_ALERTS_SWR_KEY,
    () => newStocksApi.alertsToday(),
    { refreshInterval: 60000, revalidateOnFocus: false, shouldRetryOnError: false },
  );

  const soundEnabled = useIpoStore((state) => state.soundEnabled);
  const systemNotifyEnabled = useIpoStore((state) => state.systemNotifyEnabled);
  const toastEnabled = useIpoStore((state) => state.toastEnabled);
  const seenNoticeKeys = useIpoStore((state) => state.seenNoticeKeys);
  const markNoticeSeen = useIpoStore((state) => state.markNoticeSeen);
  const pruneSeenKeys = useIpoStore((state) => state.pruneSeenKeys);

  useEffect(() => {
    const notices = data?.notices ?? [];
    if (notices.length === 0) {
      return;
    }

    const seen = new Set(seenNoticeKeys);
    const fresh = notices.filter((notice) => !seen.has(notice.key));

    fresh.forEach((notice) => {
      // 先落库去重，避免同一次轮询/重复渲染期间重复提醒
      markNoticeSeen(notice.key);

      if (toastEnabled) {
        const showToast = notice.severity === 'warning' ? notification.warning : notification.info;
        showToast({
          message: notice.title,
          alert: true,
          description: notice.message,
          duration: 12,
        });
      }

      // 转正提醒属于正向信息，不播放提示音
      if (soundEnabled && notice.noticeType !== 'promoted') {
        playBeep();
      }

      if (systemNotifyEnabled) {
        sendNotification(notice.title, notice.message);
      }
    });

    // 只保留今日 notice 的 key，清理历史残留
    pruneSeenKeys(notices.map((notice) => notice.key));
  }, [
    data,
    seenNoticeKeys,
    markNoticeSeen,
    pruneSeenKeys,
    toastEnabled,
    soundEnabled,
    systemNotifyEnabled,
  ]);

  return {
    notices: data?.notices ?? [],
    tradingDate: data?.tradingDate ?? null,
    isLoading,
  };
}
