import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  clearSpiderSummaryCache,
  SpiderCrawlSummary,
} from '../SpiderCrawlSummary';

vi.mock('../../../api', () => ({
  default: { get: vi.fn() },
}));

import apiClient from '../../../api';

const getMock = vi.mocked(apiClient.get);

const analysis = {
  stock: {
    code: '600623',
    name: '华谊集团',
    quote: { price: 8.14, prevClose: 8.31, high: 8.33, low: 8.1 },
  },
  periods: {
    '1d': {
      indicators: {
        atr: 0.2,
        rsi: { value: 39.36 },
        macd: { status: 'dead_cross', hist: -0.03 },
      },
      bars: [
        { close: 8.31, high: 8.38, low: 8.24 },
        { close: 8.14, high: 8.33, low: 8.1 },
      ],
    },
  },
  reasoning: {
    summary: '日线均线交错，趋势处于方向选择阶段。',
    trendText: '区间观察',
    flowText: '逐笔主动卖盘占优',
    nearestSupport: { price: 7.79 },
    nearestResistance: { price: 8.58 },
  },
  score: { value: 43, label: '区间观察' },
  quality: { score: 95 },
};

describe('SpiderCrawlSummary', () => {
  beforeEach(() => {
    clearSpiderSummaryCache();
    getMock.mockReset();
    getMock.mockResolvedValue({ data: { data: analysis } });
  });

  afterEach(() => {
    cleanup();
    clearSpiderSummaryCache();
  });

  it('restores the last full-page result immediately after remount', async () => {
    const first = render(<SpiderCrawlSummary stockCode="600623" />);
    expect(await screen.findByText('华谊集团 · 区间观察')).toBeInTheDocument();
    first.unmount();

    render(<SpiderCrawlSummary stockCode="600623" />);

    expect(screen.getByText('华谊集团 · 区间观察')).toBeInTheDocument();
    expect(screen.getByText(/支撑 7.79/)).toBeInTheDocument();
    await waitFor(() => expect(getMock).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByText('华谊集团 · 区间观察')).toBeInTheDocument());
  });

  it('requests the full-page analysis through the unified api client', async () => {
    render(<SpiderCrawlSummary stockCode="600623" />);

    await waitFor(() => expect(getMock).toHaveBeenCalled());
    expect(getMock).toHaveBeenCalledWith(
      '/orbit/api/analysis/600623',
      expect.objectContaining({ headers: { Accept: 'application/json' } }),
    );
  });

  it('offers an explicit close action for the persistent result', async () => {
    const onClose = vi.fn();
    render(<SpiderCrawlSummary stockCode="600623" onClose={onClose} />);

    await waitFor(() => expect(screen.getByLabelText('关闭全页总结')).toBeInTheDocument());
    fireEvent.click(screen.getByLabelText('关闭全页总结'));

    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
