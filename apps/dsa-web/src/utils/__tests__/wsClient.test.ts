import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { wsClient } from '../wsClient';

class FakeWebSocket {
  static OPEN = 1;
  static CLOSED = 3;
  static instances: FakeWebSocket[] = [];
  readyState = FakeWebSocket.OPEN;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;

  url: string;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(data: string) {
    this.sent.push(data);
  }

  close() {}

  // test helpers
  emitMessage(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }

  open() {
    this.onopen?.();
  }

  closeConnection() {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.();
  }
}

describe('wsClient', () => {
  let originalWebSocket: typeof WebSocket;

  beforeEach(() => {
    originalWebSocket = globalThis.WebSocket;
    (globalThis as any).WebSocket = FakeWebSocket;
    FakeWebSocket.instances = [];
    vi.useFakeTimers();
  });

  afterEach(() => {
    // 先触发 onclose（可能排程重连计时器），再重置单例状态并清空计时器，
    // 避免残留的 reconnectTimer id 导致后续用例不再排程
    FakeWebSocket.instances.forEach((ws) => {
      ws.readyState = FakeWebSocket.CLOSED;
      ws.onclose?.();
    });
    const client = wsClient as unknown as {
      ws: FakeWebSocket | null;
      isConnecting: boolean;
      reconnectTimer: number | null;
      connectTimeout: number | null;
      reconnectAttempts: number;
      authRejected: boolean;
      subscribedCodes: Set<string>;
      crawlerCodes: Set<string>;
      crawlerEnabled: boolean | null;
      outbox: string[];
    };
    client.ws = null;
    client.isConnecting = false;
    client.reconnectTimer = null;
    client.connectTimeout = null;
    client.reconnectAttempts = 0;
    client.authRejected = false;
    client.subscribedCodes = new Set();
    client.crawlerCodes = new Set();
    client.crawlerEnabled = null;
    client.outbox = [];
    vi.clearAllTimers();
    vi.useRealTimers();
    (globalThis as any).WebSocket = originalWebSocket;
    vi.restoreAllMocks();
  });

  it('subscribes, connects and dispatches parsed messages', () => {
    const handler = vi.fn();
    const unsubscribe = wsClient.subscribe(handler);

    expect(FakeWebSocket.instances).toHaveLength(1);
    const ws = FakeWebSocket.instances[0];
    ws.open();

    ws.emitMessage({ type: 'quote', price: 10 });
    expect(handler).toHaveBeenCalledWith({ type: 'quote', price: 10 });
    unsubscribe();
  });

  it('logs and swallows malformed messages', () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const handler = vi.fn();
    wsClient.subscribe(handler);

    const ws = FakeWebSocket.instances[0];
    ws.onmessage?.({ data: '{bad json' });

    expect(consoleSpy).toHaveBeenCalled();
    expect(handler).not.toHaveBeenCalled();
    consoleSpy.mockRestore();
  });

  it('does not double-connect when already connecting or open', () => {
    wsClient.subscribe(() => {});
    wsClient.subscribe(() => {});
    // 第二次 subscribe 时第一个连接已 open
    FakeWebSocket.instances[0].open();
    wsClient.subscribe(() => {});
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it('sends immediately when open and retries after 1s otherwise', () => {
    wsClient.subscribe(() => {});
    const ws = FakeWebSocket.instances[0];
    ws.open();

    wsClient.send({ a: 1 });
    expect(ws.sent).toEqual([JSON.stringify({ a: 1 })]);

    // 关闭后 send 会触发重连重试
    ws.closeConnection();
    wsClient.send({ b: 2 });
    expect(ws.sent).toHaveLength(1);

    vi.advanceTimersByTime(1000);
    const ws2 = FakeWebSocket.instances[1];
    ws2.open();
    expect(ws2.sent).toEqual([JSON.stringify({ b: 2 })]);
  });

  it('未连上时发出的订阅不会丢：连上后按序补发', () => {
    // 首次 connect 尚未 open 就 send（弱网/握手慢的常见时序）
    wsClient.send({ type: 'subscribe_stock', codes: ['600519', '000001'] });
    const ws = FakeWebSocket.instances[0];
    expect(ws.sent).toHaveLength(0);

    ws.open();

    // 一条是暂存补发，一条是 onopen 的订阅意图恢复：内容等价即可
    expect(ws.sent.length).toBeGreaterThanOrEqual(1);
    ws.sent.forEach((payload) => {
      expect(JSON.parse(payload)).toEqual({ type: 'subscribe_stock', codes: ['600519', '000001'] });
    });
  });

  it('重连后自动补订阅：服务端订阅表随旧连接消失，不补就等于永久失去推送', () => {
    wsClient.subscribe(() => {});
    const ws = FakeWebSocket.instances[0];
    ws.open();
    wsClient.send({ type: 'subscribe_stock', codes: ['600519'] });
    expect(ws.sent).toEqual([JSON.stringify({ type: 'subscribe_stock', codes: ['600519'] })]);

    ws.closeConnection();
    vi.advanceTimersByTime(5000);
    const ws2 = FakeWebSocket.instances[1];
    ws2.open();

    expect(ws2.sent).toContain(JSON.stringify({ type: 'subscribe_stock', codes: ['600519'] }));
  });

  it('退订后重连不再补订阅（尊重用户的收起/移除意图）', () => {
    wsClient.subscribe(() => {});
    const ws = FakeWebSocket.instances[0];
    ws.open();
    wsClient.send({ type: 'subscribe_stock', codes: ['600519', '000001'] });
    wsClient.send({ type: 'unsubscribe_stock', codes: ['000001'] });

    ws.closeConnection();
    vi.advanceTimersByTime(5000);
    const ws2 = FakeWebSocket.instances[1];
    ws2.open();

    expect(ws2.sent).toContain(JSON.stringify({ type: 'subscribe_stock', codes: ['600519'] }));
    expect(ws2.sent.join('|')).not.toContain('000001');
  });

  it('重连后恢复 Crawl4AI 开关与当前个股蜘蛛订阅', () => {
    wsClient.subscribe(() => {});
    const ws = FakeWebSocket.instances[0];
    ws.open();
    wsClient.send({ type: 'crawler_control', enabled: true });
    wsClient.send({ type: 'subscribe_crawler', code: '600519' });

    ws.closeConnection();
    vi.advanceTimersByTime(5000);
    const ws2 = FakeWebSocket.instances[1];
    ws2.open();

    expect(ws2.sent).toContain(JSON.stringify({ type: 'crawler_control', enabled: true }));
    expect(ws2.sent).toContain(JSON.stringify({ type: 'subscribe_crawler', code: '600519' }));
  });

  it('schedules reconnect on close and cancels pending reconnect on open', () => {
    const handler = vi.fn();
    wsClient.subscribe(handler);
    const ws = FakeWebSocket.instances[0];
    ws.open();
    ws.closeConnection();

    vi.advanceTimersByTime(5000);
    expect(FakeWebSocket.instances).toHaveLength(2);
    FakeWebSocket.instances[1].open();

    // 再次关闭后，reconnectTimer 已被清理，可再排程
    FakeWebSocket.instances[1].closeConnection();
    vi.advanceTimersByTime(5000);
    expect(FakeWebSocket.instances).toHaveLength(3);
  });

  it('stops reconnecting when the server rejects auth and resumes after login', () => {
    const handler = vi.fn();
    wsClient.subscribe(handler);
    const ws = FakeWebSocket.instances[0];
    ws.open();
    ws.readyState = FakeWebSocket.CLOSED;
    (ws.onclose as any)?.({ code: 4401 });

    // 认证拒绝后不再重连
    vi.advanceTimersByTime(120000);
    expect(FakeWebSocket.instances).toHaveLength(1);

    // 登录成功后 resetAuthRejected 恢复连接
    (wsClient as any).resetAuthRejected();
    expect(FakeWebSocket.instances).toHaveLength(2);
    expect(handler).toHaveBeenCalledTimes(0);
  });

  it('forces a reconnect when connection stays stuck in CONNECTING (weak network)', () => {
    wsClient.subscribe(() => {});
    // 不触发 open/close/error，模拟弱网下长时间卡在 CONNECTING
    vi.advanceTimersByTime(15000);
    // 连接超时强制关闭并排程重连（超时 15s + 首轮重试 5s）
    vi.advanceTimersByTime(5000);
    expect(FakeWebSocket.instances).toHaveLength(2);
    const ws2 = FakeWebSocket.instances[1];
    ws2.open();
    expect(ws2.readyState).toBe(FakeWebSocket.OPEN);
  });

  it('reconnects immediately when the browser fires an online event', () => {
    wsClient.subscribe(() => {});
    const ws = FakeWebSocket.instances[0];
    ws.open();
    ws.closeConnection();
    // 5 次快速重连全部失败后进入低频探测
    for (let i = 0; i < 5; i++) {
      vi.advanceTimersByTime(60000);
    }
    const before = FakeWebSocket.instances.length;
    expect(before).toBeGreaterThanOrEqual(6);

    // 断网恢复：online 事件应立即重置并重连（不等 60s 探测周期）
    window.dispatchEvent(new Event('online'));
    expect(FakeWebSocket.instances.length).toBeGreaterThan(before);
  });

  it('recovers after a WebSocket constructor failure', () => {
    (globalThis as any).WebSocket = class {
      static OPEN = 1;
      static CLOSED = 3;
      constructor() {
        throw new Error('constructor failed');
      }
    };
    wsClient.subscribe(() => {});
    // 恢复可用的 WebSocket 后，下一个 5s 重试应成功连接（失败不阻塞后续重连）
    (globalThis as any).WebSocket = FakeWebSocket;
    vi.advanceTimersByTime(5000);
    expect(FakeWebSocket.instances).toHaveLength(1);
  });
});
