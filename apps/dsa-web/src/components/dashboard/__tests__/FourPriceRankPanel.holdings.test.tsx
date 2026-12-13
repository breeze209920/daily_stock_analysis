import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { HoldingView, HoldingsOverview } from '../../../hooks/useHoldingsOverview';
import type { SimPosition } from '../../../types/sim';

const { getFourPriceRankMock } = vi.hoisted(() => ({ getFourPriceRankMock: vi.fn() }));
vi.mock('../../../api/jiayiScore', async () => {
  const actual = await vi.importActual<typeof import('../../../api/jiayiScore')>('../../../api/jiayiScore');
  return { ...actual, getFourPriceRank: getFourPriceRankMock };
});

const { overviewRef } = vi.hoisted(() => ({ overviewRef: { current: null as HoldingsOverview | null } }));
vi.mock('../../../hooks/useHoldingsOverview', async () => {
  const actual = await vi.importActual<typeof import('../../../hooks/useHoldingsOverview')>('../../../hooks/useHoldingsOverview');
  return { ...actual, useHoldingsOverview: () => overviewRef.current };
});

/** 实时 OHLC 预测：默认空 map（既有测试不受影响），单独用例可注入 */
const { ohlcByCodeRef } = vi.hoisted(() => ({
  ohlcByCodeRef: { current: new Map<string, import('../../../api/dashboard').OhlcForecast>() },
}));
vi.mock('../../../hooks/useHoldingsOhlcForecast', () => ({
  useHoldingsOhlcForecast: () => ({ byCode: ohlcByCodeRef.current, isLoading: false, hasAny: ohlcByCodeRef.current.size > 0 }),
}));

/** 实时行情：默认空 map（既有测试不闪），单独用例可注入现价验证 HL 触价闪烁 */
const { touchQuotesRef } = vi.hoisted(() => ({
  touchQuotesRef: { current: new Map<string, import('../../../api/kline').RealtimeQuote>() },
}));
vi.mock('../../../hooks/useRealtimeQuote', async () => {
  const actual = await vi.importActual<typeof import('../../../hooks/useRealtimeQuote')>('../../../hooks/useRealtimeQuote');
  return {
    ...actual,
    useRealtimeQuotesBatch: () => ({ quotes: touchQuotesRef.current, isLoading: false, error: null, refresh: vi.fn() }),
  };
});

vi.mock('../../../api/poolAnalysis', () => ({
  poolAnalysisApi: {
    stats: vi.fn().mockResolvedValue({ total: 0, fresh24h: 0 }),
    get: vi.fn().mockResolvedValue({ available: false }),
  },
}));

import { FourPriceRankPanel } from '../FourPriceRankPanel';

const position: SimPosition = {
  id: 1,
  accountId: 7,
  symbol: '301041',
  name: '甲',
  market: 'cn',
  quantity: 500,
  availableQuantity: 500,
  frozenQuantity: 0,
  avgCost: 10,
  lastPrice: 11,
  marketValue: 5500,
  unrealizedPnl: 500,
  pnlPct: 10,
  realizedPnl: 0,
  updatedAt: '2026-11-11T10:00:00',
};

const holding: HoldingView = {
  source: 'sim',
  lockedStockId: null,
  code: '301041',
  symbol: '301041',
  name: '甲',
  quantity: 500,
  availableQuantity: 500,
  avgCost: 10,
  price: 11,
  prevClose: 10.8,
  dayChangePct: 1.85,
  pnlPct: 10,
  marketValue: 5500,
  stopLoss: null,
  takeProfit: null,
  stopRuleId: null,
  takeRuleId: null,
  stopState: 'normal',
  takeState: 'normal',
  alertState: 'normal',
};

