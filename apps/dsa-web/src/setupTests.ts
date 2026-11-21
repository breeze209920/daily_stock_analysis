import '@testing-library/jest-dom';
import { configure } from '@testing-library/react';

// 本机为 2 vCPU，且常与 warehouse 数据构建（16 workers）并发抢 CPU，DOM 渲染与
// findBy* 轮询会明显变慢；默认 asyncUtilTimeout=1s 会把「慢」误判成「找不到元素」。
// 放宽到 10s，测试语义不变。
configure({ asyncUtilTimeout: 10000 });

class MemoryStorageMock implements Storage {
  private readonly values = new Map<string, string>();

  get length() {
    return this.values.size;
  }

  clear() {
    this.values.clear();
  }

  getItem(key: string) {
    return this.values.get(key) ?? null;
  }

  key(index: number) {
    return Array.from(this.values.keys())[index] ?? null;
  }

  removeItem(key: string) {
    this.values.delete(key);
  }

  setItem(key: string, value: string) {
    this.values.set(key, String(value));
  }
}

/**
 * jsdom 没有布局，真实 IntersectionObserver 永远不会回调。
 * 这里在 observe 时立刻回调「已进入视口」，否则依赖可见性延迟挂载的组件
 * （如盯盘 K 线卡片）在测试里会一直停在占位状态。
 */
class IntersectionObserverMock implements IntersectionObserver {
  readonly root = null;
  readonly rootMargin = '';
  readonly thresholds = [0];
  private readonly callback: IntersectionObserverCallback;
  private readonly targets = new Set<Element>();

  constructor(callback: IntersectionObserverCallback) {
    this.callback = callback;
  }

  disconnect() {
    this.targets.clear();
  }

  observe(target: Element) {
    this.targets.add(target);
    const entry = {
      isIntersecting: true,
      intersectionRatio: 1,
      target,
      boundingClientRect: target.getBoundingClientRect?.() ?? {},
      intersectionRect: target.getBoundingClientRect?.() ?? {},
      rootBounds: null,
      time: Date.now(),
    } as unknown as IntersectionObserverEntry;
    this.callback([entry], this);
  }

  takeRecords(): IntersectionObserverEntry[] {
    return [];
  }

  unobserve(target: Element) {
    this.targets.delete(target);
  }
}

Object.defineProperty(globalThis, 'IntersectionObserver', {
  writable: true,
  value: IntersectionObserverMock,
});

class ResizeObserverMock implements ResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

Object.defineProperty(globalThis, 'ResizeObserver', {
  writable: true,
  value: ResizeObserverMock,
});

/**
 * jsdom 的 requestAnimationFrame 由**一条全局 setInterval** 驱动，并用内部计数判断
 * 「还有没有未触发的回调」。用例里 `vi.useFakeTimers()` 期间只要还有 rAF 挂着，这条
 * 驱动定时器就落到假时钟上；`vi.useRealTimers()` 把假时钟丢掉后定时器没了、计数却不会
 * 归零，于是**本文件后续所有 rAF 回调永远不再触发**——滚动定位 / 动画类断言整片静默
 * 失败，表现成「单独跑能过、整文件跑必挂」的假 flaky。
 *
 * 这里换成 setTimeout 版替身：与假时钟同源（假时钟能推进、切回真实时钟即恢复），不再
 * 跨用例残留；间隔沿用 jsdom 的 60fps（16ms），动画节奏与替换前一致。
 */
const rafTimers = new Map<number, ReturnType<typeof setTimeout>>();
let rafHandle = 0;

Object.defineProperty(globalThis, 'requestAnimationFrame', {
  writable: true,
  configurable: true,
  value: (callback: FrameRequestCallback): number => {
    const handle = (rafHandle += 1);
    const timer = setTimeout(() => {
      rafTimers.delete(handle);
      callback(performance.now());
    }, 1000 / 60);
    rafTimers.set(handle, timer);
    return handle;
  },
});

Object.defineProperty(globalThis, 'cancelAnimationFrame', {
  writable: true,
  configurable: true,
  value: (handle: number): void => {
    const timer = rafTimers.get(handle);
    if (timer !== undefined) {
      clearTimeout(timer);
      rafTimers.delete(handle);
    }
  },
});

const hasLocalStorage = (() => {
  try {
    return typeof globalThis.localStorage?.getItem === 'function'
      && typeof globalThis.localStorage?.setItem === 'function'
      && typeof globalThis.localStorage?.removeItem === 'function'
      && typeof globalThis.localStorage?.clear === 'function';
  } catch {
    return false;
  }
})();

if (!hasLocalStorage) {
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: new MemoryStorageMock(),
  });
}

/**
 * jsdom 环境下 globalThis.WebSocket 会落到 Node 22 自带的 undici 实现：
 * 组件订阅行情（useRealtimeQuote / RobotFloatingWidget → utils/wsClient.ts）时会真的发起
 * 连接；连接建立后 undici 通过 Node 的 EventTarget 派发事件，而 jsdom 的 Event 不是
 * Node 的 Event 实例，于是抛出
 *   TypeError: The "event" argument must be an instance of Event. Received an instance of Event
 * 该异常在测试收尾阶段表现为「unhandled error」（Vitest 报 Unhandled Errors）。
 *
 * 这里替换为静默桩：不建立连接、不派发任何事件，readyState 恒为 CONNECTING。
 * 这与 jsdom 中「连接始终未建立」的真实表现一致，行为确定且无副作用；
 * 需要真实 WebSocket 语义的用例（如 utils/__tests__/wsClient.test.ts）
 * 会自行在 beforeEach 覆盖该全局、afterEach 还原。
 */
class WebSocketMock {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  readonly CONNECTING = 0;
  readonly OPEN = 1;
  readonly CLOSING = 2;
  readonly CLOSED = 3;
  readonly url: string;
  readonly protocol = '';
  readonly extensions = '';
  readonly binaryType = 'blob';
  readonly bufferedAmount = 0;
  readyState: number = WebSocketMock.CONNECTING;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;

  constructor(url: string | URL) {
    this.url = String(url);
  }

  addEventListener() {}

  removeEventListener() {}

  dispatchEvent() {
    return true;
  }

  send() {}

  close() {
    this.readyState = WebSocketMock.CLOSED;
  }
}

Object.defineProperty(globalThis, 'WebSocket', {
  writable: true,
  configurable: true,
  value: WebSocketMock,
});
