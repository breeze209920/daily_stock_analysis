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
import { pickRefreshMs, wsFallbackIntervalMs } from '../utils/realtime';
import { noteQuoteArrival } from '../utils/renderLatency';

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

export const QUOTE_BATCH_FLUSH_MS = 16;

/**
 * 聚焦个股（中控台当前查看的那只）的 HTTP 兜底节奏。
 *
 * WS 快通道正常时 ``wsFallbackIntervalMs`` 仍会把它压到 30s，
 * 只有推送中断才会按 1s 兜底，避免「双通道」重复拉同一份行情。
 */
export const FOCUS_REFRESH_MS = 1_000;

const SINGLE_QUOTE_CACHE_TTL_MS = 3_000;
const singleQuoteCache = new Map<string, {
  quote: RealtimeQuote;
  receivedAt: number;
}>();
const singleQuoteInFlight = new Map<string, Promise<RealtimeQuote>>();

function getCachedSingleQuote(code: string): RealtimeQuote | null {
  const cached = singleQuoteCache.get(code);
  if (!cached || Date.now() - cached.receivedAt >= SINGLE_QUOTE_CACHE_TTL_MS) {
    return null;
  }
  return cached.quote;
}

function cacheSingleQuote(code: string, quote: RealtimeQuote): void {
  singleQuoteCache.set(code, { quote, receivedAt: Date.now() });
}

function fetchSingleQuoteShared(code: string, force = false): Promise<RealtimeQuote> {
  const cached = force ? null : getCachedSingleQuote(code);
  if (cached) return Promise.resolve(cached);
  const pending = singleQuoteInFlight.get(code);
  if (pending) return pending;
  // force 同时透传给后端（?fast=1 绕过服务端 10s 快照缓存），中控台聚焦个股才不会吃到旧价
  const request = klineApi.getRealtimeQuote(code, force)
    .then((quote) => {
      cacheSingleQuote(code, quote);
      return quote;
    })
    .finally(() => {
      singleQuoteInFlight.delete(code);
    });
  singleQuoteInFlight.set(code, request);
  return request;
}

/** Test-only isolation for the module-level shared quote snapshot. */
export function clearRealtimeQuoteSharedCache(): void {
  singleQuoteCache.clear();
  singleQuoteInFlight.clear();
}

