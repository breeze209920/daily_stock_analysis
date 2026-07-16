/**
 * useRealtimeQuote Hook
 *
 * 专为盘中实时行情轮询设计：
 * - 智能轮询：盘中 15s 刷新，非交易时间自动停止
 * - 支持单只与批量股票订阅
 * - 切换股票时立即触发一次请求（< 1s 展示数据）
 * - 页面失焦自动暂停，恢复焦点立即刷新（节省资源）
 * - 请求去重：同一时刻同一代码不会并发请求
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import type { RealtimeQuote } from '../api/kline';
import { klineApi } from '../api/kline';

// 盘中轮询间隔（毫秒）
const POLL_INTERVAL_MS = 15_000;
// 非盘中不启动轮询，只做初次快照
const isMarketOpen = (): boolean => {
  const now = new Date();
  const day = now.getDay(); // 0=日, 6=六
  if (day === 0 || day === 6) return false;
  const h = now.getHours();
  const m = now.getMinutes();
  const hm = h * 60 + m;
  // A 股 9:30-11:30 / 13:00-15:00
  return (hm >= 9 * 60 + 30 && hm < 11 * 60 + 30) || (hm >= 13 * 60 && hm < 15 * 60);
};

// ─── 单只行情 Hook ──────────────────────────────────────────────────────────

interface UseRealtimeQuoteOptions {
  /** 是否启用轮询，默认 true */
  enabled?: boolean;
  /** 轮询间隔毫秒，默认 15000 */
  intervalMs?: number;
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
  const { enabled = true, intervalMs = POLL_INTERVAL_MS } = options;

  const [quote, setQuote] = useState<RealtimeQuote | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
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

  const startPolling = useCallback(
    (code: string) => {
      if (timerRef.current !== null) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      if (!isMarketOpen()) return; // 非交易时间不轮询
      timerRef.current = setInterval(() => {
        void doFetch(code);
      }, intervalMs);
    },
    [doFetch, intervalMs],
  );

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (!stockCode || !enabled) {
      setQuote(null);
      setError(null);
      if (timerRef.current !== null) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      return;
    }

    // 切换股票时，清空上一次的行情，强制重置请求锁
    setQuote(null);
    inFlightRef.current = false;

    // 立即请求一次（切换股票时 < 1s 内展示数据）
    setIsLoading(true);
    void doFetch(stockCode);

    // 盘中启动轮询
    startPolling(stockCode);

    return () => {
      if (timerRef.current !== null) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [stockCode, enabled, doFetch, startPolling]);


  // 页面可见性变化：失焦暂停，恢复时立即刷新
  useEffect(() => {
    if (!stockCode || !enabled) return;

    const handleVisibility = () => {
      if (document.hidden) {
        if (timerRef.current !== null) {
          clearInterval(timerRef.current);
          timerRef.current = null;
        }
      } else {
        void doFetch(stockCode);
        startPolling(stockCode);
      }
    };

    document.addEventListener('visibilitychange', handleVisibility);
    return () => {
      document.removeEventListener('visibilitychange', handleVisibility);
    };
  }, [stockCode, enabled, doFetch, startPolling]);

  const refresh = useCallback(() => {
    if (!stockCode) return;
    setIsLoading(true);
    void doFetch(stockCode);
  }, [stockCode, doFetch]);

  return { quote, isLoading, error, refresh };
}


// ─── 批量行情 Hook ──────────────────────────────────────────────────────────

interface UseRealtimeQuotesBatchResult {
  quotes: Map<string, RealtimeQuote>;
  isLoading: boolean;
  error: string | null;
  refresh: () => void;
}

export function useRealtimeQuotesBatch(
  stockCodes: string[],
  options: UseRealtimeQuoteOptions = {},
): UseRealtimeQuotesBatchResult {
  const { enabled = true, intervalMs = POLL_INTERVAL_MS } = options;

  const [quotes, setQuotes] = useState<Map<string, RealtimeQuote>>(new Map());
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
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

  const doFetch = useCallback(
    async (codes: string[]) => {
      if (inFlightRef.current || codes.length === 0 || !mountedRef.current) return;
      inFlightRef.current = true;
      try {
        const resp = await klineApi.getRealtimeQuotesBatch(codes);
        if (!mountedRef.current) return;
        const newMap = new Map<string, RealtimeQuote>();
        for (const q of resp.items) {
          newMap.set(q.stockCode, q);
        }
        setQuotes(newMap);
        setError(null);
      } catch (err) {
        if (!mountedRef.current) return;
        setError(err instanceof Error ? err.message : '批量行情获取失败');
      } finally {
        inFlightRef.current = false;
        if (mountedRef.current) setIsLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    const codes = codesKey ? codesKey.split(',').filter(Boolean) : [];

    if (timerRef.current !== null) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }

    if (!enabled || codes.length === 0) {
      setQuotes(new Map());
      return;
    }

    // 切换股票列表时，强制重置请求锁，确保新列表第一次请求不被阻塞
    inFlightRef.current = false;

    setIsLoading(true);
    void doFetch(codes);

    if (isMarketOpen()) {
      timerRef.current = setInterval(() => void doFetch(codes), intervalMs);
    }

    return () => {
      if (timerRef.current !== null) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [codesKey, enabled, doFetch, intervalMs]);

  const refresh = useCallback(() => {
    const codes = codesKey ? codesKey.split(',').filter(Boolean) : [];
    if (codes.length === 0) return;
    setIsLoading(true);
    void doFetch(codes);
  }, [codesKey, doFetch]);

  return { quotes, isLoading, error, refresh };
}
