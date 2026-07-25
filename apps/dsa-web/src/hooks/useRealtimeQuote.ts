/**
 * useRealtimeQuote Hook (WebSocket 升级版)
 *
 * - 首次加载通过 HTTP 快照拉取
 * - 后续通过 WebSocket 集中分发
 * - 按需订阅，自动解绑
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import type { RealtimeQuote } from '../api/kline';
import { klineApi } from '../api/kline';
import { wsClient } from '../utils/wsClient';

// ─── 单只行情 Hook ──────────────────────────────────────────────────────────

interface UseRealtimeQuoteOptions {
  /** 是否启用，默认 true */
  enabled?: boolean;
}

interface UseRealtimeQuoteResult {
  quote: RealtimeQuote | null;
  isLoading: boolean;
  error: string | null;
  /** 手动触发立即刷新 */
  refresh: () => void;
}

export function useRealtimeQuote(
  stockCode: string | null | undefined,
  options: UseRealtimeQuoteOptions = {},
): UseRealtimeQuoteResult {
  const { enabled = true } = options;

  const [quote, setQuote] = useState<RealtimeQuote | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);

  const doFetch = useCallback(async (code: string) => {
    if (inFlightRef.current || !mountedRef.current) return;
    inFlightRef.current = true;
    try {
      const data = await klineApi.getRealtimeQuote(code);
      if (!mountedRef.current) return;
      setQuote(data);
      setError(null);
    } catch (err) {
      if (!mountedRef.current) return;
      setError(err instanceof Error ? err.message : '行情获取失败');
    } finally {
      inFlightRef.current = false;
      if (mountedRef.current) setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!stockCode || !enabled) {
      setQuote(null);
      return;
    }

    inFlightRef.current = false;
    setIsLoading(true);
    void doFetch(stockCode);

    // 订阅 WS
    wsClient.send({ type: 'subscribe_stock', codes: [stockCode] });

    const unsubscribe = wsClient.subscribe((msg) => {
      if (msg.type === 'quote' && msg.code === stockCode) {
        setQuote(msg.data);
      }
    });

    return () => {
      wsClient.send({ type: 'unsubscribe_stock', codes: [stockCode] });
      unsubscribe();
    };
  }, [stockCode, enabled, doFetch]);

  const refresh = useCallback(() => {
    if (stockCode) {
      setIsLoading(true);
      void doFetch(stockCode);
    }
  }, [stockCode, doFetch]);

  return { quote, isLoading, error, refresh };
}

// ─── 批量行情 Hook ──────────────────────────────────────────────────────────

interface UseMultiRealtimeQuotesResult {
  quotes: Map<string, RealtimeQuote>;
  isLoading: boolean;
  error: string | null;
  refresh: () => void;
}

export function useRealtimeQuotesBatch(
  stockCodes: string[],
  options: UseRealtimeQuoteOptions = {},
): UseMultiRealtimeQuotesResult {
  const { enabled = true } = options;

  const [quotes, setQuotes] = useState<Map<string, RealtimeQuote>>(new Map());
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);
  // 稳定的 codes key，避免数组引用变化触发 effect
  const codesKey = stockCodes.slice(0, 20).join(',');

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const doFetch = useCallback(async (codes: string[]) => {
    if (inFlightRef.current || codes.length === 0 || !mountedRef.current) return;
    inFlightRef.current = true;
    try {
      const resp = await klineApi.getRealtimeQuotesBatch(codes);
      if (!mountedRef.current) return;
      
      setQuotes((prev) => {
        const newMap = new Map(prev);
        for (const q of resp.items) {
          newMap.set(q.stockCode, q);
        }
        return newMap;
      });
      setError(null);
    } catch (err) {
      if (!mountedRef.current) return;
      setError(err instanceof Error ? err.message : '批量行情获取失败');
    } finally {
      inFlightRef.current = false;
      if (mountedRef.current) setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    const codes = codesKey ? codesKey.split(',').filter(Boolean) : [];

    if (!enabled || codes.length === 0) {
      setQuotes(new Map());
      return;
    }

    inFlightRef.current = false;
    setIsLoading(true);
    void doFetch(codes);

    // 订阅 WS
    wsClient.send({ type: 'subscribe_stock', codes });

    const unsubscribe = wsClient.subscribe((msg) => {
      if (msg.type === 'quote' && codes.includes(msg.code)) {
        setQuotes((prev) => {
          const newMap = new Map(prev);
          newMap.set(msg.code, msg.data);
          return newMap;
        });
      }
    });

    return () => {
      wsClient.send({ type: 'unsubscribe_stock', codes });
      unsubscribe();
    };
  }, [codesKey, enabled, doFetch]);

  const refresh = useCallback(() => {
    const codes = codesKey ? codesKey.split(',').filter(Boolean) : [];
    if (codes.length === 0) return;
    setIsLoading(true);
    void doFetch(codes);
  }, [codesKey, doFetch]);

  return { quotes, isLoading, error, refresh };
}
