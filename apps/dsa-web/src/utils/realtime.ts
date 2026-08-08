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

/** 行情新鲜度分级 */
export type QuoteFreshness = 'fresh' | 'stale' | 'unknown';

/** 判断行情快照是否已延迟（updatedAt 缺失视为未知，不误报） */
export function isQuoteStale(
  quote: Pick<RealtimeQuote, 'updatedAt'> | null | undefined,
  now: number = Date.now(),
  maxAgeMs: number = QUOTE_STALE_MS,
): boolean {
  if (!quote?.updatedAt) return false;
  const t = new Date(quote.updatedAt).getTime();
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
