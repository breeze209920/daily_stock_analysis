/**
 * 「9:25 盘面重判」区块用例：先验失准门控标签、四价与证据层渲染、缺省隐藏。
 */
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { NextDayLiveMonitor } from '../NextDayLiveMonitor';
import type { JiayiLiveMonitorItem, JiayiRejudge } from '../../../api/jiayiScore';

const { liveMock, klineMock, assistMock } = vi.hoisted(() => ({
  liveMock: vi.fn(), klineMock: vi.fn(), assistMock: vi.fn(),
}));

vi.mock('../../../api/jiayiScore', () => ({
  jiayiScoreApi: { getLiveMonitor: liveMock, getDecisionAssist: assistMock },
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getMultiPeriodKLine: klineMock },
}));

const rejudge: JiayiRejudge = {
  available: true,
  version: 'rejudge-v1',
  checkpoint: '9:25',
  method: 'rejudge_v1',
  progress: 0,
  openRealized: true,
  open: 50.15,
  high: 51.62,
  low: 49.24,
  close: 50.72,
  prevClose: 49.35,
  gapPct: 1.62,
  expectedAmplitudePct: 2.8,
  gate: { status: 'failed', weight: 0, gapErrPct: 3.72, reasons: ['开盘偏差 3.72% ≥ 2.0%'] },
  prior: { used: false, weight: 0, predOpen: 48.35, predHigh: 50.29, predLow: 47.96 },
  archetype: { key: 'high_open_range', label: '高开震荡' },
  closeRangeP80: [49.55, 51.9],
  confidence: 0.52,
  dataQuality: { auction: 'proxy', quoteFresh: true },
  evidence: [
    { key: 'auction', label: '集合竞价', level: '代理', value: '买盘比 55% · 形态 常规均衡竞价' },
    { key: 'accumulation', label: '主力吸筹', level: '真实', value: '区间 36.34–41.10 · 已上破' },
    { key: 'prior', label: '固定预测先验', level: '真实', value: '先验失准：开盘偏差 3.72%' },
  ],
};

const buildItem = (rejudgeOver?: JiayiRejudge | null): JiayiLiveMonitorItem => ({
  stockCode: '688112',
  stockName: '鼎阳科技',
  prediction: { open: 48.35, high: 50.29, low: 47.96, close: 49.28 },
  predictionTradeDate: '2026-12-29',
  monitor: {
    predictionStatus: 'ok',
    predictionTargetDate: '2026-12-29',
    liveAvailable: true,
    session: 'intraday',
    isTrading: true,
    dynamic: {
      open: 50.15, high: 50.8, low: 49.9, last: 50.6, prevClose: 49.35, changePct: 2.53,
      vwap: 50.3, sessionProgress: 0.1, closeEstimate: 50.4,
      closeEstimateMethod: 'vwap_to_last', closeEstimateNote: null,
      tradeDate: '2026-12-29', updatedAt: '2026-12-29T09:40:00+08:00',
      staleSeconds: 2, dataSource: 'eastmoney',
    },
    todayBias: { label: 'up', changePct: 2.1, strength: 'strong', basis: 'vwap_to_last', note: null },
    compare: {
      comparable: true, openPct: 3.72, highPct: 1.01, lowPct: 4.04, lastPct: 2.68,
      rangePositionPct: 113, breached: 'above', bandCovered: false,
    },
    dynamicForecast: {
      open: 50.15, high: 51.62, low: 49.24, close: 50.72,
      remainingExtent: 0.6, amplitude: 2.38, amplitudeSource: 'rejudge',
      progress: 0.1, method: 'rejudge_v1', closed: false,
      caliber: { open: '集合竞价结果（已实现）', high: '重判', low: '重判', close: '重判' },
    },
    dynamicCompare: { openPct: 3.72, highPct: 2.64, lowPct: 2.67, closePct: 2.92, comparable: true },
    rejudge: rejudgeOver === undefined ? rejudge : rejudgeOver,
    warnings: [],
  },
});

describe('NextDayLiveMonitor · 9:25 盘面重判', () => {
  beforeEach(() => {
    liveMock.mockReset();
    klineMock.mockReset();
    assistMock.mockReset();
    klineMock.mockResolvedValue({ periods: [] });
    assistMock.mockResolvedValue({ available: false, reason: '测试未配置决策辅助' });
  });

  it('展示重判四价、先验失准门控与证据层', async () => {
    liveMock.mockResolvedValue({ items: [buildItem()], missing: [], fetchedAt: null });
    render(<NextDayLiveMonitor stockCode="688112" />);

    const block = await screen.findByTestId('next-day-live-rejudge');
    expect(block).toBeInTheDocument();
    expect(screen.getByTestId('next-day-live-rejudge-gate')).toHaveTextContent('先验失准·仅对照');
    expect(screen.getByTestId('next-day-live-rejudge-gate')).toHaveTextContent('开盘偏差 3.72%');
    expect(screen.getByTestId('next-day-live-rejudge-open')).toHaveTextContent('50.15');
    expect(screen.getByTestId('next-day-live-rejudge-close')).toHaveTextContent('50.72');
    expect(screen.getByTestId('next-day-live-rejudge-close')).toHaveTextContent('80% 区间');
    const evidence = screen.getByTestId('next-day-live-rejudge-evidence');
    expect(evidence).toHaveTextContent('集合竞价');
    expect(evidence).toHaveTextContent('代理');
    expect(evidence).toHaveTextContent('主力吸筹');
    expect(block).toHaveTextContent('置信度 52%');
  });

  it('后端未返回重判段时整块隐藏，旧布局不变', async () => {
    liveMock.mockResolvedValue({ items: [buildItem(null)], missing: [], fetchedAt: null });
    render(<NextDayLiveMonitor stockCode="688112" />);

    await screen.findByTestId('next-day-live-monitor');
    // SWR 可能先回放上一用例的缓存再重新验证，故用 waitFor 等待本次响应生效
    await waitFor(() => {
      expect(screen.queryByTestId('next-day-live-rejudge')).not.toBeInTheDocument();
    });
  });
});