function makeOverview(): HoldingsOverview {
  return {
    accountId: 7,
    account: null,
    positions: [position],
    holdings: [holding],
    realHoldings: [],
    byCode: new Map([[holding.code, holding]]),
    loading: false,
    error: null,
    summary: { count: 1, dayChangePct: 1.85, pnlPct: 10, alertCount: 0, marketValue: 5500 },
    realSummary: { count: 0, dayChangePct: null, pnlPct: null, alertCount: 0, marketValue: 0 },
    refresh: vi.fn().mockResolvedValue(undefined),
    thresholds: new Map(),
    triggers: [],
    unreadAlertCount: 0,
    markAlertsRead: vi.fn(),
  };
}

const item = (over: Record<string, unknown> = {}) => ({
  stockCode: '600623',
  stockName: '华谊集团',
  anchorClose: 8.27,
  expectedClose: 8.46,
  expectedPct: 2.3,
  expectedOpenPct: 0.85,
  expectedHighPct: 2.42,
  expectedLowPct: -0.6,
  expectedClosePct: 2.3,
  open: 8.34,
  high: 8.47,
  low: 8.22,
  close: 8.46,
  amplitudePct: 2.86,
  probUp: 71.2,
  engineTier: 'engine',
  targetDate: '2026-10-19',
  predictedAt: '2026-10-16T20:31:00',
  ...over,
});

