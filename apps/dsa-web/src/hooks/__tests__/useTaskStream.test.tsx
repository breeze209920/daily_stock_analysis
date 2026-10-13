import { cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { resetTaskStreamAuth, useTaskStream } from '../useTaskStream';

const { getTaskStreamUrl, fetchEventSourceMock } = vi.hoisted(() => ({
  getTaskStreamUrl: vi.fn(() => 'http://localhost/api/v1/analysis/tasks/stream'),
  fetchEventSourceMock: vi.fn((_url: string, _options: any) => Promise.resolve()),
}));

vi.mock('../../api/analysis', () => ({
  analysisApi: {
    getTaskStreamUrl,
  },
}));

vi.mock('@microsoft/fetch-event-source', () => ({
  fetchEventSource: fetchEventSourceMock,
}));

type MockSSEOptions = {
  onopen?: (response: {
    ok: boolean;
    status: number;
    headers: { get: (name: string) => string | null };
  }) => void | Promise<void>;
  onmessage?: (msg: { event: string; data: string }) => void;
  onclose?: () => void;
  onerror?: (error: unknown) => void;
  signal?: AbortSignal;
};

function getSSEOptions(callIndex = 0): MockSSEOptions {
  const call = fetchEventSourceMock.mock.calls[callIndex];
  if (!call) throw new Error(`fetchEventSource was not called (call ${callIndex})`);
  return (call[1] ?? {}) as MockSSEOptions;
}

function emitMessage(event: string, data: string, callIndex = 0): void {
  const onmessage = getSSEOptions(callIndex).onmessage;
  expect(onmessage).toBeDefined();
  onmessage?.({ event, data });
}


describe('useTaskStream', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    // 复位模块级单例状态（认证拒绝标志/重连次数），避免影响后续用例
    resetTaskStreamAuth();
    fetchEventSourceMock.mockReset();
  });

  it('closes the SSE connection when the hook unmounts', async () => {
    const { unmount } = renderHook(() => useTaskStream({ enabled: true }));

    await waitFor(() => expect(fetchEventSourceMock).toHaveBeenCalledTimes(1));

    unmount();

    expect(getSSEOptions().signal?.aborted).toBe(true);
  });

  it('parses task_progress events and forwards the updated task payload', async () => {
    const onTaskProgress = vi.fn();
    const onTaskFlowEvent = vi.fn();

    renderHook(() => useTaskStream({ enabled: true, onTaskProgress, onTaskFlowEvent }));
    await waitFor(() => expect(fetchEventSourceMock).toHaveBeenCalledTimes(1));

    emitMessage(
      'task_progress',
      JSON.stringify({
        task_id: 'task-1',
        trace_id: 'trace-task-1',
        stock_code: '600519',
        stock_name: '贵州茅台',
        status: 'processing',
        progress: 72,
        message: 'LLM 正在生成分析结果',
        report_type: 'detailed',
        analysis_phase: 'intraday',
        created_at: '2026-03-29T08:00:00Z',
        skills: ['growth_quality'],
        flow_event: {
          id: 'flow-1',
          timestamp: '2026-03-29T08:00:01Z',
          severity: 'success',
          type: 'provider_run',
          node_id: 'provider_daily_1',
          title: '日线K线成功',
          metadata: {
            node: {
              id: 'provider_daily_1',
              lane: 'data_source',
              kind: 'data_source',
              label: '日线K线',
              status: 'success',
            },
          },
        },
      }),
    );

    expect(onTaskProgress).toHaveBeenCalledWith({
      taskId: 'task-1',
      traceId: 'trace-task-1',
      stockCode: '600519',
      stockName: '贵州茅台',
      status: 'processing',
      progress: 72,
      message: 'LLM 正在生成分析结果',
      reportType: 'detailed',
      createdAt: '2026-03-29T08:00:00Z',
      startedAt: undefined,
      completedAt: undefined,
      error: undefined,
      originalQuery: undefined,
      selectionSource: undefined,
      analysisPhase: 'intraday',
      skills: ['growth_quality'],
    });
    expect(onTaskFlowEvent).toHaveBeenCalledWith(
      expect.objectContaining({ taskId: 'task-1' }),
      expect.objectContaining({
        id: 'flow-1',
        nodeId: 'provider_daily_1',
        metadata: expect.objectContaining({
          node: expect.objectContaining({ lane: 'data_source' }),
        }),
      }),
    );
  });

  it('shares one SSE connection across multiple hook instances', async () => {
    const firstConnected = vi.fn();
    const secondConnected = vi.fn();
    const firstProgress = vi.fn();
    const secondProgress = vi.fn();

    const first = renderHook(() => useTaskStream({
      enabled: true,
      onConnected: firstConnected,
      onTaskProgress: firstProgress,
    }));
    const second = renderHook(() => useTaskStream({
      enabled: true,
      onConnected: secondConnected,
      onTaskProgress: secondProgress,
    }));

    await waitFor(() => expect(fetchEventSourceMock).toHaveBeenCalledTimes(1));
    expect(getTaskStreamUrl).toHaveBeenCalledTimes(1);

    emitMessage('connected', '');

    await waitFor(() => expect(first.result.current.isConnected).toBe(true));
    expect(second.result.current.isConnected).toBe(true);
    expect(firstConnected).toHaveBeenCalledTimes(1);
    expect(secondConnected).toHaveBeenCalledTimes(1);

    emitMessage(
      'task_progress',
      JSON.stringify({
        task_id: 'task-1',
        stock_code: '600519',
        status: 'processing',
        progress: 50,
        report_type: 'detailed',
        created_at: '2026-03-29T08:00:00Z',
      }),
    );

    expect(firstProgress).toHaveBeenCalledTimes(1);
    expect(secondProgress).toHaveBeenCalledTimes(1);

    first.unmount();
    expect(getSSEOptions().signal?.aborted).toBe(false);

    second.unmount();
    expect(getSSEOptions().signal?.aborted).toBe(true);
  });

  it('reconnects the shared stream once after errors', async () => {
    vi.useFakeTimers();
    const firstError = vi.fn();
    const secondError = vi.fn();

    renderHook(() => useTaskStream({ enabled: true, onError: firstError }));
    renderHook(() => useTaskStream({ enabled: true, onError: secondError }));

    await vi.runOnlyPendingTimersAsync();
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(1);

    // 实现内 onerror 末尾会 throw 以中止流（真实库将其并入返回的 Promise，由调用方 catch），
    // 测试中手动触发需捕获该异常。
    try {
      getSSEOptions().onerror?.(new Event('error'));
    } catch {
      // 预期：异常仅用于中止流，不影响断言
    }

    expect(firstError).toHaveBeenCalledTimes(1);
    expect(secondError).toHaveBeenCalledTimes(1);
    expect(getSSEOptions().signal?.aborted).toBe(true);

    await vi.advanceTimersByTimeAsync(3000);

    expect(fetchEventSourceMock).toHaveBeenCalledTimes(2);
    expect(getTaskStreamUrl).toHaveBeenCalledTimes(2);
  });

  it('applies exponential backoff when the server drops the stream right after connected', async () => {
    vi.useFakeTimers();

    renderHook(() => useTaskStream({ enabled: true }));

    await vi.runOnlyPendingTimersAsync();
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(1);

    // 服务端发完 connected 立即断开：connected 不应再清零退避计数。
    emitMessage('connected', '');
    getSSEOptions(0).onclose?.();

    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(2);

    // 第二次仍然「连上即断」：退避应累加到 6s，而不是固定 3s。
    emitMessage('connected', '', 1);
    getSSEOptions(1).onclose?.();

    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(2);

    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(3);
  });

  it('resets backoff after a healthy connection (business event received) drops', async () => {
    vi.useFakeTimers();

    renderHook(() => useTaskStream({ enabled: true }));

    await vi.runOnlyPendingTimersAsync();
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(1);

    // 先制造一次异常断开，让退避累加到 1。
    emitMessage('connected', '');
    getSSEOptions(0).onclose?.();
    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(2);

    // 第二次连接收到业务帧后再断开 → 视为健康连接，退避清零，仍按 3s 快速重连。
    emitMessage(
      'task_progress',
      JSON.stringify({
        task_id: 'task-1',
        stock_code: '600519',
        status: 'processing',
        progress: 30,
        report_type: 'detailed',
        created_at: '2026-03-29T08:00:00Z',
      }),
      1,
    );
    getSSEOptions(1).onclose?.();

    await vi.advanceTimersByTimeAsync(3000);
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(3);
  });

  it('stops reconnecting and notifies onAuthRequired when the server emits auth_required', async () => {
    const onAuthRequired = vi.fn();
    const onError = vi.fn();

    renderHook(() => useTaskStream({ enabled: true, onAuthRequired, onError }));
    await waitFor(() => expect(fetchEventSourceMock).toHaveBeenCalledTimes(1));

    emitMessage('auth_required', '{}');

    expect(onAuthRequired).toHaveBeenCalledTimes(1);
    expect(onError).not.toHaveBeenCalled();
    expect(getSSEOptions().signal?.aborted).toBe(true);
  });

  it('treats a 401 probe as auth rejection and does not reconnect', async () => {
    vi.useFakeTimers();
    const onAuthRequired = vi.fn();

    renderHook(() => useTaskStream({ enabled: true, onAuthRequired }));

    await vi.runOnlyPendingTimersAsync();
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(1);

    const onopen = getSSEOptions().onopen;
    expect(onopen).toBeDefined();
    await expect(
      onopen?.({ ok: false, status: 401, headers: { get: () => 'text/event-stream' } }),
    ).rejects.toThrow('Auth required');

    expect(onAuthRequired).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(10_000);

    // 认证被拒后不再发起新的连接
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(1);
    expect(getTaskStreamUrl).toHaveBeenCalledTimes(1);
  });

  it('resetTaskStreamAuth resumes the stream after an auth rejection', async () => {
    vi.useFakeTimers();
    const onAuthRequired = vi.fn();

    renderHook(() => useTaskStream({ enabled: true, onAuthRequired }));
    await vi.runOnlyPendingTimersAsync();
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(1);

    // 服务端流式返回 auth_required → 停止重连
    emitMessage('auth_required', '{}');
    expect(onAuthRequired).toHaveBeenCalledTimes(1);

    // 登录成功后解除拒绝状态并恢复连接
    resetTaskStreamAuth();

    await vi.runOnlyPendingTimersAsync();
    expect(fetchEventSourceMock).toHaveBeenCalledTimes(2);
    expect(getTaskStreamUrl).toHaveBeenCalledTimes(2);
  });
});
