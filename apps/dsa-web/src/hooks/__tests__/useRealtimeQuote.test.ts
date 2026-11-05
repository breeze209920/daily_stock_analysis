import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearRealtimeQuoteSharedCache, useRealtimeQuote } from '../useRealtimeQuote';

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

/** 后端 WS 推送的真实形态：`RealtimeQuote.model_dump()` 是 snake_case（HTTP 路径才转 camelCase） */
const snakeCasePush = {
  stock_code: '600519',
  stock_name: '贵州茅台',
  price: 1712.5,
  change: 12.5,
  change_pct: 0.74,
  prev_close: 1700.0,
  turnover_rate: 1.1,
  volume_ratio: 1.3,
  market_phase: 'intraday',
  is_trading: true,
  updated_at: '2026-10-16T10:00:00+08:00',
  data_source: 'tencent',
};

describe('useRealtimeQuote（单只行情自适应轮询）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    clearRealtimeQuoteSharedCache();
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

  it('多个组件同时订阅同一股票时复用同一份行情请求和价格', async () => {
    let resolveQuote: (quote: ReturnType<typeof makeQuote>) => void = () => {};
    mockGetRealtimeQuote.mockImplementation(() => new Promise((resolve) => {
      resolveQuote = resolve;
    }));

    const first = renderHook(() => useRealtimeQuote('600519'));
    const second = renderHook(() => useRealtimeQuote('600519'));
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveQuote(makeQuote({ price: 2.45, changePct: 9.87 }));
      await Promise.resolve();
    });

    expect(first.result.current.quote?.price).toBe(2.45);
    expect(second.result.current.quote?.price).toBe(2.45);
    expect(first.result.current.quote?.changePct).toBe(9.87);
    expect(second.result.current.quote?.changePct).toBe(9.87);
  });

  it('聚焦个股（中控台当前查看）走 1s 兜底并带 ?fast=1，卸载时撤销聚焦', async () => {
    // 固定到一个确定的盘中时刻：聚焦兜底节奏用的是墙钟交易时段判定
    vi.setSystemTime(new Date('2026-11-04T10:00:00+08:00'));
    mockGetRealtimeQuote.mockResolvedValue(makeQuote({ isTrading: true }));
    const { unmount } = renderHook(() => useRealtimeQuote('600519', { focus: true }));

    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    // 首拉就要绕过服务端 10s 快照缓存
    expect(mockGetRealtimeQuote).toHaveBeenCalledWith('600519', true);
    expect(mockWsSend).toHaveBeenCalledWith({ type: 'focus_stock', code: '600519' });

    // 推送未到达（WS 静默）时按 1s 兜底，而不是普通订阅的 3s
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(mockGetRealtimeQuote).toHaveBeenCalledTimes(2);

    unmount();
    expect(mockWsSend).toHaveBeenCalledWith({ type: 'focus_stock', code: '' });
  });

  it('WS 推送是 snake_case 也要归一化成 camelCase（否则卡片全是 -- / 休市）', async () => {
    let subscriber: ((msg: any) => void) | null = null;
    mockWsSubscribe.mockImplementation((fn: (msg: any) => void) => {
      subscriber = fn;
      return () => { subscriber = null; };
    });
    const { result } = renderHook(() => useRealtimeQuote('600519'));

    act(() => {
      subscriber!({ type: 'quote', code: '600519', data: { ...snakeCasePush } });
    });

    const quote = result.current.quote;
    expect(quote?.price).toBe(1712.5);
    expect(quote?.changePct).toBe(0.74);
    expect(quote?.prevClose).toBe(1700);
    expect(quote?.turnoverRate).toBe(1.1);
    expect(quote?.volumeRatio).toBe(1.3);
    expect(quote?.isTrading).toBe(true);
    expect(quote?.marketPhase).toBe('intraday');
    expect(quote?.updatedAt).toBe('2026-10-16T10:00:00+08:00');
    // 原始 snake_case 键不应残留（面板读的是 camelCase 字段）
    expect((quote as unknown as Record<string, unknown>)?.stock_code).toBeUndefined();
  });
});