export function mergeQuoteSnapshot(
  previous: RealtimeQuote | undefined,
  next: RealtimeQuote,
): RealtimeQuote {
  if (!previous) return next;
  const previousTime = Date.parse(String(previous.updatedAt || ''));
  const nextTime = Date.parse(String(next.updatedAt || ''));
  if (Number.isFinite(previousTime) && Number.isFinite(nextTime) && nextTime < previousTime) {
    return previous;
  }
  return next;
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
  /**
   * 是否为「中控台当前查看」的聚焦个股，默认 false。
   *
   * 聚焦后：WS 侧走 0.5s 快通道（后端 focus_stock），HTTP 快照用 ?fast=1
   * 绕过服务端 10s 缓存，推送中断时按 1s 兜底——单价不再被全量订阅的
   * 5s/10s 节奏拖慢。
   */
  focus?: boolean;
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
  const { enabled = true, focus = false } = options;

  const [quote, setQuote] = useState<RealtimeQuote | null>(() => (
    stockCode && enabled ? getCachedSingleQuote(stockCode) : null
  ));
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);
  // 是否聚焦个股（供定时器闭包读取，避免 effect 因开关变化反复重建）
  const focusRef = useRef(focus);
  // 最新行情交易状态（供自适应轮询闭包读取，避免 effect 因行情变化反复重建）
  const tradingRef = useRef(false);
  // 最近一次 WS 推送时刻：推送新鲜时把 HTTP 轮询降级为兜底
  const lastPushAtRef = useRef(0);

  const doFetch = useCallback(async (code: string, force = false) => {
    if (inFlightRef.current || !mountedRef.current) return;
    inFlightRef.current = true;
    try {
      const cached = force ? null : getCachedSingleQuote(code);
      const data = cached ?? await fetchSingleQuoteShared(code, force);
      if (!mountedRef.current) return;
      tradingRef.current = !!data.isTrading;
      cacheSingleQuote(code, data);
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

    focusRef.current = focus;
    inFlightRef.current = false;
    setIsLoading(true);
    const cached = getCachedSingleQuote(stockCode);
    setQuote(cached);
    if (cached) setIsLoading(false);

    // 订阅 WS
    wsClient.send({ type: 'subscribe_stock', codes: [stockCode] });

    // 聚焦意图：后端据此给这只票单独开 0.5s 快通道。
    // 页面隐藏时撤掉，避免后台标签页持续按快通道打上游；回到前台再补发。
    const syncFocusIntent = () => {
      if (!focus) return;
      const hidden = typeof document !== 'undefined' && document.hidden;
      wsClient.send({ type: 'focus_stock', code: hidden ? '' : stockCode });
    };
    syncFocusIntent();
    if (focus && typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', syncFocusIntent);
    }

    const unsubscribe = wsClient.subscribe((msg) => {
      if (msg.type === 'quote' && msg.code === stockCode) {
        const pushed = normalizePushedQuote(msg.data);
        tradingRef.current = !!pushed?.isTrading;
        lastPushAtRef.current = Date.now();
        cacheSingleQuote(stockCode, pushed);
        setQuote(pushed);
      }
    });

    // 自适应轮询节奏：盘中 3s / 非盘中 15s / 页面隐藏 30s（隐藏时不发请求，WS 推送兜底）。
    // WS 推送仍然新鲜时把 HTTP 轮询压到 30s，避免「推送 + 轮询」双通道重复拉同一份行情。
    // 首次快照返回后按最新交易状态建立轮询节奏，避免用挂载时的未知状态调度首轮。
    // 聚焦个股额外拿到 1s 兜底节奏，且请求带 ?fast=1 绕过服务端 10s 快照缓存。
    let timer: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      const base = pickRefreshMs({
        trading: tradingRef.current,
        collapsed: false,
        hidden: typeof document !== 'undefined' && document.hidden,
      });
      const activeMs = focusRef.current ? FOCUS_REFRESH_MS : base;
      const delay = wsFallbackIntervalMs(activeMs, base, lastPushAtRef.current);
      timer = setTimeout(() => {
        if (!document.hidden) void doFetch(stockCode, focusRef.current);
        schedule();
      }, delay);
    };
    // 首拉快照；快照完成后启动自适应轮询（此时 tradingRef 已就绪）
    void doFetch(stockCode, focus).finally(() => {
      if (!mountedRef.current) return;
      schedule();
    });

    return () => {
      if (timer) clearTimeout(timer);
      if (focus && typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', syncFocusIntent);
      }
      wsClient.send({ type: 'unsubscribe_stock', codes: [stockCode] });
      if (focus) wsClient.send({ type: 'focus_stock', code: '' });
      unsubscribe();
    };
  }, [stockCode, enabled, focus, doFetch]);

  const refresh = useCallback(() => {
    if (stockCode) {
      setIsLoading(true);
      void doFetch(stockCode, true);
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
  const pendingQuotesRef = useRef(new Map<string, RealtimeQuote>());
  const flushTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // 最近一次 WS 推送时刻：推送新鲜时把 HTTP 轮询降级为兜底
  const lastPushAtRef = useRef(0);
  // 稳定的 codes key，避免数组引用变化触发 effect；
  // 全量参与订阅与拉取，不再截断前 20 只，支持 500+ 只股票实时监控
  const codesKey = stockCodes.join(',');
  // 单次批量接口上限（后端 POST /api/v1/realtime/quotes 最多 100 只）
  const BATCH_LIMIT = 50;
  const flushPendingQuotes = useCallback(() => {
    flushTimerRef.current = null;
    if (!mountedRef.current || pendingQuotesRef.current.size === 0) return;
    const updates = pendingQuotesRef.current;
    pendingQuotesRef.current = new Map();
    setQuotes((prev) => {
      const next = new Map(prev);
      updates.forEach((quote, code) => {
        next.set(code, mergeQuoteSnapshot(next.get(code), quote));
      });
      return next;
    });
  }, []);
  const enqueueQuote = useCallback((code: string, quote: RealtimeQuote) => {
    pendingQuotesRef.current.set(code, quote);
    if (flushTimerRef.current != null) return;
    flushTimerRef.current = setTimeout(flushPendingQuotes, QUOTE_BATCH_FLUSH_MS);
  }, [flushPendingQuotes]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (flushTimerRef.current != null) {
        clearTimeout(flushTimerRef.current);
        flushTimerRef.current = null;
      }
      pendingQuotesRef.current.clear();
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
      // 进度式合并：每个分片返回就立刻写入 state。
      // 旧写法等 Promise.all 全部返回才一次性 setQuotes，500 只盯盘时必须等最慢分片，
      // 首屏在 5~8s 内一直是"--"；进度式后第 1 个分片回来即可先渲染。
      await Promise.all(chunks.map(async (chunk) => {
        const resp = await klineApi.getRealtimeQuotesBatch(chunk);
        if (!mountedRef.current || resp.items.length === 0) return;
        setQuotes((prev) => {
          const next = new Map(prev);
          for (const q of resp.items) {
            next.set(q.stockCode, mergeQuoteSnapshot(next.get(q.stockCode), q));
          }
          return next;
        });
      }));
      if (!mountedRef.current) return;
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
      pendingQuotesRef.current.clear();
      return;
    }

    inFlightRef.current = false;
    setIsLoading(true);
    void doFetch(codes);

    // 订阅 WS
    wsClient.send({ type: 'subscribe_stock', codes });

    const unsubscribe = wsClient.subscribe((msg) => {
      if (msg.type === 'quote' && codes.includes(msg.code)) {
        // 到达时刻先记账，卡片绘制完成后再结算，用于统计推送→渲染端到端耗时
        noteQuoteArrival(msg.code);
        lastPushAtRef.current = Date.now();
        const pushed = normalizePushedQuote(msg.data);
        enqueueQuote(msg.code, pushed);
      }
    });

    // 自适应兜底轮询：WS 推送新鲜时 30s、盘中 15s、收盘后 60s、页面隐藏 60s。
    // 之前所有实例统一 10s（多个面板叠加后实测 0.3 req/s × 750ms ≈ 22% 单核）。
    let timer: ReturnType<typeof setTimeout> | undefined;
    const schedule = () => {
      const delay = typeof document !== 'undefined' && document.hidden
        ? 60_000
        : wsFallbackIntervalMs(15_000, 60_000, lastPushAtRef.current);
      timer = setTimeout(() => {
        if (!document.hidden) void doFetch(codes);
        schedule();
      }, delay);
    };
    schedule();

    return () => {
      if (timer) clearTimeout(timer);
      if (flushTimerRef.current != null) {
        clearTimeout(flushTimerRef.current);
        flushTimerRef.current = null;
      }
      wsClient.send({ type: 'unsubscribe_stock', codes });
      unsubscribe();
    };
  }, [codesKey, enabled, doFetch, enqueueQuote, keepQuotesWhenDisabled]);

  const refresh = useCallback(() => {
    const codes = codesKey ? codesKey.split(',').filter(Boolean) : [];
    if (codes.length === 0) return;
    setIsLoading(true);
    void doFetch(codes);
  }, [codesKey, doFetch]);

  return { quotes, isLoading, error, refresh };
}
