import { describe, expect, it, beforeEach } from 'vitest';
import {
  getRenderLatencyStats,
  noteQuoteArrival,
  noteQuoteRendered,
  resetRenderLatency,
} from '../renderLatency';

describe('renderLatency', () => {
  beforeEach(() => {
    resetRenderLatency();
  });

  it('measures the interval between arrival and render', () => {
    // 到达时刻必须相对当前时钟取值：写死绝对值会在刚启动的测试进程里
    // 出现 now() < 到达时刻，被实现按“负耗时”丢弃而随机失败。
    const base = performance.now();
    noteQuoteArrival('600000', base - 5);
    const cost = noteQuoteRendered('600000');
    expect(cost).not.toBeNull();
    expect(cost as number).toBeGreaterThanOrEqual(0);

    const stats = getRenderLatencyStats();
    expect(stats.count).toBe(1);
    expect(stats.p50).toBeGreaterThanOrEqual(0);
    expect(stats.max).toBeGreaterThanOrEqual(stats.p50);
  });

  it('ignores renders without a matching arrival', () => {
    expect(noteQuoteRendered('600000')).toBeNull();
    expect(getRenderLatencyStats().count).toBe(0);
  });

  it('keeps the earliest arrival time for one code', () => {
    const base = performance.now();
    noteQuoteArrival('600000', base - 10);
    noteQuoteArrival('600000', base - 30);
    noteQuoteArrival('600000', base + 20);
    const cost = noteQuoteRendered('600000');
    expect(cost).not.toBeNull();
    // 以最早到达时间结算（now() >= base，故耗时至少为 30ms）
    expect(cost as number).toBeGreaterThanOrEqual(30);
    expect(getRenderLatencyStats().count).toBe(1);
  });
});
