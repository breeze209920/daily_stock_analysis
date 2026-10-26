/**
 * 盯盘端到端渲染延迟埋点。
 *
 * 口径：行情消息（WS 推送 / HTTP 快照）到达浏览器 → 对应卡片在下一帧绘制完成。
 * 只统计「服务端推送 → 前端渲染」这一段，不含上游数据源自身的抓取耗时。
 *
 * 为什么单独放一个模块：wsClient / useRealtimeQuotesBatch / MonitorCard 三处都要写读，
 * 放 Hook 里会随组件卸载丢失，放 module 级才能跨卡片汇总出 p50 / p95。
 */

export interface RenderLatencyStats {
  /** 有效样本数 */
  count: number;
  /** 毫秒，中位数 */
  p50: number;
  /** 毫秒，95 分位 */
  p95: number;
  /** 毫秒，最大值 */
  max: number;
  /** 毫秒，最近一次 */
  last: number;
}

const MAX_SAMPLES = 400;
const SAMPLE_TTL_MS = 60_000;

interface Sample {
  cost: number;
  at: number;
}

const samples: Sample[] = [];
/** code -> 消息到达时间（取最早的一次，避免同帧多条推送反复覆盖） */
const pending = new Map<string, number>();

const now = (): number => (
  typeof performance !== 'undefined' ? performance.now() : Date.now()
);

function prune(current: number) {
  while (samples.length > 0 && current - samples[0].at > SAMPLE_TTL_MS) {
    samples.shift();
  }
  while (samples.length > MAX_SAMPLES) {
    samples.shift();
  }
}

function percentile(sorted: number[], ratio: number): number {
  if (sorted.length === 0) return 0;
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1));
  return sorted[index];
}

export function getRenderLatencyStats(): RenderLatencyStats {
  const current = now();
  prune(current);
  if (samples.length === 0) {
    return { count: 0, p50: 0, p95: 0, max: 0, last: 0 };
  }
  const values = samples.map((sample) => sample.cost).sort((a, b) => a - b);
  return {
    count: values.length,
    p50: Number(percentile(values, 0.5).toFixed(1)),
    p95: Number(percentile(values, 0.95).toFixed(1)),
    max: Number(values[values.length - 1].toFixed(1)),
    last: Number(samples[samples.length - 1].cost.toFixed(1)),
  };
}

/** 记录某只股票的行情消息到达时刻（同一轮未渲染完时不覆盖更早的时间戳） */
export function noteQuoteArrival(code: string, at: number = now()): void {
  if (!code) return;
  const existing = pending.get(code);
  if (existing == null || at < existing) pending.set(code, at);
}

/** 记录卡片已完成一次绘制；没有待结算的到达时间时直接忽略 */
export function noteQuoteRendered(code: string): number | null {
  const arrival = pending.get(code);
  if (arrival == null) return null;
  pending.delete(code);
  const cost = now() - arrival;
  if (!Number.isFinite(cost) || cost < 0) return null;
  samples.push({ cost, at: now() });
  prune(now());
  publish();
  return cost;
}

/** 仅供测试使用 */
export function resetRenderLatency(): void {
  samples.length = 0;
  pending.clear();
}

type Listener = (stats: RenderLatencyStats) => void;
const listeners = new Set<Listener>();

export function subscribeRenderLatency(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function publish() {
  const stats = getRenderLatencyStats();
  if (typeof window !== 'undefined') {
    (window as unknown as Record<string, unknown>).__DSA_MONITOR_PERF__ = stats;
  }
  listeners.forEach((listener) => {
    try {
      listener(stats);
    } catch {
      // 单个订阅者异常不影响埋点本身
    }
  });
}
