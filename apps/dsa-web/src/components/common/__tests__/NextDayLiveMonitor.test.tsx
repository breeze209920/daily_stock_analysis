/**
 * 「实时动态」行用例：固定预测 vs 实时动态的口径区分、偏差对照、风险提示与降级态。
 */
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { NextDayLiveMonitor } from '../NextDayLiveMonitor';
import type { JiayiLiveMonitorItem } from '../../../api/jiayiScore';

const { liveMock, klineMock } = vi.hoisted(() => ({ liveMock: vi.fn(), klineMock: vi.fn() }));

vi.mock('../../../api/jiayiScore', () => ({
  jiayiScoreApi: { getLiveMonitor: liveMock },
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getMultiPeriodKLine: klineMock },
}));

const monitor = (over: Partial<JiayiLiveMonitorItem['monitor']> = {},
                 dynamicOver: Partial<JiayiLiveMonitorItem['monitor']['dynamic']> = {},
                 compareOver: Partial<JiayiLiveMonitorItem['monitor']['compare']> = {}) => ({
  predictionStatus: 'ok' as const,
  predictionTargetDate: '2026-10-16',
  liveAvailable: true,
  session: 'intraday',
  isTrading: true,
  dynamic: {
    open: 7.45, high: 7.58, low: 7.41, last: 7.50, prevClose: 7.53, changePct: -0.4,
    vwap: 7.50, sessionProgress: 0.6, closeEstimate: 7.50,
    closeEstimateMethod: 'vwap_to_last',
    closeEstimateNote: '盘中预估：以当日均价为锚，随时间推进切换到最新价（当前进度 60%）',
    tradeDate: '2026-10-16', updatedAt: '2026-10-16T10:30:05+08:00',
    staleSeconds: 3, dataSource: 'eastmoney', ...dynamicOver,
  },
  todayBias: {
    label: 'flat' as const, changePct: -0.4, strength: 'weak' as const,
    basis: 'vwap_to_last', note: null, ...(over.todayBias ?? {}),
  },
  compare: {
    comparable: true, highPct: -0.79, lowPct: 1.51, lastPct: -0.66,
    rangePositionPct: 58.8, breached: null, bandCovered: true, ...compareOver,
  },
  warnings: [] as JiayiLiveMonitorItem['monitor']['warnings'],
  ...over,
});

const item = (
  over: Partial<JiayiLiveMonitorItem['monitor']> = {},
  code = '600664',
): JiayiLiveMonitorItem => ({
  stockCode: code,
  stockName: '哈药股份',
  prediction: { open: 7.43, high: 7.64, low: 7.30, close: 7.55 },
  predictionTradeDate: '2026-10-15',
  monitor: monitor(over),
});

