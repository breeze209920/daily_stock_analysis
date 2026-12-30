/**
 * 「实时动态」行用例：固定预测 vs 实时动态的口径区分、偏差对照、风险提示与降级态。
 */
import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { NextDayLiveMonitor, liveRefreshIntervalFor } from '../NextDayLiveMonitor';
import type { JiayiLiveMonitorItem } from '../../../api/jiayiScore';

const { liveMock, klineMock, assistMock } = vi.hoisted(() => ({
  liveMock: vi.fn(), klineMock: vi.fn(), assistMock: vi.fn(),
}));

vi.mock('../../../api/jiayiScore', () => ({
  jiayiScoreApi: { getLiveMonitor: liveMock, getDecisionAssist: assistMock },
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
    comparable: true, openPct: 0.27, highPct: -0.79, lowPct: 1.51, lastPct: -0.66,
    rangePositionPct: 58.8, breached: null, bandCovered: true, ...compareOver,
  },
  // 当日四价的**实时预测**（随行情刷新）：与固定预测 7.43/7.64/7.30/7.55 是两份不同的数
  dynamicForecast: {
    open: 7.45, high: 7.62, low: 7.35, close: 7.48,
    remainingExtent: 0.17, progress: 0.6, method: 'remaining_vol', closed: false,
    caliber: {
      open: '集合竞价结果（已确定）',
      high: '随行情刷新的当日预测（现价＋剩余波动，取固定预测上限）',
      low: '随行情刷新的当日预测（现价−剩余波动，取固定预测下限）',
      close: '动态预估收盘（当日均价→最新价加权）',
    },
  },
  dynamicCompare: {
    openPct: 0.27, highPct: -0.26, lowPct: 0.68, closePct: -0.93, comparable: true,
  },
  warnings: [] as JiayiLiveMonitorItem['monitor']['warnings'],
  ...over,
});

const item = (
  over: Partial<JiayiLiveMonitorItem['monitor']> = {},
  code = '600664',
  dynamicOver: Partial<JiayiLiveMonitorItem['monitor']['dynamic']> = {},
): JiayiLiveMonitorItem => ({
  stockCode: code,
  stockName: '哈药股份',
  prediction: { open: 7.43, high: 7.64, low: 7.30, close: 7.55 },
  predictionTradeDate: '2026-10-15',
  monitor: monitor(over, dynamicOver),
});

