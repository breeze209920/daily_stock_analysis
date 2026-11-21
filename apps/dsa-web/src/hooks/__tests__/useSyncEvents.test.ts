import { renderHook, act } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi, afterEach } from 'vitest';
import { useSyncEvents } from '../useSyncEvents';

// Mock AuthContext
const mockPlatformUser = { id: 1, username: 'test' };
vi.mock('../../contexts/AuthContext', () => ({
  useOptionalAuth: () => ({ platformUser: mockPlatformUser }),
}));

// 模拟 EventSource
class MockEventSource {
  static instances: MockEventSource[] = [];
  url: string;
  withCredentials: boolean;
  listeners: Record<string, ((e: MessageEvent) => void)[]> = {};
  onerror: ((e: Event) => void) | null = null;
  closed = false;

  constructor(url: string, opts?: EventSourceInit) {
    this.url = url;
    this.withCredentials = opts?.withCredentials ?? false;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: (e: MessageEvent) => void) {
    (this.listeners[type] ||= []).push(listener);
  }

  removeEventListener(type: string, listener: (e: MessageEvent) => void) {
    this.listeners[type] = (this.listeners[type] || []).filter((l) => l !== listener);
  }

  emit(type: string, data: unknown) {
    const ev = new MessageEvent(type, { data: typeof data === 'string' ? data : JSON.stringify(data) });
    (this.listeners[type] || []).forEach((l) => l(ev));
  }

  emitError() {
    this.onerror?.(new Event('error'));
  }

  close() {
    this.closed = true;
  }
}

describe('useSyncEvents', () => {
  beforeEach(() => {
    MockEventSource.instances = [];
    vi.stubGlobal('EventSource', MockEventSource);
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('登录后建立 EventSource 连接到 /api/v1/platform/events', () => {
    const onChange = vi.fn();
    renderHook(() => useSyncEvents(onChange));

    expect(MockEventSource.instances).toHaveLength(1);
    const es = MockEventSource.instances[0];
    expect(es.url).toBe('/api/v1/platform/events');
    expect(es.withCredentials).toBe(true);
  });

  it('收到 sync 事件时调用 onChange 回调并传递 domain', () => {
    const onChange = vi.fn();
    renderHook(() => useSyncEvents(onChange));

    const es = MockEventSource.instances[0];
    act(() => {
      es.emit('sync', { domain: 'watchlist', version: 'v1', source: '', ts: 123 });
    });

    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenCalledWith('watchlist');
  });

  it('收到 favorites 域事件时传递 favorites', () => {
    const onChange = vi.fn();
    renderHook(() => useSyncEvents(onChange));

    const es = MockEventSource.instances[0];
    act(() => {
      es.emit('sync', { domain: 'favorites', version: 'v2', source: 'dev-a', ts: 456 });
    });

    expect(onChange).toHaveBeenCalledWith('favorites');
  });

  it('格式错误的事件数据不触发回调', () => {
    const onChange = vi.fn();
    renderHook(() => useSyncEvents(onChange));

    const es = MockEventSource.instances[0];
    act(() => {
      es.emit('sync', 'not-json');
    });

    expect(onChange).not.toHaveBeenCalled();
  });

  it('组件卸载时关闭 EventSource 连接', () => {
    const onChange = vi.fn();
    const { unmount } = renderHook(() => useSyncEvents(onChange));

    const es = MockEventSource.instances[0];
    expect(es.closed).toBe(false);

    unmount();
    expect(es.closed).toBe(true);
  });

  it('连接出错后按指数退避重连', () => {
    const onChange = vi.fn();
    renderHook(() => useSyncEvents(onChange));

    const es = MockEventSource.instances[0];
    act(() => {
      es.emitError();
    });

    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(MockEventSource.instances).toHaveLength(2);

    act(() => {
      MockEventSource.instances[1].emitError();
    });
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(MockEventSource.instances).toHaveLength(2);
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(MockEventSource.instances).toHaveLength(3);
  });
});