describe('NextDayLiveMonitor', () => {
  beforeEach(() => {
    liveMock.mockReset();
    klineMock.mockReset();
    klineMock.mockResolvedValue({ periods: [] });
  });

  it('未提供标的代码时不渲染（旧布局不受影响）', () => {
    const { container } = render(<NextDayLiveMonitor />);
    expect(container).toBeEmptyDOMElement();
    expect(liveMock).not.toHaveBeenCalled();
  });

  it('盘中展示动态高/低/最新，并给出与固定预测的偏差', async () => {
    liveMock.mockResolvedValue({ items: [item({}, '600001')], missing: [], fetchedAt: '2026-10-16T10:30:05+08:00' });

    render(<NextDayLiveMonitor stockCode="600001" />);

    await waitFor(() => expect(screen.getByTestId('next-day-live-high')).toBeInTheDocument());
    expect(screen.getByText('实时动态')).toBeInTheDocument();
    expect(screen.getByTestId('next-day-live-high')).toHaveTextContent('7.58');
    expect(screen.getByTestId('next-day-live-low')).toHaveTextContent('7.41');
    expect(screen.getByTestId('next-day-live-last')).toHaveTextContent('7.50');
    // 醒目对照：固定预测值直接写在动态值下面（可比值追加偏差）
    expect(screen.getByTestId('next-day-live-high-ref')).toHaveTextContent('预测最高 7.64');
    expect(screen.getByTestId('next-day-live-high-ref')).toHaveTextContent('-0.79%');
    expect(screen.getByTestId('next-day-live-last-ref')).toHaveTextContent('预测收盘 7.55');
    expect(screen.getByTestId('next-day-live-last-ref')).toHaveTextContent('-0.66%');
    // 区间位置条
    expect(screen.getByTestId('next-day-live-range-bar')).toHaveTextContent('59%');
    // 口径提示：实时值不是重新预测
    expect(screen.getByText(/实时值＝当前交易日实际走势/)).toBeInTheDocument();
    expect(screen.queryByTestId('next-day-live-warning-broke_predicted_low')).not.toBeInTheDocument();
  });

  it('实时最低跌破预测最低时给 danger 提示（区间失效）', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          compare: {
            comparable: true, highPct: -0.79, lowPct: 1.23, lastPct: -0.66,
            rangePositionPct: null, breached: 'below', bandCovered: false,
          },
          warnings: [{
            level: 'danger', code: 'broke_predicted_low',
            text: '实际最低 7.21 已跌破预测最低 7.30，预测下限失效，注意下行风险',
          }],
        },
        '600002',
      )],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600002" />);

    const warning = await screen.findByTestId('next-day-live-warning-broke_predicted_low');
    expect(warning).toHaveTextContent('已跌破预测最低');
    expect(warning.className).toContain('danger');
  });

  it('已收盘时标注时段，不显示「盘中」', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          session: 'postmarket',
          isTrading: false,
          warnings: [{ level: 'info', code: 'session_closed', text: '当前非交易时段（postmarket），动态值为最近一次行情' }],
        },
        '600003',
      )],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600003" />);

    expect(await screen.findByTestId('next-day-live-session')).toHaveTextContent('已收盘');
    expect(screen.getByTestId('next-day-live-warning-session_closed')).toHaveTextContent('最近一次行情');
  });

  it('不同交易日时不给偏差数值，并提示口径不同（避免拿明天预测比今天实时）', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          compare: {
            comparable: false, highPct: null, lowPct: null, lastPct: null,
            rangePositionPct: null, breached: null, bandCovered: null,
          },
          warnings: [{
            level: 'info', code: 'different_session',
            text: '固定预测目标日为 2026-10-17，实时动态属于 2026-10-16，两者不可直接比对',
          }],
        },
        '600004',
      )],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600004" />);

    await screen.findByTestId('next-day-live-high');
    // 不可比时不追加偏差（只留固定预测值本身）
    expect(screen.getByTestId('next-day-live-high-ref')).toHaveTextContent('预测最高 7.64');
    expect(screen.getByTestId('next-day-live-high-ref')).not.toHaveTextContent('%');
    expect(screen.getByTestId('next-day-live-warning-different_session')).toBeInTheDocument();
  });

  it('实时行情不可用时给降级文案，不影响固定预测展示', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          liveAvailable: false,
          dynamic: {
          open: null, high: null, low: null, last: null, prevClose: null, changePct: null,
          vwap: null, sessionProgress: null, closeEstimate: null,
          closeEstimateMethod: null, closeEstimateNote: null,
          tradeDate: null, updatedAt: null, staleSeconds: null, dataSource: null,
          },
          warnings: [{ level: 'info', code: 'live_unavailable', text: '实时行情暂不可用，动态值将在行情恢复后自动刷新（固定预测不受影响）' }],
        },
        '600005',
      )],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600005" />);

    expect(await screen.findByTestId('next-day-live-warning-live_unavailable')).toBeInTheDocument();
  });

  it('接口报错时展示可解释文案而不是空白', async () => {
    liveMock.mockRejectedValue(new Error('boom'));

    render(<NextDayLiveMonitor stockCode="600006" />);

    expect(await screen.findByText(/实时行情获取失败/)).toBeInTheDocument();
  });

  it('有分时数据时画出走势曲线，并把固定预测区间标成参考线', async () => {
    klineMock.mockResolvedValue({
      periods: [{
        period: '1min',
        bars: [
          { date: '2026-10-16 09:31', close: 7.45 },
          { date: '2026-10-16 09:32', close: 7.52 },
          { date: '2026-10-16 09:33', close: 7.48 },
          { date: '2026-10-15 15:00', close: 7.40 },   // 上一交易日：必须被剔除
        ],
      }],
    });
    liveMock.mockResolvedValue({ items: [item({}, '600007')], missing: [], fetchedAt: null });

    render(<NextDayLiveMonitor stockCode="600007" />);

    const chart = await screen.findByTestId('intraday-band-chart');
    // 曲线只取最新交易日：3 个点
    const path = screen.getByTestId('intraday-path');
    expect(path.getAttribute('points')?.split(' ')).toHaveLength(3);
    // 固定预测区间作为上下参考线，并在标签里给出数值
    expect(screen.getByTestId('intraday-band-high')).toBeInTheDocument();
    expect(screen.getByTestId('intraday-band-low')).toBeInTheDocument();
    expect(chart.textContent).toContain('固定预测区间');
    expect(chart.textContent).toContain('7.30');
    expect(chart.textContent).toContain('7.64');
    // 实时走势标签带交易日
    expect(chart.textContent).toContain('实时走势');
  });

  it('分时数据不足（<2 点）时给占位而不是空白', async () => {
    klineMock.mockResolvedValue({
      periods: [{ period: '1min', bars: [{ date: '2026-10-16 09:31', close: 7.45 }] }],
    });
    liveMock.mockResolvedValue({ items: [item({}, '600008')], missing: [], fetchedAt: null });

    render(<NextDayLiveMonitor stockCode="600008" />);

    expect(await screen.findByTestId('intraday-band-chart-empty')).toHaveTextContent('暂无分时数据');
  });

  it('今日预估横幅醒目给出涨跌方向与幅度，并附预估收盘口径', async () => {
    liveMock.mockResolvedValue({
      items: [item({ todayBias: {
        label: 'down', changePct: -1.24, strength: 'strong',
        basis: 'vwap_to_last', note: '盘中预估：以当日均价为锚…',
      } }, '600009')],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600009" />);

    const banner = await screen.findByTestId('next-day-today-bias');
    expect(banner).toHaveAttribute('data-bias', 'down');
    expect(banner.textContent).toContain('预估下跌');
    expect(banner.textContent).toContain('-1.24%');
    expect(banner.textContent).toContain('预估收盘');
    expect(banner.textContent).toContain('强');
    expect(banner.textContent).toContain('预估口径');
  });

  it('动态开盘与固定预测开盘并列展示（固定值写在动态值下方）', async () => {
    liveMock.mockResolvedValue({ items: [item({}, '600010')], missing: [], fetchedAt: null });

    render(<NextDayLiveMonitor stockCode="600010" />);

    expect(await screen.findByTestId('next-day-live-open')).toHaveTextContent('7.45');
    expect(screen.getByTestId('next-day-live-open-ref')).toHaveTextContent('预测开盘 7.43');
  });
});
