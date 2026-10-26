import { useCallback, useEffect, useRef, useState } from 'react';
import { analysisApi } from '../../api/analysis';
import { getParsedApiError, type ParsedApiError } from '../../api/error';
import type { UiTextKey, UiTextParams } from '../../i18n/uiText';
import type { MarketReviewPayload } from '../../types/analysis';

type Translate = (key: UiTextKey, params?: UiTextParams) => string;

type MarketReviewNotice = {
  variant: 'success' | 'warning' | 'danger';
  title: string;
  message: string;
} | null;

type MarketReviewControllerOptions = {
  dashboardScrollRef: React.RefObject<HTMLElement | null>;
  notify: boolean;
  refreshMarketReviewHistory: (silent?: boolean) => Promise<void>;
  t: Translate;
};

/**
 * Isolates the market-review task lifecycle and polling state from the rest of
 * the homepage. Polling only starts after an explicit user action.
 */
export function useMarketReviewController({
  dashboardScrollRef,
  notify,
  refreshMarketReviewHistory,
  t,
}: MarketReviewControllerOptions) {
  const [isSubmittingMarketReview, setIsSubmittingMarketReview] = useState(false);
  const [isPollingMarketReview, setIsPollingMarketReview] = useState(false);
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

  const scrollMarketReviewFeedbackIntoView = useCallback(() => {
    const scrollContainer = dashboardScrollRef.current;
    if (!scrollContainer) return;
    if (typeof scrollContainer.scrollTo === 'function') {
      scrollContainer.scrollTo({ top: 0, behavior: 'smooth' });
      return;
    }
    scrollContainer.scrollTop = 0;
  }, [dashboardScrollRef]);

  useEffect(() => stopMarketReviewPolling, [stopMarketReviewPolling]);

  const clearMarketReviewState = useCallback(() => {
    stopMarketReviewPolling();
    setMarketReviewReport(null);
    setMarketReviewPayload(null);
    setMarketReviewNotice(null);
    setMarketReviewError(null);
  }, [stopMarketReviewPolling]);

  const pollMarketReviewStatus = useCallback(async (taskId: string) => {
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
        scrollMarketReviewFeedbackIntoView();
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
            message: marketReviewText
              ? t('home.marketReviewCompletedWithReport')
              : t('home.marketReviewCompletedWithoutReport'),
          });
          setMarketReviewError(null);
          await refreshMarketReviewHistory(true);
          scrollMarketReviewFeedbackIntoView();
          return false;
        }

        if (status.status === 'failed') {
          stopMarketReviewPolling();
          setMarketReviewReport(null);
          setMarketReviewPayload(null);
          setMarketReviewError(getParsedApiError({
            response: {
              status: 500,
              data: {
                error: 'market_review_failed',
                message: status.error || t('home.marketReviewFailed'),
              },
            },
          }));
          setMarketReviewNotice(null);
          scrollMarketReviewFeedbackIntoView();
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
        scrollMarketReviewFeedbackIntoView();
        return false;
      } catch (error: unknown) {
        if (attempts >= maxAttempts) {
          stopMarketReviewPolling();
          setMarketReviewReport(null);
          setMarketReviewPayload(null);
          setMarketReviewError(getParsedApiError(error));
          setMarketReviewNotice(null);
          scrollMarketReviewFeedbackIntoView();
          return false;
        }
        return true;
      }
    };

    if (await poll()) {
      setIsPollingMarketReview(true);
      marketReviewPollTimer.current = window.setInterval(() => {
        void poll().then((shouldContinue) => {
          if (!shouldContinue) stopMarketReviewPolling();
        });
      }, intervalMs);
    }
  }, [
    refreshMarketReviewHistory,
    scrollMarketReviewFeedbackIntoView,
    stopMarketReviewPolling,
    t,
  ]);

  const handleForceReleaseLock = useCallback(async () => {
    setIsUnlockingMarketReview(true);
    try {
      const response = await analysisApi.forceReleaseMarketReviewLock();
      setIs409Locked(false);
      setMarketReviewError(null);
      setMarketReviewNotice({
        variant: 'success',
        title: '锁已解除',
        message: response.message,
      });
    } catch (error) {
      setMarketReviewError(getParsedApiError(error));
    } finally {
      setIsUnlockingMarketReview(false);
    }
  }, []);

  const handleTriggerMarketReview = useCallback(async () => {
    setIsSubmittingMarketReview(true);
    setMarketReviewNotice(null);
    setMarketReviewError(null);
    setMarketReviewReport(null);
    setMarketReviewPayload(null);
    setIs409Locked(false);
    scrollMarketReviewFeedbackIntoView();

    try {
      const result = await analysisApi.triggerMarketReview({ sendNotification: notify });
      setMarketReviewNotice({
        variant: 'success',
        title: t('home.marketReviewSubmitted'),
        message: result.message,
      });
      scrollMarketReviewFeedbackIntoView();
      if (result.taskId) await pollMarketReviewStatus(result.taskId);
    } catch (error: unknown) {
      const raw = error as { response?: { status?: number } };
      if (raw?.response?.status === 409) {
        setIs409Locked(true);
        setMarketReviewNotice(null);
      } else {
        setMarketReviewError(getParsedApiError(error));
        setMarketReviewNotice(null);
      }
      scrollMarketReviewFeedbackIntoView();
    } finally {
      setIsSubmittingMarketReview(false);
    }
  }, [
    notify,
    pollMarketReviewStatus,
    scrollMarketReviewFeedbackIntoView,
    t,
  ]);

  return {
    marketReviewReport,
    marketReviewPayload,
    marketReviewNotice,
    marketReviewError,
    setMarketReviewError,
    is409Locked,
    isUnlockingMarketReview,
    isMarketReviewRunning: isSubmittingMarketReview || isPollingMarketReview,
    clearMarketReviewState,
    handleForceReleaseLock,
    handleTriggerMarketReview,
  };
}
