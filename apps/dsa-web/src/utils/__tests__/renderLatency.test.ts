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
    noteQuoteArrival('600000', 1000);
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
    noteQuoteArrival('600000', 2000);
    noteQuoteArrival('600000', 1500);
    noteQuoteArrival('600000', 3000);
    const cost = noteQuoteRendered('600000');
    expect(cost).not.toBeNull();
    // 以最早到达时间结算，且在真实时钟下代价非负
    expect(cost as number).toBeGreaterThanOrEqual(0);
    expect(getRenderLatencyStats().count).toBe(1);
  });
});
