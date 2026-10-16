/**
 * 盯盘系统实时性工具
 *
 * 1. 行情新鲜度判定：updatedAt 超时视为「数据延迟」（HTTP 轮询兜底，WS 推送中断时可见）
 * 2. 自适应刷新节奏：盘中高频（3s）、非盘中中频（15s）、折叠/页面隐藏低频（30s），
 *    在实时性与服务器压力之间取平衡（WS 推送负责盘中即时性，HTTP 轮询仅兜底）
 */

import type { RealtimeQuote } from '../api/kline';

/** 行情数据延迟阈值：3 分钟 */
export const QUOTE_STALE_MS = 3 * 60 * 1000;

/** 行情时间戳的默认时区（后端把裸时间戳按上海时间生成，见下方 parseQuoteTime） */
export const QUOTE_TIME_ZONE = 'Asia/Shanghai';

/** 行情新鲜度分级 */
export type QuoteFreshness = 'fresh' | 'stale' | 'unknown';

/**
 * 解析行情时间戳，返回毫秒时间戳（非法输入返回 NaN）。
 *
 * 后端 `updated_at` 是**裸的上海时间**（`datetime.now().isoformat()`，无时区后缀），
 * 后端侧已有同样的约定与回归用例（`tests/test_next_day_live_monitor.py`）。
 * 而 `new Date('2026-10-15T22:30:12')` 在浏览器里按**本机时区**解释：
 * 非 UTC+8 的浏览器会把每条行情都算成 8 小时前，「⚠ 数据延迟」角标满屏误报。
 * 这里显式补 `+08:00`，让判据与数据来源一致；带时区后缀的串原样交给 Date 解析。
 */
export function parseQuoteTime(raw: string | null | undefined): number {
  const text = String(raw ?? '').trim();
  if (!text) return NaN;
  const hasTimeZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(text);
  return new Date(hasTimeZone ? text : `${text}+08:00`).getTime();
}

/** 判断行情快照是否已延迟（updatedAt 缺失视为未知，不误报） */
export function isQuoteStale(
  quote: Pick<RealtimeQuote, 'updatedAt'> | null | undefined,
  now: number = Date.now(),
  maxAgeMs: number = QUOTE_STALE_MS,
): boolean {
  if (!quote?.updatedAt) return false;
  const t = parseQuoteTime(quote.updatedAt);
  if (Number.isNaN(t)) return false;
  return now - t > maxAgeMs;
}

/** 行情新鲜度分级 */
export function quoteFreshness(
  quote: Pick<RealtimeQuote, 'updatedAt'> | null | undefined,
  now: number = Date.now(),
): QuoteFreshness {
  if (!quote?.updatedAt) return 'unknown';
  return isQuoteStale(quote, now) ? 'stale' : 'fresh';
}

export interface RefreshDecision {
  /** 是否处于交易时段（任意监控标的开市即视为盘中） */
  trading: boolean;
  /** 矩阵是否折叠 / 不可见 */
  collapsed: boolean;
  /** 页面是否隐藏（后台标签页） */
  hidden: boolean;
}

/** 自适应轮询间隔（毫秒） */
export function pickRefreshMs(decision: RefreshDecision): number {
  if (decision.hidden || decision.collapsed) return 30000;
  return decision.trading ? 3000 : 15000;
}
