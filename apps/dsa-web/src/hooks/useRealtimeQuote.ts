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
import { toCamelCase } from '../api/utils';
import { wsClient } from '../utils/wsClient';
import { pickRefreshMs } from '../utils/realtime';

/**
 * 归一化 WS 推送的行情载荷。
 *
 * 后端 `RealtimeQuote` 的字段名是 snake_case（`stock_code` / `change_pct` / `is_trading` …），
 * HTTP 路径有 `toCamelCase` 兜住，**WS 路径没有**——直接把 `msg.data` 塞进 state 的话，
 * 卡片读 `quote.changePct` / `quote.isTrading` 全是 undefined：
 * 涨跌幅显示成 "--"、`isTrading` 假值让卡片变成"⏸ 休市"的灰卡（2026-10-16 用户实测）。
 */
function normalizePushedQuote(data: unknown): RealtimeQuote {
  return toCamelCase<RealtimeQuote>(data);
}

// ─── 单只行情 Hook ──────────────────────────────────────────────────────────

interface UseRealtimeQuoteOptions {
  /** 是否启用，默认 true */
  enabled?: boolean;
  /**
   * 停用时是否保留最后一份行情，默认 false（清空）。
   *
   * 矩阵这类「收起/展开」会短暂停用的面板需要 true：否则展开瞬间所有卡片先显示"—"，
   * 等下一次请求回来才填上。保留的只是**快照**——停用期间依旧不订阅 WS、不发 HTTP，
   * 避免"停用"名不副实。
   */
  keepQuotesWhenDisabled?: boolean;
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
  // 最新行情交易状态（供自适应轮询闭包读取，避免 effect 因行情变化反复重建）
  const tradingRef = useRef(false);

  const doFetch = useCallback(async (code: string) => {
    if (inFlightRef.current || !mountedRef.current) return;
    inFlightRef.current = true;
    try {
      const data = await klineApi.getRealtimeQuote(code);
      if (!mountedRef.current) return;
      tradingRef.current = !!data.isTrading;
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

    // 订阅 WS
    wsClient.send({ type: 'subscribe_stock', codes: [stockCode] });

    const unsubscribe = wsClient.subscribe((msg) => {
      if (msg.type === 'quote' && msg.code === stockCode) {
        const pushed = normalizePushedQuote(msg.data);
        tradingRef.current = !!pushed?.isTrading;
        setQuote(pushed);
      }
    });

    // 自适应轮询节奏：盘中 3s / 非盘中 15s / 页面隐藏 30s（隐藏时不发请求，WS 推送兜底）。
    // 首次快照返回后按最新交易状态建立轮询节奏，避免用挂载时的未知状态调度首轮。
    let timer: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      const delay = pickRefreshMs({
        trading: tradingRef.current,
        collapsed: false,
        hidden: typeof document !== 'undefined' && document.hidden,
      });
      timer = setTimeout(() => {
        if (!document.hidden) void doFetch(stockCode);
        schedule();
      }, delay);
    };
    // 首拉快照；快照完成后启动自适应轮询（此时 tradingRef 已就绪）
    void doFetch(stockCode).finally(() => {
      if (!mountedRef.current) return;
      schedule();
    });

    return () => {
      if (timer) clearTimeout(timer);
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
  const { enabled = true, keepQuotesWhenDisabled = false } = options;

  const [quotes, setQuotes] = useState<Map<string, RealtimeQuote>>(new Map());
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);
  // 稳定的 codes key，避免数组引用变化触发 effect；
  // 全量参与订阅与拉取，不再截断前 20 只，支持 500+ 只股票实时监控
  const codesKey = stockCodes.join(',');
  // 单次批量接口上限（后端 POST /api/v1/realtime/quotes 最多 100 只）
  const BATCH_LIMIT = 50;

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
      // 全量分片拉取：避免超大批量触发后端上限，且任一分片失败不影响其他
      const chunks: string[][] = [];
      for (let i = 0; i < codes.length; i += BATCH_LIMIT) {
        chunks.push(codes.slice(i, i + BATCH_LIMIT));
      }
      const responses = await Promise.all(chunks.map((chunk) => klineApi.getRealtimeQuotesBatch(chunk)));
      if (!mountedRef.current) return;

      setQuotes((prev) => {
        const newMap = new Map(prev);
        for (const resp of responses) {
          for (const q of resp.items) {
            newMap.set(q.stockCode, q);
          }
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
      if (!keepQuotesWhenDisabled) setQuotes(new Map());
      return;
    }

    inFlightRef.current = false;
    setIsLoading(true);
    void doFetch(codes);

    // 订阅 WS
    wsClient.send({ type: 'subscribe_stock', codes });

    const unsubscribe = wsClient.subscribe((msg) => {
      if (msg.type === 'quote' && codes.includes(msg.code)) {
        const pushed = normalizePushedQuote(msg.data);
        setQuotes((prev) => {
          const newMap = new Map(prev);
          newMap.set(msg.code, pushed);
          return newMap;
        });
      }
    });

    const intervalId = setInterval(() => {
      // 页面隐藏时暂停 HTTP 轮询（WS 推送持续兜底），减少后台无效请求
      if (!document.hidden) void doFetch(codes);
    }, 10000);

    return () => {
      clearInterval(intervalId);
      wsClient.send({ type: 'unsubscribe_stock', codes });
      unsubscribe();
    };
  }, [codesKey, enabled, doFetch, keepQuotesWhenDisabled]);

  const refresh = useCallback(() => {
    const codes = codesKey ? codesKey.split(',').filter(Boolean) : [];
    if (codes.length === 0) return;
    setIsLoading(true);
    void doFetch(codes);
  }, [codesKey, doFetch]);

  return { quotes, isLoading, error, refresh };
}
