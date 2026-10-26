import { useEffect, useMemo } from 'react';
import api from '../../api/index';
import type { UiTextKey, UiTextParams } from '../../i18n/uiText';
import {
  isSignalsWaitActive,
  setSignalsWaitActive,
  summarizeDailyPicks,
  useRecommendationSignalStore,
} from '../../stores/recommendationSignalStore';
import type { HistoryItem, StockBarItem, TaskInfo } from '../../types/analysis';

type Translate = (key: UiTextKey, params?: UiTextParams) => string;

type HomeInsightsOptions = {
  marketReviewHistoryItems: HistoryItem[];
  stockBarItems: StockBarItem[];
  activeTasks: TaskInfo[];
  t: Translate;
};

const SIGNALS_SCAN_POLL_MS = 5000;
const SIGNALS_SCAN_MAX_WAIT_MS = 8 * 60 * 1000;

/**
 * Centralizes derived homepage summaries and the opt-in daily-signal scan.
 * No network work in this module runs synchronously during the initial render.
 */
export function useHomeInsights({
  marketReviewHistoryItems,
  stockBarItems,
  activeTasks,
  t,
}: HomeInsightsOptions) {
  const mergedStockBarItems = useMemo<StockBarItem[]>(() => {
    const latestMarketReview = marketReviewHistoryItems[0];
    const stockItems = stockBarItems.filter((item) => item.stockCode !== 'MARKET');
    if (!latestMarketReview) return stockItems;

    const marketReviewItem: StockBarItem = {
      id: latestMarketReview.id,
      stockCode: 'MARKET',
      stockName: latestMarketReview.stockName || t('home.marketReview'),
      reportType: 'market_review',
      sentimentScore: latestMarketReview.sentimentScore,
      operationAdvice: latestMarketReview.operationAdvice,
      analysisCount: Math.max(marketReviewHistoryItems.length, 1),
      lastAnalysisTime: latestMarketReview.createdAt,
      modelUsed: latestMarketReview.modelUsed,
      marketPhaseSummary: latestMarketReview.marketPhaseSummary,
    };

    return [marketReviewItem, ...stockItems].sort((left, right) => {
      const leftTime = left.lastAnalysisTime ? Date.parse(left.lastAnalysisTime) : 0;
      const rightTime = right.lastAnalysisTime ? Date.parse(right.lastAnalysisTime) : 0;
      return rightTime - leftTime;
    });
  }, [marketReviewHistoryItems, stockBarItems, t]);

  const { marketScore, marketTrend, marketHistoryScores, marketSectors } = useMemo(() => {
    const latest = marketReviewHistoryItems?.[0];
    const score = latest?.sentimentScore;
    let trend: 'up' | 'down' | 'flat' | undefined;
    if (score !== undefined) {
      if (score >= 60) trend = 'up';
      else if (score <= 40) trend = 'down';
      else trend = 'flat';
    }
    const historyScores = marketReviewHistoryItems
      .slice(0, 10)
      .map((item) => item.sentimentScore)
      .filter((item): item is number => item !== undefined && item !== null)
      .reverse();
    return {
      marketScore: score,
      marketTrend: trend,
      marketHistoryScores: historyScores,
      marketSectors: latest?.sectors,
    };
  }, [marketReviewHistoryItems]);

  const taskProgressByCode = useMemo(() => {
    const progressMap = new Map<string, number>();
    activeTasks.forEach((task) => {
      const code = (task.stockCode || '').trim();
      if (!code || (task.status !== 'pending' && task.status !== 'processing')) return;
      const progress = typeof task.progress === 'number' ? task.progress : 0;
      progressMap.set(code, Math.max(progressMap.get(code) ?? 0, progress));
    });
    return progressMap;
  }, [activeTasks]);

  const overviewWatchlist = useMemo(() => {
    const nonMarketItems = mergedStockBarItems.filter((item) => item.stockCode !== 'MARKET');
    const now = new Date();
    const analyzedToday = nonMarketItems.filter((item) => {
      if (!item.lastAnalysisTime) return false;
      const parsed = new Date(item.lastAnalysisTime);
      if (Number.isNaN(parsed.getTime())) return false;
      return (
        parsed.getFullYear() === now.getFullYear()
        && parsed.getMonth() === now.getMonth()
        && parsed.getDate() === now.getDate()
      );
    }).length;
    return { total: nonMarketItems.length, analyzedToday };
  }, [mergedStockBarItems]);

  const dailySignals = useRecommendationSignalStore((state) => state.dailySignals);
  const setDailySignals = useRecommendationSignalStore((state) => state.setDailySignals);
  const signalsLoading = useRecommendationSignalStore((state) => state.dailySignalsLoading);
  const setSignalsLoading = useRecommendationSignalStore(
    (state) => state.setDailySignalsLoading,
  );

  useEffect(() => {
    setSignalsWaitActive(true);
    return () => setSignalsWaitActive(false);
  }, []);

  useEffect(() => {
    let cancelled = false;
    let idleId: number | null = null;
    const scheduler = window as Window & {
      requestIdleCallback?: (callback: () => void, options?: { timeout: number }) => number;
      cancelIdleCallback?: (id: number) => void;
    };
    const loadCachedSignals = () => {
      void (async () => {
        try {
          const response = await api.get('/api/v1/recommendation/daily-picks');
          if (cancelled || !(response.data?.scanned_at ?? '')) return;
          const summary = summarizeDailyPicks(response.data);
          if (summary) setDailySignals(summary);
        } catch {
          // Keep the placeholder when the optional cache endpoint is unavailable.
        }
      })();
    };

    if (scheduler.requestIdleCallback) {
      idleId = scheduler.requestIdleCallback(loadCachedSignals, { timeout: 1500 });
    } else {
      idleId = window.setTimeout(loadCachedSignals, 500);
    }

    return () => {
      cancelled = true;
      if (idleId === null) return;
      if (scheduler.cancelIdleCallback) scheduler.cancelIdleCallback(idleId);
      else window.clearTimeout(idleId);
    };
  }, [setDailySignals]);

  const loadDailySignals = async () => {
    if (signalsLoading) return;
    setSignalsLoading(true);
    try {
      let baselineScannedAt = '';
      try {
        const before = await api.get('/api/v1/recommendation/daily-picks');
        baselineScannedAt = before.data?.scanned_at ?? '';
      } catch {
        // An empty baseline still detects the first persisted scan timestamp.
      }

      await api.post('/api/v1/recommendation/refresh');
      const deadline = Date.now() + SIGNALS_SCAN_MAX_WAIT_MS;
      let freshPayload: unknown = null;
      while (Date.now() < deadline) {
        if (!isSignalsWaitActive()) return;
        try {
          const picks = await api.get('/api/v1/recommendation/daily-picks');
          const scannedAt: string = picks.data?.scanned_at ?? '';
          if (scannedAt && scannedAt !== baselineScannedAt) {
            freshPayload = picks.data;
            break;
          }
        } catch {
          // Transient polling failures do not invalidate the current wait.
        }
        await new Promise((resolve) => window.setTimeout(resolve, SIGNALS_SCAN_POLL_MS));
      }
      if (!freshPayload) return;
      const summary = summarizeDailyPicks(freshPayload);
      if (summary) setDailySignals(summary);
    } catch {
      // Keep the placeholder when scanning is unavailable.
    } finally {
      setSignalsLoading(false);
    }
  };

  return {
    mergedStockBarItems,
    marketScore,
    marketTrend,
    marketHistoryScores,
    marketSectors,
    taskProgressByCode,
    overviewWatchlist,
    dailySignals,
    signalsLoading,
    loadDailySignals,
  };
}
