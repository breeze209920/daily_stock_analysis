import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  mergeQuoteSnapshot,
  QUOTE_BATCH_FLUSH_MS,
  useRealtimeQuotesBatch,
} from '../useRealtimeQuote';

const {
  mockGetRealtimeQuotesBatch,
  mockWsSend,
  mockWsSubscribe,
} = vi.hoisted(() => ({
  mockGetRealtimeQuotesBatch: vi.fn(),
  mockWsSend: vi.fn(),
  mockWsSubscribe: vi.fn(),
}));

vi.mock('../../api/kline', () => ({
  klineApi: {
    getRealtimeQuotesBatch: mockGetRealtimeQuotesBatch,
  },
}));

vi.mock('../../utils/wsClient', () => ({
  wsClient: {
    send: mockWsSend,
    subscribe: mockWsSubscribe,
  },
}));

const makeQuote = (stockCode: string) => ({
  stockCode,
  stockName: `股票${stockCode}`,
  price: 10.0,
  changePct: 1.0,
  isTrading: true,
  updatedAt: '2026-08-04T10:00:00+08:00',
  dataSource: 'em',
});

describe('useRealtimeQuotesBatch', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockWsSubscribe.mockReturnValue(() => {});
    mockGetRealtimeQuotesBatch.mockImplementation((codes: string[]) =>
      Promise.resolve({ items: codes.map(makeQuote), total: codes.length, fetchedAt: 'now' }),
    );
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('subscribes all codes via WebSocket without truncating at 20', async () => {
    const codes = Array.from({ length: 45 }, (_, i) => `60000${i}`.slice(0, 6));
    renderHook(() => useRealtimeQuotesBatch(codes));

    await waitFor(() => {
      expect(mockWsSend).toHaveBeenCalledWith({ type: 'subscribe_stock', codes });
    });
  });

  it('chunks large code lists into ≤50 per batch request and merges results', async () => {
    const codes = Array.from({ length: 120 }, (_, i) => `00000${i}`.slice(-6));

    const { result } = renderHook(() => useRealtimeQuotesBatch(codes));

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    const calls = mockGetRealtimeQuotesBatch.mock.calls.map((c) => c[0]);
    expect(calls.length).toBeGreaterThanOrEqual(3);
    for (const call of calls) {
      expect(call.length).toBeLessThanOrEqual(50);
    }
    const allRequested = calls.flat();
    expect(allRequested.length).toBe(120);
    // 每只股票都有行情，且按需订阅不截断
    expect(result.current.quotes.size).toBe(120);
  });

  it('keeps previously fetched quotes on refresh and updates them', async () => {
    const codes = ['600001', '600002'];
    const { result } = renderHook(() => useRealtimeQuotesBatch(codes));

    await waitFor(() => {
      expect(result.current.quotes.size).toBe(2);
    });

    act(() => {
      void result.current.refresh();
    });

    await waitFor(() => {
      expect(mockGetRealtimeQuotesBatch.mock.calls.length).toBeGreaterThanOrEqual(2);
    });
    expect(result.current.quotes.size).toBe(2);
  });

  it('WS 推送的 snake_case 行情会被归一化（批量卡片同样不能出现 -- / 休市）', async () => {
    let subscriber: ((msg: any) => void) | null = null;
    mockWsSubscribe.mockImplementation((fn: (msg: any) => void) => {
      subscriber = fn;
      return () => { subscriber = null; };
    });
    const { result } = renderHook(() => useRealtimeQuotesBatch(['600001']));
    await waitFor(() => expect(mockWsSend).toHaveBeenCalled());

    act(() => {
      subscriber!({
        type: 'quote',
        code: '600001',
        data: {
          stock_code: '600001',
          stock_name: '邯郸钢铁',
          price: 4.56,
          change_pct: -1.23,
          prev_close: 4.62,
          turnover_rate: 0.9,
          market_phase: 'intraday',
          is_trading: true,
          updated_at: '2026-10-16T10:00:00+08:00',
        },
      });
    });

    await waitFor(() => expect(result.current.quotes.get('600001')?.price).toBe(4.56));
    const pushed = result.current.quotes.get('600001');
    expect(pushed?.price).toBe(4.56);
    expect(pushed?.changePct).toBe(-1.23);
    expect(pushed?.prevClose).toBe(4.62);
    expect(pushed?.isTrading).toBe(true);
    expect((pushed as unknown as Record<string, unknown>)?.change_pct).toBeUndefined();
  });

  it('coalesces a burst of WS quotes into one frame-sized state flush', async () => {
    let subscriber: ((msg: any) => void) | null = null;
    mockWsSubscribe.mockImplementation((fn: (msg: any) => void) => {
      subscriber = fn;
      return () => { subscriber = null; };
    });
    const codes = Array.from({ length: 24 }, (_, index) => String(600100 + index));
    const { result } = renderHook(() => useRealtimeQuotesBatch(codes));
    await waitFor(() => expect(mockWsSend).toHaveBeenCalled());
    vi.useFakeTimers();

    act(() => {
      codes.forEach((code, index) => {
        subscriber!({
          type: 'quote',
          code,
          data: {
            stock_code: code,
            price: 20 + index / 10,
            change_pct: index - 8,
            is_trading: true,
            updated_at: `2026-10-20T14:00:${String(index).padStart(2, '0')}+08:00`,
          },
        });
      });
      vi.advanceTimersByTime(QUOTE_BATCH_FLUSH_MS);
    });

    expect(QUOTE_BATCH_FLUSH_MS).toBeLessThan(100);
    expect(result.current.quotes.size).toBe(24);
    expect(result.current.quotes.get('600100')?.price).toBe(20);
    expect(result.current.quotes.get('600123')?.price).toBe(22.3);
  });

  it('never lets an older HTTP snapshot overwrite a newer WS quote', () => {
    const newer = {
      ...makeQuote('600001'),
      price: 12,
      updatedAt: '2026-10-20T14:00:02+08:00',
    };
    const older = {
      ...makeQuote('600001'),
      price: 11.8,
      updatedAt: '2026-10-20T14:00:01+08:00',
    };
    expect(mergeQuoteSnapshot(newer, older).price).toBe(12);
  });
});
