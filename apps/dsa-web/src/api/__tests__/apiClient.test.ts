import { beforeEach, describe, expect, it, vi } from 'vitest';

const {
  showAlertMock,
  hideAlertMock,
  mockGetAlertType,
  interceptorUseMock,
  requestInterceptorUseMock,
  requestMock,
  setAlertType,
} = vi.hoisted(() => {
  let currentAlertType: string | null = null;
  return {
    showAlertMock: vi.fn(),
    hideAlertMock: vi.fn(),
    interceptorUseMock: vi.fn(),
    requestInterceptorUseMock: vi.fn(),
    requestMock: vi.fn(),
    mockGetAlertType: () => currentAlertType,
    setAlertType: (type: string | null) => {
      currentAlertType = type;
    },
  };
});

vi.mock('axios', () => ({
  default: {
    create: vi.fn(() => ({
      interceptors: {
        request: { use: requestInterceptorUseMock },
        response: { use: interceptorUseMock },
      },
      get: vi.fn(),
      post: vi.fn(),
      put: vi.fn(),
      delete: vi.fn(),
      request: requestMock,
    })),
    isAxiosError: vi.fn(() => false),
  },
}));

vi.mock('../../stores/globalAlertStore', () => ({
  useGlobalAlertStore: {
    getState: () => ({ showAlert: showAlertMock, hideAlert: hideAlertMock, alertType: mockGetAlertType() }),
  },
}));

import apiClient from '../index';
import {
  resetNetworkAlertStateForTests,
  setPlatformSessionRefreshHandler,
} from '../index';

// 模块加载时拦截器已注册，立即捕获回调（beforeEach 的 clearAllMocks 会清空调用记录）
const [onFulfilled, onRejected] = interceptorUseMock.mock.calls[0] as [
  (r: unknown) => unknown,
  (e: unknown) => Promise<never>,
];
const [onRequest] = requestInterceptorUseMock.mock.calls[0] as [
  (config: { headers: { set: (name: string, value: string) => void } }) => unknown,
];

const makeError = (partial: Record<string, unknown>) => {
  const err = new Error(partial.message as string) as Error & Record<string, unknown>;
  Object.assign(err, partial);
  return err;
};

/** 模拟 axios 内部行为：重试请求也会重新进入响应拦截器（与真实运行时一致） */
const setupRetryLoop = (code = 'ERR_NETWORK', message = 'network error') => {
  requestMock.mockImplementation((cfg: Record<string, unknown>) => {
    const err = makeError({ message, code, config: cfg });
    return onRejected(err);
  });
};

/** 网关类错误的重试链：每次重试都再拿到同样的 5xx */
const setupGatewayRetryLoop = (status: number) => {
  requestMock.mockImplementation((cfg: Record<string, unknown>) => {
    const err = makeError({ message: String(status), response: { status, data: {} }, config: cfg });
    return onRejected(err);
  });
};

