import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useMarketReview } from '../useMarketReview';
import { analysisApi } from '../../api/analysis';

vi.mock('../../api/analysis', () => ({
  analysisApi: {
    triggerMarketReview: vi.fn(),
    getStatus: vi.fn(),
    forceReleaseMarketReviewLock: vi.fn(),
  },
}));

const t = (key: string) => key;
const refreshMarketReviewHistory = vi.fn().mockResolvedValue(undefined);
const scrollFeedbackIntoView = vi.fn();

const props = () => ({
  t,
  refreshMarketReviewHistory,
  scrollFeedbackIntoView,
  notify: true,
});

const render = (over: Partial<Parameters<typeof useMarketReview>[0]> = {}) =>
  renderHook(() => useMarketReview({ ...props(), ...over }));

describe('useMarketReview', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    refreshMarketReviewHistory.mockResolvedValue(undefined);
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('submits a market review and reports success without task polling', async () => {
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValueOnce({
      status: 'accepted',
      message: '已提交',
      sendNotification: true,
    } as never);

    const { result } = render();

    await act(async () => {
      await result.current.handleTriggerMarketReview();
    });

    expect(analysisApi.triggerMarketReview).toHaveBeenCalledWith({ sendNotification: true });
    expect(result.current.marketReviewNotice?.variant).toBe('success');
    expect(result.current.isSubmittingMarketReview).toBe(false);
    expect(result.current.isMarketReviewRunning).toBe(false);
  });

  it('sets 409 locked state on duplicate submission', async () => {
    vi.mocked(analysisApi.triggerMarketReview).mockRejectedValueOnce({
      response: { status: 409 },
    } as never);

    const { result } = render();

    await act(async () => {
      await result.current.handleTriggerMarketReview();
    });

    expect(result.current.is409Locked).toBe(true);
    expect(result.current.marketReviewNotice).toBeNull();
    expect(result.current.isSubmittingMarketReview).toBe(false);
  });

  it('records non-409 submission errors', async () => {
    vi.mocked(analysisApi.triggerMarketReview).mockRejectedValueOnce({
      response: { status: 500, data: { message: '后端失败' } },
    } as never);

    const { result } = render();

    await act(async () => {
      await result.current.handleTriggerMarketReview();
    });

    expect(result.current.marketReviewError).not.toBeNull();
    expect(result.current.isSubmittingMarketReview).toBe(false);
  });

  it('polls task status to completed and stores the report', async () => {
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValueOnce({
      status: 'accepted',
      message: '已提交',
      sendNotification: true,
      taskId: 'task-1',
    } as never);
    vi.mocked(analysisApi.getStatus).mockResolvedValueOnce({
      taskId: 'task-1',
      status: 'processing',
      progress: 40,
    } as never).mockResolvedValueOnce({
      taskId: 'task-1',
      status: 'completed',
      marketReviewReport: '# 复盘',
      marketReviewPayload: { mode: 'daily' },
    } as never);

    const { result } = render();

    await act(async () => {
      await result.current.handleTriggerMarketReview();
    });

    // 第一轮 poll 立即执行（processing），随后等待 interval
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });

    expect(result.current.marketReviewReport).toBe('# 复盘');
    expect(result.current.marketReviewPayload).toEqual({ mode: 'daily' });
    expect(result.current.marketReviewNotice?.variant).toBe('success');
    expect(refreshMarketReviewHistory).toHaveBeenCalledWith(true);
    expect(result.current.isPollingMarketReview).toBe(false);
  });

  it('handles failed task status', async () => {
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValueOnce({
      status: 'accepted',
      message: '已提交',
      sendNotification: true,
      taskId: 'task-1',
    } as never);
    vi.mocked(analysisApi.getStatus).mockResolvedValueOnce({
      taskId: 'task-1',
      status: 'failed',
      error: '模型超时',
    } as never);

    const { result } = render();

    await act(async () => {
      await result.current.handleTriggerMarketReview();
    });

    expect(result.current.marketReviewNotice).toBeNull();
    expect(result.current.marketReviewError).not.toBeNull();
  });

  it('force releases the review lock', async () => {
    vi.mocked(analysisApi.forceReleaseMarketReviewLock).mockResolvedValueOnce({
      status: 'released',
      wasLocked: true,
      message: '已释放',
    } as never);

    const { result } = render();

    await act(async () => {
      await result.current.handleForceReleaseLock();
    });

    expect(result.current.marketReviewNotice?.message).toBe('已释放');
    expect(result.current.isUnlockingMarketReview).toBe(false);
  });

  it('records errors while force releasing the lock', async () => {
    vi.mocked(analysisApi.forceReleaseMarketReviewLock).mockRejectedValueOnce({
      response: { status: 500, data: { message: '失败' } },
    } as never);

    const { result } = render();

    await act(async () => {
      await result.current.handleForceReleaseLock();
    });

    expect(result.current.marketReviewError).not.toBeNull();
    expect(result.current.isUnlockingMarketReview).toBe(false);
  });

  it('clears market review state', async () => {
    const external = vi.fn();
    const { result } = render({ setMarketReviewErrorExternal: external });

    act(() => {
      result.current.clearMarketReviewState();
    });

    expect(result.current.marketReviewNotice).toBeNull();
    expect(result.current.marketReviewReport).toBeNull();
    expect(external).toHaveBeenCalledWith(null);
  });
});