describe('NextDayLiveMonitor', () => {
  beforeEach(() => {
    liveMock.mockReset();
    klineMock.mockReset();
    assistMock.mockReset();
    klineMock.mockResolvedValue({ periods: [] });
    // 决策辅助默认返回不可用：让既有「实时动态」用例聚焦原逻辑，不受新面板影响。
    assistMock.mockResolvedValue({ available: false, reason: '测试未配置决策辅助' });
  });

  it('未提供标的代码时不渲染（旧布局不受影响）', () => {
    const { container } = render(<NextDayLiveMonitor />);
    expect(container).toBeEmptyDOMElement();
    expect(liveMock).not.toHaveBeenCalled();
  });

  it('盘中自动刷新，已收盘后停止自动刷新，午休保留低频唤醒', () => {
    expect(liveRefreshIntervalFor({ isTrading: true, session: 'intraday' })).toBe(8000);
    expect(liveRefreshIntervalFor({ isTrading: false, session: 'postmarket' })).toBe(0);
    expect(liveRefreshIntervalFor({ isTrading: false, session: 'non_trading' })).toBe(0);
    expect(liveRefreshIntervalFor({ isTrading: false, session: 'lunch_break' })).toBe(60000);
  });

  it('异常涨跌幅 / 概率被安全钳制，方向以实际涨跌幅为准', async () => {
    liveMock.mockResolvedValue({
      items: [
        item({
          todayBias: {
            label: 'up',
            changePct: -2,
            strength: 'weak',
            basis: 'vwap_to_last',
            note: null,
            upProbability: 140,
            sigmaRemainingPct: Number.NaN,
          },
        }, '600664'),
      ],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600664" />);

    const banner = await screen.findByTestId('next-day-today-bias');
    // label 与 changePct 矛盾时以 changePct 为准，避免“写上涨却是绿字”
    expect(banner).toHaveAttribute('data-bias', 'down');
    expect(banner).toHaveTextContent('-2.00%');
    const probability = screen.getByTestId('next-day-today-bias-probability');
    expect(probability).toHaveTextContent('100%');
    expect(probability.textContent).not.toMatch(/NaN|Infinity/);
  });

  it('盘中行情滞后时给出延迟提示', async () => {
    liveMock.mockResolvedValue({
      items: [item({}, '600664', { staleSeconds: 300 })],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600664" />);

    await waitFor(() => expect(screen.getByTestId('next-day-live-stale')).toBeInTheDocument());
    expect(screen.getByTestId('next-day-live-stale')).toHaveTextContent('行情延迟 300s');
  });

  it('盘中展示动态高/低/最新，并给出与固定预测的偏差', async () => {
    liveMock.mockResolvedValue({ items: [item({}, '600001')], missing: [], fetchedAt: '2026-10-16T10:30:05+08:00' });

    render(<NextDayLiveMonitor stockCode="600001" />);

    await waitFor(() => expect(screen.getByTestId('next-day-live-high')).toBeInTheDocument());
    expect(screen.getByText('实时动态')).toBeInTheDocument();
    expect(screen.getByTestId('next-day-live-high')).toHaveTextContent('7.58');
    expect(screen.getByTestId('next-day-live-low')).toHaveTextContent('7.41');
    expect(screen.getByTestId('next-day-live-last')).toHaveTextContent('7.50');
    // 醒目对照：写在下方的「预测」是**随行情刷新的动态预测**（不是固定预测 7.64/7.55）
    expect(screen.getByTestId('next-day-live-high-ref')).toHaveTextContent('已实现最高');
    expect(screen.getByTestId('next-day-live-high-ref')).toHaveTextContent('-0.52%');
    expect(screen.getByTestId('next-day-live-last-ref')).toHaveTextContent('最新价');
    expect(screen.getByTestId('next-day-live-last-ref')).toHaveTextContent('+0.27%');
    // 开盘价是集合竞价结果、已确定：不与「自己」比偏差（避免无意义的 0.00%）
    expect(screen.getByTestId('next-day-live-open-ref')).toHaveTextContent('实时开盘');
    expect(screen.getByTestId('next-day-live-open-ref').textContent).not.toContain('%');
    // 区间位置条
    expect(screen.getByTestId('next-day-live-range-bar')).toHaveTextContent('59%');
    // 口径提示：实时值不是重新预测
    expect(screen.getByText(/实时值.*实际走势/)).toBeInTheDocument();
    expect(screen.queryByTestId('next-day-live-warning-broke_predicted_low')).not.toBeInTheDocument();
  });

  it('实时最低跌破预测最低时给 danger 提示（区间失效）', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          compare: {
            comparable: true, openPct: 0.27, highPct: -0.79, lowPct: 1.23, lastPct: -0.66,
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
    expect(screen.getByText('已收盘 · 当日最终值（不再刷新）')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '已收盘，停止刷新' })).toBeDisabled();
    expect(screen.getByTestId('next-day-live-four-price')).toHaveTextContent('已收盘终值');
    expect(screen.getByTestId('next-day-live-four-price')).not.toHaveTextContent('随行情刷新');
  });

  it('展示 MA/MACD/RSI/KDJ/BOLL、形态与情绪的技术校准结果', async () => {
    liveMock.mockResolvedValue({
      items: [item({
        technicalContext: {
          available: true,
          rangeRegime: '上升趋势',
          confidence: 72,
          signals: ['多头排列', 'MACD金叉', 'RSI 58', 'KDJ偏多', 'BOLL中轨上方', '小阳线', '情绪偏多'],
        },
      }, '600019')],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600019" />);

    const technical = await screen.findByTestId('next-day-live-technical-context');
    expect(technical).toHaveTextContent('技术校准');
    expect(technical).toHaveTextContent('上升趋势');
    expect(technical).toHaveTextContent('MA');
    expect(technical).toHaveTextContent('MACD');
    expect(technical).toHaveTextContent('RSI');
    expect(technical).toHaveTextContent('KDJ');
    expect(technical).toHaveTextContent('BOLL');
    expect(technical).toHaveTextContent('小阳线');
    expect(technical).toHaveTextContent('情绪偏多');
    expect(technical).toHaveTextContent('置信度 72%');
  });

  it('展示大盘、行业、技术、先验与盘中路径的五层全景校准', async () => {
    liveMock.mockResolvedValue({
      items: [item({
        forecastContext: {
          ensemble: {
            available: true,
            label: '偏多',
            regime: 'risk_on',
            score: 63,
            rawScore: 0.26,
            confidence: 68,
            coverage: 1,
            agreement: 0.72,
            dispersion: 0.28,
            weights: { prior: 0.24, technical: 0.21, industry: 0.18, market: 0.22, path: 0.15 },
            evidence: [
              { key: 'market', layer: '大盘环境', score: 0.52, weight: 0.22, contribution: 0.11, available: true, detail: '情绪偏强' },
              { key: 'industry', layer: '行业联动', score: -0.2, weight: 0.18, contribution: -0.036, available: true, detail: '社会服务 -0.81%' },
              { key: 'technical', layer: '个股技术', score: 0.34, weight: 0.21, contribution: 0.071, available: true, detail: 'MACD金叉' },
              { key: 'prior', layer: '固定预测先验', score: 0.12, weight: 0.24, contribution: 0.029, available: true, detail: 'Kronos 收盘 23.39' },
              { key: 'path', layer: '盘中路径', score: 0.4, weight: 0.15, contribution: 0.06, available: true, detail: 'VWAP上方' },
            ],
            dominantSignal: null,
            summary: '偏多 · 行业偏弱 · 技术偏多',
          },
        },
      }, '600021')],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600021" />);

    const context = await screen.findByTestId('next-day-live-forecast-context');
    expect(context).toHaveTextContent('全景校准');
    expect(context).toHaveTextContent('大盘环境 +0.52');
    expect(context).toHaveTextContent('行业联动 -0.20');
    expect(context).toHaveTextContent('个股技术 +0.34');
    expect(context).toHaveTextContent('固定预测先验 +0.12');
    expect(context).toHaveTextContent('盘中路径 +0.40');
    expect(context).toHaveTextContent('置信度 68%');
  });

  it('不同交易日时不给偏差数值，并提示口径不同（避免拿明天预测比今天实时）', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          compare: {
            comparable: false, openPct: null, highPct: null, lowPct: null, lastPct: null,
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
    // 不可比时不追加偏差（只留动态预测值本身）
    expect(screen.getByTestId('next-day-live-high-ref')).toHaveTextContent('已实现最高');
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

  it('预估涨跌补上「涨概率 + 预估区间」：只有一个点估计时读不出把握有多大', async () => {
    liveMock.mockResolvedValue({
      items: [item({ todayBias: {
        label: 'up', changePct: 0.85, strength: 'weak',
        basis: 'vwap_to_last', note: '盘中预估',
        upProbability: 0.61, sigmaRemainingPct: 0.5, closeBand: [8.3, 8.38],
        uncertaintyNote: '剩余时段波动 ±0.50%（随机游走口径，随进度收缩）',
      } }, '600099')],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600099" />);

    const probability = await screen.findByTestId('next-day-today-bias-probability');
    expect(probability.textContent).toContain('涨概率');
    expect(probability.textContent).toContain('61%');
    expect(probability.textContent).toContain('预估区间');
    expect(probability.textContent).toContain('8.30~8.38');
    expect(probability.textContent).toContain('±0.50%');
  });

  it('动态开盘下方是「预测开盘」且不与自己比偏差', async () => {
    liveMock.mockResolvedValue({ items: [item({}, '600010')], missing: [], fetchedAt: null });

    render(<NextDayLiveMonitor stockCode="600010" />);

    expect(await screen.findByTestId('next-day-live-open')).toHaveTextContent('7.45');
    // 预测开盘＝集合竞价结果（已确定），所以这一格不给偏差：
    // 固定预测那份在四价块底部统一一行对照（不再逐格平行摆放）。
    expect(screen.getByTestId('next-day-live-open-ref')).toHaveTextContent('实时开盘');
    expect(screen.getByTestId('next-day-live-open-ref').textContent).not.toContain('%');
    expect(screen.getByTestId('next-day-live-fixed-refs')).toHaveTextContent('开 7.43');
  });

  it('缺动态预测时不臆造 0.00%（回归：Number(null) 曾被折成 0）', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          compare: {
            comparable: true, openPct: null, highPct: null, lowPct: null, lastPct: null,
            rangePositionPct: null, breached: null, bandCovered: true,
          },
          // 动态预测缺一格：这一格既不该凭空出偏差、也不该把缺失折成 0.00
          dynamicForecast: {
            open: 7.45, high: 7.62, low: 7.35, close: null,
            remainingExtent: 0.17, progress: 0.6, method: 'remaining_vol', closed: false,
            caliber: { open: '集合竞价结果（已确定）', high: '随行情刷新的当日预测', low: '随行情刷新的当日预测', close: '动态预估收盘' },
          },
        },
        '600011',
      )],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600011" />);

    const openRef = await screen.findByTestId('next-day-live-open-ref');
    expect(openRef).toHaveTextContent('实时开盘');
    expect(openRef.textContent).not.toContain('%');
    const lastRef = screen.getByTestId('next-day-live-last-ref');
    // 动态预估收盘缺失：这一行只显示实时值、不给偏差（绝不拿 0.00% 顶替）
    expect(lastRef).not.toHaveTextContent('—');
    expect(lastRef.textContent).not.toContain('%');
  });

  it('动态值缺失时显示 -- 而不是 0.00', async () => {
    liveMock.mockResolvedValue({
      items: [item({}, '600012', { open: null, high: null, low: null, last: null })],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600012" />);

    expect(await screen.findByTestId('next-day-live-open')).toHaveTextContent('--');
    expect(screen.getByTestId('next-day-live-open').textContent).not.toContain('0.00');
    expect(screen.getByTestId('next-day-live-last').textContent).not.toContain('0.00');
  });

  it('行内「预测」用后端回传的动态四价，卡片那组固定预测作为对照留在四价块里', async () => {
    // 评分快照里是另一组数（2026-10-16 线上截图：卡片 8.29/8.48/8.20/8.34，快照 8.25/8.31/8.06/8.16）
    liveMock.mockResolvedValue({
      items: [item(
        {
          compare: {
            comparable: true, openPct: 0.6, highPct: -1.65, lowPct: 1.71, lastPct: 0,
            rangePositionPct: null, breached: null, bandCovered: true,
          },
          // 动态四价预测（随行情刷新）——与卡片那份固定预测是两组不同的数
          dynamicForecast: {
            open: 8.34, high: 8.44, low: 8.22, close: 8.31,
            remainingExtent: 0.13, progress: 0.3, method: 'remaining_vol', closed: false,
            caliber: {
              open: '集合竞价结果（已确定）',
              high: '随行情刷新的当日预测（现价＋剩余波动，取固定预测上限）',
              low: '随行情刷新的当日预测（现价−剩余波动，取固定预测下限）',
              close: '动态预估收盘（当日均价→最新价加权）',
            },
          },
          dynamicCompare: {
            openPct: 0.6, highPct: -0.47, lowPct: 0.24, closePct: -0.36, comparable: true,
          },
        },
        '600013',
        { open: 8.34, high: 8.34, low: 8.34, last: 8.34, prevClose: 8.27, closeEstimate: 8.34 },
      )],
      missing: [],
      fetchedAt: null,
    });

    render(
      <NextDayLiveMonitor
        stockCode="600013"
        referencePrediction={{
          open: 8.29, high: 8.48, low: 8.2, close: 8.34, prevClose: 8.27, targetDate: '2026-10-16',
        }}
      />,
    );

    // 行内「预测」＝后端随行情刷新的动态四价（8.34/8.44/8.22/8.31）
    expect(await screen.findByTestId('next-day-live-open-ref')).toHaveTextContent('实时开盘');
    expect(screen.getByTestId('next-day-live-high-ref')).toHaveTextContent('已实现最高');
    expect(screen.getByTestId('next-day-live-low-ref')).toHaveTextContent('已实现最低');
    expect(screen.getByTestId('next-day-live-last-ref')).toHaveTextContent('最新价');
    // 卡片那组固定预测只作为**一行对照**留在四价块底部（不再逐格平行摆放）
    const fixedRefs = screen.getByTestId('next-day-live-fixed-refs');
    expect(fixedRefs).toHaveTextContent('开 8.29');
    expect(fixedRefs).toHaveTextContent('高 8.48');
    expect(fixedRefs).toHaveTextContent('收 8.34');
    // 传给后端的仍是卡片那组数（后端据此算区间对照与风险提示）
    expect(liveMock).toHaveBeenCalledWith(
      ['600013'],
      expect.objectContaining({ open: 8.29, high: 8.48, low: 8.2, close: 8.34, targetDate: '2026-10-16' }),
    );
  });

  it('服务端回传的四价与卡片那组不一致时隐藏偏差与区间提示（不显示算在别组上的数）', async () => {
    // 部署期间的老服务端会忽略 ref_*，仍按快照算 → 回传的是 7.43/7.64/7.30/7.55
    liveMock.mockResolvedValue({
      items: [item(
        {
          compare: {
            comparable: true, openPct: 0.27, highPct: -0.79, lowPct: 1.51, lastPct: -0.66,
            rangePositionPct: 58.8, breached: 'above', bandCovered: false,
          },
          warnings: [{
            level: 'warn', code: 'broke_predicted_high',
            text: '实际最高 7.58 已突破预测最高 7.64，预测上限失效，勿按原区间追高',
          }],
        },
        '600014',
      )],
      missing: [],
      fetchedAt: null,
    });

    render(
      <NextDayLiveMonitor
        stockCode="600014"
        referencePrediction={{
          open: 8.29, high: 8.48, low: 8.2, close: 8.34, prevClose: 8.27, targetDate: '2026-10-16',
        }}
      />,
    );

    // 卡片那组仍以「固定预测」对照可见，但不给「算在快照那组上」的百分比
    const fourOpen = await screen.findByTestId('next-day-live-four-open');
    expect(screen.getByTestId('next-day-live-fixed-refs')).toHaveTextContent('开 8.29');
    expect(fourOpen.textContent).not.toContain('%');
    expect(screen.getByTestId('next-day-live-high-ref').textContent).not.toContain('%');
    expect(screen.getByTestId('next-day-live-caliber-skew')).toBeInTheDocument();
    expect(screen.queryByTestId('next-day-live-range-bar')).not.toBeInTheDocument();
    expect(screen.queryByTestId('next-day-live-warning-broke_predicted_high')).not.toBeInTheDocument();
  });

  // ── 动态实时四价预测（当日四价的实时最优估计）────────────────────────

  it('四价块展示的是**动态预测**四价（开=竞价结果 / 高·低=随行情刷新 / 收=动态预估）＋固定预测对照', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          compare: {
            comparable: true, openPct: 0.27, highPct: -0.79, lowPct: 1.51, lastPct: -0.66,
            rangePositionPct: null, breached: null, bandCovered: true,
          },
        },
        '600015',
        // 收盘估意与「最新价 7.50」不同：本块收的是动态预估，不是最新价
        { closeEstimate: 7.48, closeEstimateMethod: 'vwap_to_last' },
      )],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600015" />);

    const block = await screen.findByTestId('next-day-live-four-price');
    expect(block).toHaveTextContent('四价动态预测');
    expect(screen.getByTestId('next-day-live-four-date')).toHaveTextContent('10-16 当日');
    // 一格一价：大号 = 动态预测，小字 = 现在走到哪（实时/已实现）＋它相对预测的偏差
    const open = screen.getByTestId('next-day-live-four-open');
    expect(open).toHaveTextContent('集合竞价结果');
    expect(open).toHaveTextContent('7.45');            // 动态预测开盘（= 集合竞价结果）
    expect(open).toHaveTextContent('实时开盘');
    // 最高/最低 = 按盘中振幅算出的动态预测（不是已实现极值 7.58/7.41）
    const high = screen.getByTestId('next-day-live-four-high');
    expect(high).toHaveTextContent('随行情刷新的当日预测');
    expect(high).toHaveTextContent('7.62');
    expect(high).toHaveTextContent('已实现最高');
    expect(high).toHaveTextContent('-0.52%');          // 已实现 7.58 vs？动态预测 7.62
    const low = screen.getByTestId('next-day-live-four-low');
    expect(low).toHaveTextContent('7.35');
    expect(low).toHaveTextContent('已实现最低');
    expect(low).toHaveTextContent('+0.82%');           // 已实现 7.41 vs 动态预测 7.35
    // 收盘 = 动态预估 7.48（不是最新价 7.50）
    const close = screen.getByTestId('next-day-live-four-close');
    expect(close).toHaveTextContent('动态预估');
    expect(close).toHaveTextContent('7.48');
    expect(close).toHaveTextContent('最新价');
    expect(close).toHaveTextContent('+0.27%');         // 最新价 7.50 vs 动态预估收盘 7.48
    // 固定预测只留一行对照（不再逐格重复），并说明它当天不再变
    const fixedRefs = screen.getByTestId('next-day-live-fixed-refs');
    expect(fixedRefs).toHaveTextContent('开 7.43');
    expect(fixedRefs).toHaveTextContent('高 7.64');
    expect(fixedRefs).toHaveTextContent('低 7.30');
    expect(fixedRefs).toHaveTextContent('收 7.55');
    // 口径脚注：动态预测怎么来的、与固定预测的区别，都写在卡上
    expect(block).toHaveTextContent('剩余空间');
    expect(block).toHaveTextContent('固定值当天不变·仅对照');
  });

  it('大波动日把振幅标成盘中已实现振幅外推，而不是误写成固定区间量级', async () => {
    liveMock.mockResolvedValue({
      items: [item({
        dynamicForecast: {
          open: 7.45, high: 7.62, low: 7.35, close: 7.48,
          remainingExtent: 0.17, amplitude: 1.46, amplitudeSource: 'intraday_big_move',
          progress: 0.6, method: 'remaining_vol', closed: false,
          caliber: {
            open: '集合竞价结果（已确定）',
            high: '随行情刷新的当日预测',
            low: '随行情刷新的当日预测',
            close: '动态预估收盘',
          },
        },
      }, '600020')],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600020" />);

    const block = await screen.findByTestId('next-day-live-four-price');
    expect(block).toHaveTextContent('盘中已实现振幅外推（大波动补偿）');
  });

  it('动态实时四价预测在「不同交易日」时只并列数值、不给偏差', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          compare: {
            comparable: false, openPct: null, highPct: null, lowPct: null, lastPct: null,
            rangePositionPct: null, breached: null, bandCovered: null,
          },
          warnings: [{ level: 'info', code: 'different_session', text: '口径不同日' }],
        },
        '600016',
      )],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600016" />);

    const open = await screen.findByTestId('next-day-live-four-open');
    expect(open).toHaveTextContent('7.45');
    expect(open.textContent).not.toContain('%');
    expect(screen.getByTestId('next-day-live-four-close').textContent).not.toContain('%');
  });

  it('动态四价预测缺某价时显示 --，不臆造数字', async () => {
    liveMock.mockResolvedValue({
      items: [item(
        {
          dynamicForecast: {
            open: 7.45, high: 7.62, low: 7.35, close: null,
            remainingExtent: 0.17, progress: 0.6, method: 'remaining_vol', closed: false,
            caliber: { open: '集合竞价结果（已确定）', high: '随行情刷新的当日预测', low: '随行情刷新的当日预测', close: '动态预估收盘' },
          },
        },
        '600017',
      )],
      missing: [],
      fetchedAt: null,
    });

    render(<NextDayLiveMonitor stockCode="600017" />);

    const block = await screen.findByTestId('next-day-live-four-price');
    expect(block).toHaveTextContent('--');
  });

  it('传入吸筹上下文时在四价块内给一行「动态收盘 vs 吸筹区间」判定', async () => {
    liveMock.mockResolvedValue({ items: [item({}, '600018')], missing: [], fetchedAt: null });

    render(
      <NextDayLiveMonitor
        stockCode="600018"
        accumulationContext={{ low: 7.40, high: 7.55, grade: '中', active: true }}
      />,
    );

    const line = await screen.findByTestId('next-day-live-accum-context');
    expect(line).toHaveTextContent('7.40–7.55');
    expect(line).toHaveTextContent('强度 中');
    // 用例里动态收盘为 7.48，落在区间内
    expect(line).toHaveTextContent('收盘在吸筹区内');
  });

  it('动态收盘上破吸筹区间时提示不追高，不传上下文时整行不渲染', async () => {
    liveMock.mockResolvedValue({ items: [item({}, '600019')], missing: [], fetchedAt: null });
    const { rerender } = render(<NextDayLiveMonitor stockCode="600019" />);
    await screen.findByTestId('next-day-live-four-price');
    expect(screen.queryByTestId('next-day-live-accum-context')).toBeNull();

    rerender(
      <NextDayLiveMonitor
        stockCode="600019"
        accumulationContext={{ low: 7.00, high: 7.40 }}
      />,
    );
    const line = await screen.findByTestId('next-day-live-accum-context');
    expect(line).toHaveTextContent('已上破吸筹区');
    expect(line).toHaveTextContent('不追高');
  });

  it('后端返回 v2 链路时展示延迟预算、信号、有效性区分与因子贡献', async () => {
    liveMock.mockResolvedValue({
      items: [item({
        engine: { version: 'intraday-realtime-v2', computeMs: 0.21, incremental: true },
        pipeline: {
          latencyMs: 0.62, budgetMs: 1000, budgetOk: true,
          stages: [{ key: 'ingest', label: '数据源接入', status: 'ok', latencyMs: 0.01, detail: '' }],
          version: 'intraday-realtime-v2',
        },
        validation: {
          mode: 'live', backtestEffective: false, liveEffective: false,
          note: '回测有效 ≠ 实盘有效',
        },
        signal: { action: 'observe', label: '观察', suppressed: true },
        forecastContext: {
          ensemble: null,
          contributions: [
            { key: 'boll_state', category: 'bollinger', value: 1, weight: 1,
              contribution: 0.2, detail: '布林开口放大剩余波动空间' },
          ],
        },
      }, '600020')],
      missing: [], fetchedAt: null,
    });
    render(<NextDayLiveMonitor stockCode="600020" />);
    const line = await screen.findByTestId('next-day-live-pipeline');
    expect(line).toHaveTextContent('0.62ms');
    expect(line).toHaveTextContent('延迟达标');
    expect(line).toHaveTextContent('观察');
    expect(line).toHaveTextContent('回测未达标');
    expect(line).toHaveTextContent('实盘未判定');
    expect(line).toHaveTextContent('boll_state +0.20');
  });

  it('行情未对齐提示使用 data-tooltip 而非原生 title', async () => {
    liveMock.mockResolvedValue({
      items: [item({}, '600022', { quoteAligned: false, alignmentFlags: ['date_mismatch'] })],
      missing: [],
      fetchedAt: null,
    });
    render(<NextDayLiveMonitor stockCode="600022" />);
    const badge = await screen.findByTestId('next-day-live-unaligned');
    expect(badge).toHaveAttribute('data-tooltip', '对齐异常：date_mismatch');
    expect(badge).not.toHaveAttribute('title');
  });

  it('旧口径（无 pipeline）不渲染链路信息带，其它展示完全不受影响', async () => {
    liveMock.mockResolvedValue({ items: [item({}, '600021')], missing: [], fetchedAt: null });
    render(<NextDayLiveMonitor stockCode="600021" />);
    await screen.findByTestId('next-day-live-four-price');
    expect(screen.queryByTestId('next-day-live-pipeline')).toBeNull();
    expect(screen.getByTestId('next-day-live-fixed-refs')).toBeInTheDocument();
  });
});
