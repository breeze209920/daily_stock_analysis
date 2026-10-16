/**
 * 分钟级动态预测面板用例：数据行 / 信号 / 未启用提示 / 空池 / 失败态 / 不可见时不请求。
 */
import { render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { IntradayWatchPayload } from '../../../api/intraday';
import { IntradayWatchPanel } from '../IntradayWatchPanel';

const { watchMock } = vi.hoisted(() => ({ watchMock: vi.fn() }));

vi.mock('../../../api/intraday', () => ({
  intradayApi: { getWatch: watchMock, getSignals: vi.fn() },
}));

const payload = (over: Partial<IntradayWatchPayload> = {}): IntradayWatchPayload => ({
  snapshot: {
    generatedAt: '2026-10-16T10:30:00+08:00',
    market: {
      regime: { regime: 'range', label: '区间震荡', score: 0 },
      sentiment: { level: 'neutral', label: '中性', advanceRatio: 0.48, block: false },
    },
    stocks: [
      {
        code: '600519', name: '贵州茅台', price: 1500.5, score: 82.4, bias: '看涨',
        action: 'strong_buy', probabilityUp: 0.71, volRatio: 1.9,
        stopLoss: 1478.2, targetPrice: 1523.0, rrRatio: 1.8,
        source: 'engine_cycle', observedAt: '2026-10-16T10:29:30+08:00',
        entry: { envFloor: 70, volFloor: 1.2, eligible: true, positionPct: 60, notes: ['市场情绪中性'] },
      },
      {
        code: '300750', name: '宁德时代', price: 200.1, score: 46.0, bias: '看跌',
        action: 'hold', probabilityUp: 0.42, volRatio: 0.8,
        source: 'engine_cycle',
        entry: { envFloor: 70, volFloor: 1.2, eligible: false, positionPct: null, notes: [] },
        holding: true,
      },
    ],
    cache: { hit: true, ageSeconds: 4, ttlSeconds: 15 },
    session: 'morning',
    inSession: true,
  },
  status: {
    enabled: true, inSession: true, session: 'morning', pollIntervalSeconds: 60,
    klineInterval: '1m', snapshotTtlSeconds: 15, observationTtlSeconds: 180,
    observedStocks: 2, cycles: 7, lastRunAt: '2026-10-16T10:29:30+08:00',
    lastDurationMs: 4200, lastWatched: 2, lastSignals: 1, lastError: null,
    lastErrorAt: null, skippedOutsideSession: 3,
  },
  watchCount: 2,
  signals: [
    {
      id: 11, code: '600519', name: '贵州茅台', signalType: 'entry_buy', action: 'strong_buy',
      score: 82.4, currentPrice: 1500.5, entryLow: 1500.5, entryHigh: 1505.0,
      stopLoss: 1478.2, targetPrice: 1523.0, reason: '引擎strong_buy(分82.4/看涨≥70，RR=1.80)',
      session: 'morning', tradeDate: '2026-10-16', createdAt: '2026-10-16T10:29:30+08:00',
    },
  ],
  ...over,
});

describe('IntradayWatchPanel', () => {
  /**
   * 每条用例一份新的 SWR 缓存：面板按固定 key 取数，
   * 否则上一条用例的数据会被当成新鲜缓存复用，断言到的是上一条的 DOM。
   */
  const renderPanel = (props: { visible?: boolean } = {}) => render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <IntradayWatchPanel {...props} />
    </SWRConfig>,
  );

  beforeEach(() => {
    watchMock.mockReset();
  });

  it('展示市场环境、个股分钟级预测与今日执行信号', async () => {
    watchMock.mockResolvedValue(payload());

    renderPanel();

    expect(await screen.findByTestId('intraday-row-600519')).toBeInTheDocument();
    // 市场 chip：环境 + 情绪（口径来自后端，不在前端复算）
    expect(screen.getByText(/区间震荡/)).toBeInTheDocument();
    expect(screen.getByText(/情绪 中性/)).toBeInTheDocument();
    // 个股行：评分/动作/止损/目标/入场资格
    const row = screen.getByTestId('intraday-row-600519');
    expect(row).toHaveTextContent('82.4');
    expect(row).toHaveTextContent('强买');
    expect(row).toHaveTextContent('1478.200');
    expect(row).toHaveTextContent('1523.000');
    expect(row).toHaveTextContent('可入场 · 60%');
    // 持仓未达门槛的行如实标注，不冒充入场
    expect(screen.getByTestId('intraday-row-300750')).toHaveTextContent('持仓监控');
    // 今日信号
    expect(screen.getByTestId('intraday-signal-entry_buy')).toHaveTextContent('入场买入');
    // 引擎圈复用标注
    expect(screen.getByText(/复用刚算过的一份/)).toBeInTheDocument();
  });

  it('未启用时给出可执行的提示（面板仍可查看预测）', async () => {
    watchMock.mockResolvedValue(payload({
      status: { ...payload().status, enabled: false },
    }));

    renderPanel();

    const notice = await screen.findByTestId('intraday-disabled');
    expect(notice).toHaveTextContent('INTRADAY_EXECUTION_ENABLED=true');
    expect(screen.getByTestId('intraday-row-600519')).toBeInTheDocument();
  });

  it('盯盘池为空时给出池子来源说明', async () => {
    const empty = payload();
    watchMock.mockResolvedValue({
      ...empty,
      snapshot: { ...empty.snapshot, stocks: [] },
      watchCount: 0,
      signals: [],
    });

    renderPanel();

    expect(await screen.findByText('盯盘池为空')).toBeInTheDocument();
    expect(screen.getByText(/INTRADAY_WATCH_CODES/)).toBeInTheDocument();
  });

  it('取数失败时局部降级为可重试的错误态', async () => {
    watchMock.mockRejectedValue(new Error('network down'));

    renderPanel();

    expect(await screen.findByText('分钟级预测获取失败')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument();
  });

  it('面板不可见时不请求（中控台按 TAB 替换显示）', async () => {
    watchMock.mockResolvedValue(payload());

    renderPanel({ visible: false });

    await waitFor(() => expect(watchMock).not.toHaveBeenCalled());
  });
});
