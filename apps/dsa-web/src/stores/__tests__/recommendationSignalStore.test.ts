import { describe, expect, it } from 'vitest';
import {
  isSignalsWaitActive,
  setSignalsWaitActive,
  summarizeDailyPicks,
  useRecommendationSignalStore,
} from '../recommendationSignalStore';

describe('summarizeDailyPicks', () => {
  it('妖股 + 稳涨 + 红利 三轨合计，不是只看妖股/稳涨', () => {
    expect(
      summarizeDailyPicks({
        yaogu: [{ code: '000001', name: '平安银行', score: 88 }],
        steady: [{ code: '600000', name: '浦发银行', score: 72 }],
        dividend: [{ code: '000538', name: '云南白药', score: 71.2 }],
      }),
    ).toEqual({ total: 3, topPick: { code: '000001', name: '平安银行' } });
  });

  it('妖股/稳涨为空、只有红利股时仍如实计数（2026-10-07 实测那轮就是这种数据）', () => {
    expect(
      summarizeDailyPicks({
        yaogu: [],
        steady: [],
        dividend: [
          { code: '000538', name: '云南白药', score: 71.2 },
          { code: '688459', name: '哈铁科技', score: 79.7 },
        ],
      }),
    ).toEqual({ total: 2, topPick: { code: '688459', name: '哈铁科技' } });
  });

  it('三轨确实都为空时给 0 条，而不是当作没取到数', () => {
    expect(summarizeDailyPicks({ yaogu: [], steady: [], dividend: [] })).toEqual({
      total: 0,
      topPick: null,
    });
  });

  it('字段缺失按空处理，不抛错', () => {
    expect(summarizeDailyPicks({})).toEqual({ total: 0, topPick: null });
    expect(summarizeDailyPicks({ dividend: [{ code: '000538' }] })).toEqual({
      total: 1,
      topPick: { code: '000538', name: undefined },
    });
  });

  it('拿不到响应体时返回 null，让卡片显示占位而不是 0 条', () => {
    expect(summarizeDailyPicks(null)).toBeNull();
    expect(summarizeDailyPicks(undefined)).toBeNull();
  });
});

describe('等待扫描完成的轮询标志', () => {
  it('是模块级状态，任何组件都能读到同一个值（首页重挂载后仍能继续等）', () => {
    expect(isSignalsWaitActive()).toBe(false);
    setSignalsWaitActive(true);
    expect(isSignalsWaitActive()).toBe(true);
    setSignalsWaitActive(false);
    expect(isSignalsWaitActive()).toBe(false);
  });

  it('取数中的状态放在 store 里，重挂载的新实例也能看到', () => {
    expect(useRecommendationSignalStore.getState().dailySignalsLoading).toBe(false);
    useRecommendationSignalStore.getState().setDailySignalsLoading(true);
    expect(useRecommendationSignalStore.getState().dailySignalsLoading).toBe(true);
    useRecommendationSignalStore.getState().setDailySignalsLoading(false);
    expect(useRecommendationSignalStore.getState().dailySignalsLoading).toBe(false);
  });
});