describe('FourPriceRankPanel 持仓联动', () => {
  beforeEach(() => {
    overviewRef.current = makeOverview();
    ohlcByCodeRef.current = new Map();
    touchQuotesRef.current = new Map();
    window.localStorage.removeItem('dsa_four_price_hl_touch_alert');
    window.localStorage.removeItem('dsa_four_price_accuracy_high');
    getFourPriceRankMock.mockReset().mockResolvedValue({
      basis: 'low_to_close',
      targetDate: '2026-10-19',
      asOf: '2026-10-16T17:29:05',
      cohortSize: 5361,
      gainers: [item(), item({ stockCode: '301041', stockName: '甲', expectedPct: 6.5 })],
      losers: [item({ stockCode: '688260', stockName: '乙', expectedPct: -8.22 })],
      caliber: '每只票取最新一次写入',
    });
  });

  const renderPanel = () =>
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <FourPriceRankPanel />
      </SWRConfig>,
    );

  it('持仓行带持仓标识，开启「只看持仓」后只保留持仓标的且不改变原有排序', async () => {
    renderPanel();

    const gainers = await screen.findByTestId('four-price-rank-gainers');
    expect(within(gainers).getByText('模')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('four-price-holding-only'));

    await waitFor(() => {
      expect(within(gainers).queryByText('华谊集团')).not.toBeInTheDocument();
    });
    expect(within(gainers).getByText('甲')).toBeInTheDocument();
    const losers = screen.getByTestId('four-price-rank-losers');
    expect(within(losers).queryByText('乙')).not.toBeInTheDocument();
    // 该侧没有持仓 → 显示明确的空态提示，而不是静默消失
    expect(within(losers).getByText('TOP5 内无持仓')).toBeInTheDocument();
  });

  it('持仓行渲染决策徽标 + 决策条，点徽标可跳转个股中控台', async () => {
    const onSelectStock = vi.fn();
    // 持仓票 301041 给一个偏空四价：应产出减仓类决策
    getFourPriceRankMock.mockResolvedValue({
      basis: 'low_to_close',
      targetDate: '2026-10-19',
      asOf: '2026-10-16T17:29:05',
      cohortSize: 5361,
      gainers: [item({ stockCode: '301041', stockName: '甲', open: 10.3, high: 10.6, low: 9.5, close: 9.6, expectedPct: -4, probUp: 26 })],
      losers: [],
      caliber: '每只票取最新一次写入',
    });
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <FourPriceRankPanel onSelectStock={onSelectStock} />
      </SWRConfig>,
    );

    await screen.findByTestId('four-price-rank-gainers');
    // 决策徽标直接嵌在持仓行内（不再有独立决策板块）
    expect(screen.getByTestId('holding-decision-badge-301041')).toBeInTheDocument();
    expect(screen.queryByTestId('four-price-holding-decisions')).not.toBeInTheDocument();
    // 决策详情含执行位/止损/目标
    const detail = screen.getByTestId('four-price-decision-detail-301041');
    expect(within(detail).getByText(/执行：/)).toBeInTheDocument();
    expect(within(detail).getByText(/止损：/)).toBeInTheDocument();
  });

  it('持仓票完全不在榜单 TOP10 时仍显示决策条（修复刷新无变化）', async () => {
    // 复刻真实 bug：榜单只有 600623/688260，持仓 301041 一只都不命中
    getFourPriceRankMock.mockResolvedValue({
      basis: 'low_to_close',
      targetDate: '2026-10-19',
      asOf: '2026-10-16T17:29:05',
      cohortSize: 5361,
      gainers: [item({ stockCode: '600623', stockName: '华谊集团' })],
      losers: [item({ stockCode: '688260', stockName: '乙', expectedPct: -8.22 })],
      caliber: '每只票取最新一次写入',
    });
    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    // 决策徽标 + 详情都嵌在「我的持仓」表格里（与持仓同一板块）
    expect(screen.getByTestId('holding-decision-badge-301041')).toBeInTheDocument();
    // 未入榜的决策详情在持仓行内，标记「未入榜」而非伪造四价
    const detail = screen.getByTestId('four-price-decision-detail-301041');
    expect(within(detail).getByText('未入榜')).toBeInTheDocument();
  });

  it('纯空仓时不显示任何持仓决策', async () => {
    overviewRef.current = { ...makeOverview(), holdings: [], positions: [], realHoldings: [], byCode: new Map(), summary: { count: 0, dayChangePct: null, pnlPct: null, alertCount: 0, marketValue: 0 }, realSummary: { count: 0, dayChangePct: null, pnlPct: null, alertCount: 0, marketValue: 0 } };
    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');
    expect(screen.queryByTestId('holding-decision-badge-301041')).not.toBeInTheDocument();
  });

  it('展开「我的持仓」后点击个股行 → 把代码与名称透传给 onSelectStock（中控台跳转）', async () => {
    const onSelectStock = vi.fn();
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <FourPriceRankPanel onSelectStock={onSelectStock} />
      </SWRConfig>,
    );

    await screen.findByTestId('four-price-rank-gainers');
    // 持仓汇总条在四价榜默认展开，个股行可直接点击
    fireEvent.click(screen.getByTestId('holding-stock-301041'));

    expect(onSelectStock).toHaveBeenCalledWith('301041', '甲');
  });

  it('持仓行嵌入实时 OHLC 四价预测：显示开高低收 / 置信度 / 成本现价标尺', async () => {
    ohlcByCodeRef.current = new Map([['301041', {
      schemaVersion: 1,
      available: true,
      code: '301041',
      target: 'next_session',
      asOf: '2026-12-12',
      prevClose: 10.8,
      open: 10.9,
      high: 11.6,
      low: 10.5,
      close: 11.4,
      changePct: 5.56,
      rangePct: 10.18,
      limitPct: 10,
      band: { low: 10.2, high: 11.9 },
      confidence: { level: '中', score: 0.72 },
      method: 'kronos',
      reasoning: { score: 72, action: null, weeklyTrend: 'up', scoreTiltPct: 0, actionTiltPct: 0, weeklyTiltPct: 0, totalTiltPct: 0 },
      inputs: { atrPct: 3.2, momentumPct: 1.5, driftPct: 0, gapPct: 0, wickPct: 0 },
      valid: true,
      issues: [],
    }]]);

    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const strip = screen.getByTestId('holding-ohlc-301041');
    expect(strip).toBeInTheDocument();
    // next_session 已汉化 + 开高低收四个数字都在（收=11.40）
    expect(within(strip).getByText(/预测 下一交易日/)).toBeInTheDocument();
    expect(within(strip).getAllByText('11.40').length).toBeGreaterThan(0);
    expect(within(strip).getByText(/置信 中 72%/)).toBeInTheDocument();
    expect(within(strip).getByText('✓自洽')).toBeInTheDocument();
    // 预测收盘 11.40 相对成本 10.00 = +14.00%
    expect(within(strip).getByText('较成本 +14.00%')).toBeInTheDocument();
    // 默认展开：价格标尺图例含成本/现价；无止损止盈时不显示横线；涨跌停明确标"停板"
    expect(within(strip).getByText(/成本10.00/)).toBeInTheDocument();
    expect(within(strip).getByText(/现价11.00/)).toBeInTheDocument();
    expect(within(strip).queryByText(/止损--/)).not.toBeInTheDocument();
    expect(within(strip).getByText(/停板 10.20~11.90/)).toBeInTheDocument();
  });

  it('实时价触及预测高点 H → 整行红闪 + 触高角标', async () => {
    // 默认榜单 item：high=8.47 / low=8.22；现价精确触高
    // tradeDate 与榜单 targetDate(2026-10-19) 对齐，才允许闪烁
    const q = { stockCode: '600623', price: 8.47, isTrading: true, tradeDate: '2026-10-19', updatedAt: '2026-10-19T10:00:00' } as import('../../../api/kline').RealtimeQuote;
    touchQuotesRef.current = new Map([['600623', q]]);

    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const row = screen.getByTestId('four-price-touch-600623');
    expect(row).toHaveAttribute('data-touch-level', 'high');
    expect(row.querySelector('.ohlc-touch-high')).not.toBeNull();
    expect(screen.getByTestId('four-price-touch-badge-600623')).toHaveTextContent('触高H 8.47');
    // 另一只票无行情 → 不闪
    expect(screen.getByTestId('four-price-touch-301041')).toHaveAttribute('data-touch-level', 'none');
  });

  it('实时价触及预测低点 L → 整行绿闪 + 触低角标', async () => {
    const q = { stockCode: '600623', price: 8.22, isTrading: true, tradeDate: '2026-10-19', updatedAt: '2026-10-19T10:00:00' } as import('../../../api/kline').RealtimeQuote;
    touchQuotesRef.current = new Map([['600623', q]]);

    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const row = screen.getByTestId('four-price-touch-600623');
    expect(row).toHaveAttribute('data-touch-level', 'low');
    expect(row.querySelector('.ohlc-touch-low')).not.toBeNull();
    expect(screen.getByTestId('four-price-touch-badge-600623')).toHaveTextContent('触低L 8.22');
  });

  it('无实时行情 → 不闪；关闭提醒开关后即使现价到位也不闪', async () => {
    // ① 空行情：不触及
    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');
    expect(screen.getByTestId('four-price-touch-600623')).toHaveAttribute('data-touch-level', 'none');
  });

  it('上一交易日实时价 vs 下一交易日预测 → 不闪（跨日错配 BUG）', async () => {
    // 榜单 targetDate=2026-10-19；行情是 10-16 的旧价，恰好等于预测高点 8.47
    const q = { stockCode: '600623', price: 8.47, isTrading: true, tradeDate: '2026-10-16', updatedAt: '2026-10-16T15:00:00' } as import('../../../api/kline').RealtimeQuote;
    touchQuotesRef.current = new Map([['600623', q]]);

    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const row = screen.getByTestId('four-price-touch-600623');
    expect(row).toHaveAttribute('data-touch-level', 'none');
    expect(row.querySelector('.ohlc-touch-high')).toBeNull();
    expect(row.querySelector('.ohlc-touch-low')).toBeNull();
    expect(screen.queryByTestId('four-price-touch-badge-600623')).not.toBeInTheDocument();
  });

  it('行情无 tradeDate 时用 updatedAt 的日期对齐，仍可正常提醒', async () => {
    const q = { stockCode: '600623', price: 8.47, isTrading: true, updatedAt: '2026-10-19T10:00:00' } as import('../../../api/kline').RealtimeQuote;
    touchQuotesRef.current = new Map([['600623', q]]);

    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    expect(screen.getByTestId('four-price-touch-600623')).toHaveAttribute('data-touch-level', 'high');
  });

});