describe('apiClient interceptors', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    showAlertMock.mockReset();
    hideAlertMock.mockReset();
    requestMock.mockReset();
    setPlatformSessionRefreshHandler(null);
    setAlertType(null);
    resetNetworkAlertStateForTests();
  });

  it('registers interceptors and passes through successful responses', () => {
    expect(onFulfilled).toBeTypeOf('function');
    expect(onFulfilled({ data: { ok: 1 } })).toEqual({ data: { ok: 1 } });
    expect(apiClient).toBeDefined();
  });

  it('adds the persistent device machine code to every request', () => {
    const setHeader = vi.fn();
    onRequest({ headers: { set: setHeader } });

    expect(setHeader).toHaveBeenCalledWith(
      'X-Device-Machine-Code',
      expect.stringMatching(/^STOCK(?:-[A-F0-9]{6})+$/),
    );
  });

  it('auto-hides the network error modal once any request succeeds', () => {
    setAlertType('network_error');
    onFulfilled({ data: { ok: 1 } });
    expect(hideAlertMock).toHaveBeenCalledTimes(1);
  });

  it('does not hide other alert types on success', () => {
    setAlertType('token_expired');
    onFulfilled({ data: { ok: 1 } });
    expect(hideAlertMock).not.toHaveBeenCalled();
  });

  it('auto-retries transient network errors, then alerts after retries are exhausted', async () => {
    vi.useFakeTimers();
    try {
      setupRetryLoop();
      const err = makeError({ message: 'timeout', code: 'ECONNABORTED', config: { url: '/x', method: 'get' } });
      // 立即挂接处理器，避免重试链上的 rejection 在计时器推进期间成为未处理拒绝
      const rejection = onRejected(err).then(
        () => undefined,
        (e: unknown) => e,
      );
      // 三次自动重试的间隔：800ms + 2500ms + 6000ms
      await vi.advanceTimersByTimeAsync(800 + 2500 + 6000);
      const finalError = await rejection;
      expect(finalError).toBeDefined();
      expect(requestMock).toHaveBeenCalledTimes(3);
      expect(showAlertMock).toHaveBeenCalledWith('network_error', expect.any(Function), expect.any(String));
    } finally {
      vi.useRealTimers();
    }
  });

  it('uses longer retry delays for ERR_NETWORK_CHANGED (network switch)', async () => {
    vi.useFakeTimers();
    try {
      setupRetryLoop('ERR_NETWORK_CHANGED', 'network changed');
      const err = makeError({
        message: 'network changed',
        code: 'ERR_NETWORK_CHANGED',
        config: { url: '/poll', method: 'get', silent: true },
      });
      const rejection = onRejected(err).then(
        () => undefined,
        (e: unknown) => e,
      );
      // 网络切换使用更长的重试间隔：1500ms + 3500ms + 7000ms
      await vi.advanceTimersByTimeAsync(1500 + 3500 + 7000);
      const finalError = await rejection;
      expect(finalError).toBeDefined();
      expect(requestMock).toHaveBeenCalledTimes(3);
      // silent 轮询重试耗尽后不弹全局提示
      expect(showAlertMock).not.toHaveBeenCalledWith('network_error', expect.any(Function), expect.any(String));
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not auto-retry non-idempotent methods (POST)', async () => {
    setupRetryLoop();
    const err = makeError({ message: 'offline', code: 'ERR_NETWORK', config: { url: '/x', method: 'post' } });
    await expect(onRejected(err)).rejects.toBe(err);
    expect(requestMock).not.toHaveBeenCalled();
    expect(showAlertMock).toHaveBeenCalledWith('network_error', expect.any(Function), expect.any(String));
  });

  it('auto-retries read-only POST when retryOnNetworkError is set', async () => {
    vi.useFakeTimers();
    try {
      setupRetryLoop('ERR_NETWORK', 'offline');
      const err = makeError({
        message: 'offline',
        code: 'ERR_NETWORK',
        config: { url: '/api/v1/analysis/forecast', method: 'post', retryOnNetworkError: true, silent: true },
      });
      const rejection = onRejected(err).then(
        () => undefined,
        (e: unknown) => e,
      );
      await vi.advanceTimersByTimeAsync(800 + 2500 + 6000);
      await expect(rejection).resolves.toBeDefined();
      expect(requestMock).toHaveBeenCalledTimes(3);
      expect(showAlertMock).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not re-run a read-only POST that already timed out', async () => {
    setupRetryLoop('ECONNABORTED', 'timeout');
    const err = makeError({
      message: 'timeout',
      code: 'ECONNABORTED',
      config: { url: '/api/v1/analysis/forecast', method: 'post', retryOnNetworkError: true },
    });
    await expect(onRejected(err)).rejects.toBe(err);
    // 超时说明请求可能已在服务端执行，重试会放大重推理，故不自动重跑
    expect(requestMock).not.toHaveBeenCalled();
  });

  it('shows a timeout-specific hint for aborted slow requests', async () => {
    setupRetryLoop('ECONNABORTED', 'timeout');
    const err = makeError({ message: 'timeout', code: 'ECONNABORTED', config: { url: '/slow', method: 'post' } });
    await expect(onRejected(err)).rejects.toBe(err);
    expect(showAlertMock).toHaveBeenCalledWith(
      'network_error',
      expect.any(Function),
      expect.stringContaining('请求超时'),
    );
  });

  it('does not alert when silent flag is set (background polls)', async () => {
    vi.useFakeTimers();
    try {
      setupRetryLoop();
      const err = makeError({ message: 'offline', code: 'ERR_NETWORK', config: { silent: true, url: '/poll' } });
      const rejection = onRejected(err).then(
        () => undefined,
        (e: unknown) => e,
      );
      await vi.advanceTimersByTimeAsync(800 + 2500 + 6000);
      await expect(rejection).resolves.toBeDefined();
      expect(requestMock).toHaveBeenCalledTimes(3);
      expect(showAlertMock).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('debounces repeated network alerts within the cooldown window', async () => {
    vi.useFakeTimers();
    try {
      // 起始时间需越过冷却窗口（10s），否则第一次展示会被冷却逻辑拦截
      vi.setSystemTime(100_000);
      const first = makeError({ message: 'offline', code: 'ERR_NETWORK', config: { method: 'post', url: '/a' } });
      await expect(onRejected(first)).rejects.toBe(first);
      expect(showAlertMock).toHaveBeenCalledTimes(1);

      // 冷却期（10s）内再次失败：不再重复弹窗
      const second = makeError({ message: 'offline', code: 'ERR_NETWORK', config: { method: 'post', url: '/b' } });
      await expect(onRejected(second)).rejects.toBe(second);
      expect(showAlertMock).toHaveBeenCalledTimes(1);

      // 越过冷却期后恢复弹窗
      vi.advanceTimersByTime(10_001);
      const third = makeError({ message: 'offline', code: 'ERR_NETWORK', config: { method: 'post', url: '/c' } });
      await expect(onRejected(third)).rejects.toBe(third);
      expect(showAlertMock).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('shows token_expired alert on 401 with error payload', async () => {
    const err = makeError({ message: 'unauthorized', response: { status: 401, data: { error: 'token_expired' } }, config: {} });
    await expect(onRejected(err)).rejects.toBe(err);
    expect(showAlertMock).toHaveBeenCalledWith('token_expired');
  });

  it('refreshes and retries platform 401s without showing the generic login modal', async () => {
    const refresh = vi.fn(async () => true);
    setPlatformSessionRefreshHandler(refresh);
    requestMock.mockResolvedValue({ data: { ok: 1 } });
    const config = { url: '/module', method: 'get' };
    const err = makeError({
      message: 'expired',
      response: { status: 401, data: { error: 'platform_session_invalid' } },
      config,
    });

    await expect(onRejected(err)).resolves.toEqual({ data: { ok: 1 } });
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(requestMock).toHaveBeenCalledWith(config);
    expect(showAlertMock).not.toHaveBeenCalled();
  });

  it('keeps platform auth routing in AuthProvider when session recovery fails', async () => {
    const refresh = vi.fn(async () => false);
    setPlatformSessionRefreshHandler(refresh);
    const err = makeError({
      message: 'expired',
      response: { status: 401, data: { error: 'platform_session_invalid' } },
      config: { url: '/module', method: 'get' },
    });

    await expect(onRejected(err)).rejects.toBe(err);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(showAlertMock).not.toHaveBeenCalled();
  });

  it('suppresses no_token alerts and skips token_expired alerts for silent 401s', async () => {
    const noToken = makeError({ message: 'no token', response: { status: 401, data: { error: 'no_token' } }, config: {} });
    await expect(onRejected(noToken)).rejects.toBe(noToken);
    expect(showAlertMock).not.toHaveBeenCalled();

    const silent401 = makeError({ message: 'silent 401', response: { status: 401, data: { error: 'token_expired' } }, config: { silent: true } });
    await expect(onRejected(silent401)).rejects.toBe(silent401);
    expect(showAlertMock).not.toHaveBeenCalled();
  });

  it('alerts after consecutive silent 401s (session expired) and resets on success', async () => {
    const mk = (i: number) =>
      makeError({ message: `silent 401 #${i}`, response: { status: 401, data: { error: 'token_expired' } }, config: { silent: true } });

    // 前 2 次静默 401 不弹窗（竞态容忍）
    await expect(onRejected(mk(1))).rejects.toBeDefined();
    await expect(onRejected(mk(2))).rejects.toBeDefined();
    expect(showAlertMock).not.toHaveBeenCalled();

    // 第 3 次连续 401 弹登录提示
    await expect(onRejected(mk(3))).rejects.toBeDefined();
    expect(showAlertMock).toHaveBeenCalledWith('token_expired');

    // 任意成功响应清零计数：随后 2 次 401 不再弹窗
    showAlertMock.mockReset();
    onFulfilled({});
    await expect(onRejected(mk(4))).rejects.toBeDefined();
    await expect(onRejected(mk(5))).rejects.toBeDefined();
    expect(showAlertMock).not.toHaveBeenCalled();
  });

  it('shows payment_required on 402', async () => {
    const err = makeError({ message: '402', response: { status: 402, data: {} }, config: {} });
    await expect(onRejected(err)).rejects.toBe(err);
    expect(showAlertMock).toHaveBeenCalledWith('payment_required');
  });

  it('auto-retries gateway 502/503/504, then alerts once', async () => {
    vi.useFakeTimers();
    try {
      setupGatewayRetryLoop(503);
      const err = makeError({ message: '503', response: { status: 503, data: {} }, config: { url: '/g', method: 'get' } });
      // 立即挂接处理器，避免重试链上的 rejection 在计时器推进期间成为未处理拒绝
      const rejection = onRejected(err).then(
        () => undefined,
        (e: unknown) => e,
      );
      // 网关重试间隔：1s + 3s
      await vi.advanceTimersByTimeAsync(1000 + 3000);
      const finalError = await rejection;
      expect(finalError).toBeDefined();
      expect(requestMock).toHaveBeenCalledTimes(2);
      expect(showAlertMock).toHaveBeenCalledWith('gateway_error', expect.any(Function));
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not retry non-idempotent requests on gateway errors', async () => {
    const err = makeError({ message: '502', response: { status: 502, data: {} }, config: { url: '/g', method: 'post' } });
    await expect(onRejected(err)).rejects.toBe(err);
    expect(requestMock).not.toHaveBeenCalled();
    expect(showAlertMock).toHaveBeenCalledWith('gateway_error', expect.any(Function));
  });

  it('does not repeat the gateway alert when one is already on screen', async () => {
    setAlertType('gateway_error');
    const err = makeError({ message: '504', response: { status: 504, data: {} }, config: { url: '/g', method: 'get', __retryCount: 2 } });
    await expect(onRejected(err)).rejects.toBe(err);
    expect(showAlertMock).not.toHaveBeenCalled();
  });

  it('rejects 500 errors without alert but attaches parsed error', async () => {
    const err = makeError({ message: '500', response: { status: 500, data: { detail: 'boom' } }, config: {} });
    await expect(onRejected(err)).rejects.toBe(err);
    expect(showAlertMock).not.toHaveBeenCalled();
    expect((err as any).parsedError.status).toBe(500);
  });
});
