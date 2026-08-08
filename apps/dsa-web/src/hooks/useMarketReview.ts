import { useState, useCallback, useRef, useEffect } from 'react';
import { analysisApi } from '../api/analysis';
import { getParsedApiError, type ParsedApiError } from '../api/error';
import type { MarketReviewPayload } from '../types/analysis';

export type MarketReviewNotice = {
  variant: 'success' | 'warning' | 'danger';
  title: string;
  message: string;
} | null;

interface UseMarketReviewProps {
  t: (key: string, options?: any) => string;
  refreshMarketReviewHistory: (silent?: boolean) => Promise<void>;
  scrollFeedbackIntoView: () => void;
  notify: boolean;
  setMarketReviewErrorExternal?: (error: ParsedApiError | null) => void;
}

export const useMarketReview = ({
  t,
  refreshMarketReviewHistory,
  scrollFeedbackIntoView,
  notify,
  setMarketReviewErrorExternal
}: UseMarketReviewProps) => {
  const [isSubmittingMarketReview, setIsSubmittingMarketReview] = useState(false);
  const [isPollingMarketReview, setIsPollingMarketReview] = useState(false);
  const isMarketReviewRunning = isSubmittingMarketReview || isPollingMarketReview;

  const [marketReviewNotice, setMarketReviewNotice] = useState<MarketReviewNotice>(null);
  const [marketReviewError, setMarketReviewError] = useState<ParsedApiError | null>(null);
  const [is409Locked, setIs409Locked] = useState(false);
  const [isUnlockingMarketReview, setIsUnlockingMarketReview] = useState(false);

  const [marketReviewReport, setMarketReviewReport] = useState<string | null>(null);
  const [marketReviewPayload, setMarketReviewPayload] = useState<MarketReviewPayload | null>(null);

  const marketReviewPollTimer = useRef<number | null>(null);

  const stopMarketReviewPolling = useCallback(() => {
    if (marketReviewPollTimer.current !== null) {
      window.clearInterval(marketReviewPollTimer.current);
      marketReviewPollTimer.current = null;
    }
    setIsPollingMarketReview(false);
  }, []);

  useEffect(() => stopMarketReviewPolling, [stopMarketReviewPolling]);

  const clearMarketReviewState = useCallback(() => {
    stopMarketReviewPolling();
    setMarketReviewReport(null);
    setMarketReviewPayload(null);
    setMarketReviewNotice(null);
    setMarketReviewError(null);
    if (setMarketReviewErrorExternal) setMarketReviewErrorExternal(null);
  }, [stopMarketReviewPolling, setMarketReviewErrorExternal]);

  const pollMarketReviewStatus = useCallback(
    async (taskId: string) => {
      stopMarketReviewPolling();

      const maxAttempts = 240;
      const intervalMs = 2000;
      let attempts = 0;

      const poll = async (): Promise<boolean> => {
        if (attempts >= maxAttempts) {
          stopMarketReviewPolling();
          setMarketReviewReport(null);
          setMarketReviewPayload(null);
          setMarketReviewNotice({
            variant: 'danger',
            title: t('home.marketReviewTimeout'),
            message: t('home.marketReviewTimeoutMessage'),
          });
          scrollFeedbackIntoView();
          return false;
        }

        attempts += 1;

        try {
          const status = await analysisApi.getStatus(taskId);
          if (status.status === 'pending' || status.status === 'processing') {
            setMarketReviewReport(null);
            setMarketReviewPayload(null);
            const progress = typeof status.progress === 'number'
              ? `${status.progress}%`
              : t('home.progressActive');
            setMarketReviewNotice({
              variant: 'warning',
              title: t('home.marketReviewInProgress'),
              message: t('home.taskStatus', { status: status.status, progress }),
            });
            return true;
          }

          if (status.status === 'completed') {
            stopMarketReviewPolling();
            const marketReviewText = typeof status.marketReviewReport === 'string'
              ? status.marketReviewReport
              : '';
            setMarketReviewReport(marketReviewText ? marketReviewText.trim() : null);
            setMarketReviewPayload(status.marketReviewPayload ?? null);
            setMarketReviewNotice({
              variant: 'success',
              title: t('home.marketReviewCompleted'),
              message: marketReviewText ? t('home.marketReviewCompletedWithReport') : t('home.marketReviewCompletedWithoutReport'),
            });
            setMarketReviewError(null);
            if (setMarketReviewErrorExternal) setMarketReviewErrorExternal(null);
            await refreshMarketReviewHistory(true);
            scrollFeedbackIntoView();
            return false;
          }

          if (status.status === 'failed') {
            stopMarketReviewPolling();
            setMarketReviewReport(null);
            setMarketReviewPayload(null);
            const errorObj = getParsedApiError({
              response: {
                status: 500,
                data: {
                  error: 'market_review_failed',
                  message: status.error || t('home.marketReviewFailed'),
                },
              },
            });
            setMarketReviewError(errorObj);
            if (setMarketReviewErrorExternal) setMarketReviewErrorExternal(errorObj);
            setMarketReviewNotice(null);
            scrollFeedbackIntoView();
            return false;
          }

          stopMarketReviewPolling();
          setMarketReviewReport(null);
          setMarketReviewPayload(null);
          setMarketReviewNotice({
            variant: 'danger',
            title: t('home.marketReviewUnknownStatus'),
            message: t('home.unknownTaskStatus', { status: status.status }),
          });
          scrollFeedbackIntoView();
          return false;
        } catch (err: unknown) {
          const parsed = getParsedApiError(err);
          if (attempts >= maxAttempts) {
            stopMarketReviewPolling();
            setMarketReviewReport(null);
            setMarketReviewPayload(null);
            setMarketReviewError(parsed);
            if (setMarketReviewErrorExternal) setMarketReviewErrorExternal(parsed);
            setMarketReviewNotice(null);
            scrollFeedbackIntoView();
            return false;
          }
          return true;
        }
      };

      if (await poll()) {
        setIsPollingMarketReview(true);
        marketReviewPollTimer.current = window.setInterval(() => {
          void poll().then((shouldContinue) => {
            if (!shouldContinue) {
              stopMarketReviewPolling();
            }
          });
        }, intervalMs);
      }
    },
    [refreshMarketReviewHistory, scrollFeedbackIntoView, stopMarketReviewPolling, t, setMarketReviewErrorExternal],
  );

  const handleForceReleaseLock = useCallback(async () => {
    setIsUnlockingMarketReview(true);
    try {
      const res = await analysisApi.forceReleaseMarketReviewLock();
      setIs409Locked(false);
      setMarketReviewError(null);
      if (setMarketReviewErrorExternal) setMarketReviewErrorExternal(null);
      setMarketReviewNotice({
        variant: 'success',
        title: '锁已解除',
        message: res.message,
      });
    } catch (err) {
      const errorObj = getParsedApiError(err);
      setMarketReviewError(errorObj);
      if (setMarketReviewErrorExternal) setMarketReviewErrorExternal(errorObj);
    } finally {
      setIsUnlockingMarketReview(false);
    }
  }, [setMarketReviewErrorExternal]);

  const handleTriggerMarketReview = useCallback(async () => {
    setIsSubmittingMarketReview(true);
    setMarketReviewNotice(null);
    setMarketReviewError(null);
    if (setMarketReviewErrorExternal) setMarketReviewErrorExternal(null);
    setMarketReviewReport(null);
    setMarketReviewPayload(null);
    setIs409Locked(false);
    scrollFeedbackIntoView();
    try {
      const result = await analysisApi.triggerMarketReview({ sendNotification: notify });
      setMarketReviewNotice({
        variant: 'success',
        title: t('home.marketReviewSubmitted'),
        message: result.message,
      });
      scrollFeedbackIntoView();

      if (result.taskId) {
        await pollMarketReviewStatus(result.taskId);
      }
    } catch (err: unknown) {
      const raw = err as { response?: { status?: number } };
      const httpStatus = raw?.response?.status;
      if (httpStatus === 409) {
        setIs409Locked(true);
        setMarketReviewNotice(null);
      } else {
        const errorObj = getParsedApiError(err);
        setMarketReviewError(errorObj);
        if (setMarketReviewErrorExternal) setMarketReviewErrorExternal(errorObj);
        setMarketReviewNotice(null);
      }
      scrollFeedbackIntoView();
    } finally {
      setIsSubmittingMarketReview(false);
    }
  }, [notify, pollMarketReviewStatus, scrollFeedbackIntoView, t, setMarketReviewErrorExternal]);

  return {
    isSubmittingMarketReview,
    isPollingMarketReview,
    isMarketReviewRunning,
    marketReviewNotice,
    marketReviewError,
    is409Locked,
    isUnlockingMarketReview,
    marketReviewReport,
    marketReviewPayload,
    clearMarketReviewState,
    handleForceReleaseLock,
    handleTriggerMarketReview,
    setMarketReviewError,
  };
};
