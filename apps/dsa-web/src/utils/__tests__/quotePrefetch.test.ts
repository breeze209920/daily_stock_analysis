/**
 * 搜索结果预热「马上要看的票」的节流/去重契约。
 *
 * 背景（2026-10-16 线上实测）：池优先秒回的命中率取决于「这只票最近有没有被取过数」，
 * 把窗口从 60s 放宽到 30 分钟只从 50% 提到 51%，所以真正的杠杆是预热即将点开的票。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { prefetchQuotes, resetQuotePrefetchState } from '../quotePrefetch';

const { batchMock } = vi.hoisted(() => ({ batchMock: vi.fn() }));

vi.mock('../../api/kline', () => ({
  klineApi: { getRealtimeQuotesBatch: batchMock },
}));

describe('prefetchQuotes', () => {
  beforeEach(() => {
    batchMock.mockReset();
    batchMock.mockResolvedValue({ items: [], total: 0, fetchedAt: '' });
    resetQuotePrefetchState();
  });

  it('预热一只票：调用批量行情接口（silent，失败也不抛）', () => {
    expect(prefetchQuotes(['600519'])).toBe(true);
    expect(batchMock).toHaveBeenCalledWith(['600519']);
  });

  it('同码在节流窗口内不重复请求，窗口过后再请求', async () => {
    prefetchQuotes(['600519'], { now: 1_000 });
    await new Promise((resolve) => setTimeout(resolve, 0));   // 等在途标记落地（真实场景是毫秒级）
    expect(prefetchQuotes(['600519'], { now: 5_000 })).toBe(false);
    expect(batchMock).toHaveBeenCalledTimes(1);

    expect(prefetchQuotes(['600519'], { now: 40_000 })).toBe(true);
    expect(batchMock).toHaveBeenCalledTimes(2);
  });

  it('在途去重：同一码并发预取只发一次', () => {
    prefetchQuotes(['600519']);
    prefetchQuotes(['600519']);
    expect(batchMock).toHaveBeenCalledTimes(1);
  });

  it('空/异常代码忽略，不产生请求', () => {
    expect(prefetchQuotes([null, undefined, '  '])).toBe(false);
    expect(batchMock).not.toHaveBeenCalled();
  });

  it('代码规范化：小写/带空格也能去重', () => {
    prefetchQuotes([' 600519 '], { now: 1_000 });
    expect(prefetchQuotes(['600519'], { now: 2_000 })).toBe(false);
    expect(batchMock).toHaveBeenCalledWith(['600519']);
  });
});
