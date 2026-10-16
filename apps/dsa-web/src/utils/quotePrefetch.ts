/**
 * 「查看个股 = 读公共池」的前置预热。
 *
 * 2026-10-16 线上实测（抽样 400 行池内行情）：
 *   窗口  60s → 命中 199/399（50%）
 *   窗口 180s → 命中 201/399（50%）
 *   窗口 1800s → 命中 205/399（51%）
 * 也就是说——把池优先的时效窗口放宽**几乎没有收益**：真正决定命中率的是「这只票最近有没有被取过数」，
 * 而不是窗口多长。所以正确的加强点是：对「用户马上就要看的票」提前取一次。
 *
 * 收益：搜索结果被高亮（悬停/键盘）时预热一只票 → 点开详情时命中
 * ① 行情层 10s 进程内缓存、② 公共池（回填按码节流 30s，会写进池子给下一个访客用），
 * 于是点开几乎瞬开，池子的命中率也跟着上去了。
 *
 * 代价控制：同码在 `minIntervalMs` 内只预取一次（刷列表不会把行情接口打爆）；调用本身 `silent`，
 * 失败静默丢弃，绝不影响搜索体验。
 */
import { klineApi } from '../api/kline';

/** 同码预取的最小间隔（毫秒）：30s 与后端「池回填节流」同量级 */
export const DEFAULT_PREFETCH_MIN_INTERVAL_MS = 30_000;

const lastPrefetchAt = new Map<string, number>();
const inflight = new Set<string>();

/** 测试用：清空节流状态 */
export const resetQuotePrefetchState = (): void => {
  lastPrefetchAt.clear();
  inflight.clear();
};

/**
 * 预热一只（或多只）票的行情：命中进程内缓存 + 写公共池，供紧接着的详情页秒开。
 * 返回是否真的发起了请求（被节流/去重时返回 false）。
 */
export const prefetchQuotes = (
  codes: Array<string | null | undefined>,
  options?: { minIntervalMs?: number; now?: number },
): boolean => {
  const minInterval = options?.minIntervalMs ?? DEFAULT_PREFETCH_MIN_INTERVAL_MS;
  const now = options?.now ?? Date.now();
  const wanted: string[] = [];
  for (const raw of codes) {
    const code = String(raw ?? '').trim().toUpperCase();
    if (!code || inflight.has(code)) continue;
    const last = lastPrefetchAt.get(code);
    if (last !== undefined && now - last < minInterval) continue;
    wanted.push(code);
  }
  if (wanted.length === 0) return false;
  wanted.forEach((code) => {
    lastPrefetchAt.set(code, now);
    inflight.add(code);
  });
  void klineApi
    .getRealtimeQuotesBatch(wanted)
    .catch(() => undefined)
    .finally(() => wanted.forEach((code) => inflight.delete(code)));
  return true;
};
