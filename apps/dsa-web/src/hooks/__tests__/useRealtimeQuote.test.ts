import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useRealtimeQuote } from '../useRealtimeQuote';

const { mockGetRealtimeQuote, mockWsSend, mockWsSubscribe } = vi.hoisted(() => ({
  mockGetRealtimeQuote: vi.fn(),
  mockWsSend: vi.fn(),
  mockWsSubscribe: vi.fn(),
}));

vi.mock('../../api/kline', () => ({
  klineApi: {
    getRealtimeQuote: mockGetRealtimeQuote,
  },
}));

vi.mock('../../utils/wsClient', () => ({
  wsClient: {
    send: mockWsSend,
    subscribe: mockWsSubscribe,
  },
}));

const makeQuote = (overrides: Record<string, unknown> = {}) => ({
  stockCode: '600519',
  stockName: '贵州茅台',
  price: 1700.0,
  changePct: 1.2,
  isTrading: false,
  updatedAt: '2026-08-04T10:00:00+08:00',
  dataSource: 'em',
  ...overrides,
});

describe('useRealtimeQuote（单只行情自适应轮询）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    mockWsSubscribe.mockReturnValue(() => {});
    mockGetRealtimeQuote.mockResolvedValue(makeQuote());
  });

  afterEach(() => {
    vi.useRealTimers();
    // @ts-expect-error 恢复 jsdom 默认可见状态（删除实例属性以还原原型 getter）
    delete document.hidden;
  });

  it('盘中（isTrading=true）按 3s 节奏轮询', async () => {
    mockGetRealtimeQuote.mockResolvedValue(makeQuote({ isTrading: true }));
    renderHook(() => useRealtimeQuote('600519'));

    // 首拉快照完成后才开始轮询节奏
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(1);

    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(2);

    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(3);
  });

  it('非盘中（isTrading=false）按 15s 节奏轮询，3s 时不触发', async () => {
    renderHook(() => useRealtimeQuote('600519'));

    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(1);

    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(1); // 3s 未到轮询点

    await act(async () => { await vi.advanceTimersByTimeAsync(12000); });
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(2); // 15s 到点
  });

  it('页面隐藏时暂停 HTTP 轮询（WS 推送兜底）', async () => {
    renderHook(() => useRealtimeQuote('600519'));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(1);

    Object.defineProperty(document, 'hidden', { value: true, configurable: true });
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    // 隐藏期间不发起 HTTP 轮询，仅保留订阅
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(1);
    expect(mockWsSend).toHaveBeenCalledWith({ type: 'subscribe_stock', codes: ['600519'] });
  });

  it('WS 推送更新行情与交易状态，卸载时解绑订阅', async () => {
    let subscriber: ((msg: any) => void) | null = null;
    mockWsSubscribe.mockImplementation((fn: (msg: any) => void) => {
      subscriber = fn;
      return () => { subscriber = null; };
    });
    const { result, unmount } = renderHook(() => useRealtimeQuote('600519'));
    expect(subscriber).not.toBeNull();

    act(() => {
      subscriber!({ type: 'quote', code: '600519', data: makeQuote({ isTrading: true, price: 1705 }) });
    });
    expect(result.current.quote?.price).toBe(1705);

    unmount();
    expect(mockWsSend).toHaveBeenCalledWith({ type: 'unsubscribe_stock', codes: ['600519'] });
  });
});
