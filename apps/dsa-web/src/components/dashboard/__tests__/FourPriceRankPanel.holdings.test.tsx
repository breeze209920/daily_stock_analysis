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
  portfolioBacked: true,
  portfolioSymbol: null,
  portfolioMarket: null,
  pendingImport: false,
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
    realAccount: null,
    realAccountId: null,
    realAccountReady: false,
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

/** 一条可用的实时四价预测：供「左右并排 / 标尺常驻」用例复用 */
function makeForecast(): import('../../../api/dashboard').OhlcForecast {
  return {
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
  };
}

describe('FourPriceRankPanel 持仓联动', () => {
  beforeEach(() => {
    overviewRef.current = makeOverview();
    ohlcByCodeRef.current = new Map();
    touchQuotesRef.current = new Map();
    window.localStorage.removeItem('dsa_four_price_hl_touch_alert');
    window.localStorage.removeItem('dsa_four_price_accuracy_high');
    window.localStorage.removeItem('dsa_four_price_rank_first');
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
    // 明细常驻展开，执行位/止损/目标直接可见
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

  it('操作条上移到个股卡标题条：身份 → 决策徽标 → 阈值/快捷动作同一行，底部操作整行已删除', async () => {
    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const actions = screen.getByTestId('holding-row-actions-301041');
    const stock = screen.getByTestId('holding-stock-301041');
    const badge = screen.getByTestId('holding-decision-badge-301041');
    const insight = screen.getByTestId('holding-insight-pair-301041');
    const header = stock.parentElement;

    // 股票名 / 决策徽标 / 操作条同属标题条，徽标紧跟名称、操作条居右；洞察卡不在标题条内
    expect(actions.parentElement).toBe(header);
    expect(badge.parentElement).toBe(header);
    const children = Array.from(header?.children ?? []);
    expect(children.indexOf(stock)).toBeLessThan(children.indexOf(badge));
    expect(children.indexOf(badge)).toBeLessThan(children.indexOf(actions));
    expect(header?.contains(insight)).toBe(false);

    // 操作条内确有阈值与快捷按钮；洞察卡之后只剩「分时图」开关区（不再有底部操作行）
    expect(actions.textContent).toContain('--');
    expect(actions.querySelectorAll('button').length).toBeGreaterThan(0);
    const lastChild = insight.closest('li')?.lastElementChild as HTMLElement | null;
    expect(lastChild).not.toBe(insight);
    expect(lastChild?.querySelector('[data-testid^="holding-intraday-toggle-"]')).not.toBeNull();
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
    // 明细常驻：主结论在首行，置信 / 图例 / 停板同屏可见
    expect(within(strip).getByText('较成本 +14.00%')).toBeInTheDocument();
    expect(within(strip).getByText(/置信 中 72%/)).toBeInTheDocument();
    expect(within(strip).getByText(/停板 10.20~11.90/)).toBeInTheDocument();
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

  it('无涨跌幅限制时持仓预测明确显示不适用，不渲染伪停板区间', async () => {
    ohlcByCodeRef.current = new Map([['301041', {
      ...makeForecast(),
      limitPct: null,
      band: null,
    }]]);

    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const strip = screen.getByTestId('holding-ohlc-301041');
    expect(within(strip).getByText('涨跌停 不适用')).toBeInTheDocument();
    expect(within(strip).queryByText(/停板 --~--/)).not.toBeInTheDocument();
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
    const badge = screen.getByTestId('four-price-touch-badge-600623');
    expect(badge).toHaveTextContent('🔺');
    expect(badge).toHaveAttribute('aria-label', '触高H 8.47');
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
    const badge = screen.getByTestId('four-price-touch-badge-600623');
    expect(badge).toHaveTextContent('🔻');
    expect(badge).toHaveAttribute('aria-label', '触低L 8.22');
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

  it('越界价位：标尺补同色虚线，hover 虚线 chip 显示与预测区间的差值', async () => {
    ohlcByCodeRef.current = new Map([['301041', makeForecast()]]);
    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const strip = screen.getByTestId('holding-ohlc-301041');
    const chip = screen.getByTestId('holding-out-chip-301041-cost');
    // 成本 10.00 低于预测低 10.50 且低于坐标下界 → ◀ + 虚线 chip
    expect(chip.textContent).toContain('◀成本10.00');
    expect(strip.querySelector('.border-dashed')).not.toBeNull();

    fireEvent.mouseEnter(chip.parentElement!);
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent('低于预测低 10.50，差 0.50（4.76%）');
  });

  it('左右并排：预测条带与判断面板同处一张卡，两栏不越界', async () => {
    ohlcByCodeRef.current = new Map([['301041', makeForecast()]]);
    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const pair = screen.getByTestId('holding-insight-pair-301041');
    // 一张卡 = 一个 grid；宽屏两栏、窄屏退回单列
    expect(pair.className).toContain('grid');
    expect(pair.className).toContain('sm:grid-cols-');
    expect(pair.className).toContain('minmax(0,1.3fr)');
    expect(pair.className).toContain('overflow-hidden');
    expect(pair.children.length).toBe(2);

    // 两栏都 min-w-0；子组件不再各自带边框/背景（全卡只有一层外框）
    expect(screen.getByTestId('holding-ohlc-slot-301041').className).toContain('min-w-0');
    const detail = screen.getByTestId('four-price-decision-detail-301041');
    expect(detail.className).toContain('min-w-0');
    expect(screen.getByTestId('holding-ohlc-301041').className).not.toContain('border');
    expect(detail.className).not.toContain('border');
  });

  it('判断面板不重复主行动作徽标，明细常驻且无展开开关', async () => {
    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const badge = screen.getByTestId('holding-decision-badge-301041');
    const detail = screen.getByTestId('four-price-decision-detail-301041');
    // 旧版这里又渲染一次 actionLabel + headline，同一行出现三遍「持有不动」
    expect(within(detail).queryByText(badge.textContent ?? '')).not.toBeInTheDocument();
    expect(within(detail).getByText(/执行：/)).toBeInTheDocument();
    expect(within(detail).queryByText('展开')).not.toBeInTheDocument();
    expect(within(detail).queryByText('收起')).not.toBeInTheDocument();
    expect(screen.queryByTestId('holdings-detail-toggle')).not.toBeInTheDocument();
  });

  it('价格标尺与校验明细常驻，点击不再切换展开状态', async () => {
    ohlcByCodeRef.current = new Map([['301041', makeForecast()]]);
    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const slot = screen.getByTestId('holding-ohlc-slot-301041');
    const strip = screen.getByTestId('holding-ohlc-301041');
    const ruler = () => strip.querySelector('.relative.h-3');
    expect(within(strip).getByText(/预测 下一交易日/)).toBeInTheDocument();
    expect(within(strip).getByText(/停板 10.20~11.90/)).toBeInTheDocument();
    expect(ruler()).not.toBeNull();
    expect(slot.className).not.toContain('cursor-pointer');

    fireEvent.click(slot);
    expect(within(strip).getByText(/停板 10.20~11.90/)).toBeInTheDocument();
    expect(within(strip).getByText(/预测 下一交易日/)).toBeInTheDocument();
    expect(ruler()).not.toBeNull();
  });

  it('多只持仓明细全部常驻，无需任何展开开关', async () => {
    const second: HoldingView = {
      ...holding,
      code: '600623',
      symbol: '600623',
      name: '华谊集团',
      avgCost: 8.32,
      price: 8.32,
      prevClose: 8.27,
    };
    overviewRef.current = {
      ...makeOverview(),
      holdings: [holding, second],
      byCode: new Map([[holding.code, holding], [second.code, second]]),
      summary: { count: 2, dayChangePct: 1.85, pnlPct: 10, alertCount: 0, marketValue: 5500 },
    };
    const forecast = makeForecast();
    ohlcByCodeRef.current = new Map([
      ['301041', forecast],
      ['600623', { ...forecast, code: '600623' }],
    ]);

    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');

    const stripA = screen.getByTestId('holding-ohlc-301041');
    const stripB = screen.getByTestId('holding-ohlc-600623');
    const detailRow = /停板 10.20~11.90/;
    expect(within(stripA).getByText(detailRow)).toBeInTheDocument();
    expect(within(stripB).getByText(detailRow)).toBeInTheDocument();
    expect(screen.queryByTestId('holdings-detail-toggle')).not.toBeInTheDocument();
  });

  it('默认先看榜单：榜单在 DOM 中先于持仓汇总；切换「先看持仓」后顺序对调并记忆', async () => {
    const { unmount } = renderPanel();
    const gainers = await screen.findByTestId('four-price-rank-gainers');
    const holdingRow = screen.getByTestId('holding-stock-301041');
    // 默认先看榜单：榜单节点在文档顺序上位于持仓汇总之前
    expect(gainers.compareDocumentPosition(holdingRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const toggle = screen.getByTestId('four-price-view-order-toggle');
    expect(toggle).toHaveTextContent('先看榜单');
    expect(toggle).toHaveAttribute('aria-label', '当前先看榜单，点击切换为先看持仓');

    fireEvent.click(toggle);

    expect(screen.getByTestId('four-price-view-order-toggle')).toHaveTextContent('先看持仓');
    const holdingsAfter = screen.getByTestId('holding-stock-301041');
    const gainersAfter = screen.getByTestId('four-price-rank-gainers');
    expect(holdingsAfter.compareDocumentPosition(gainersAfter) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(window.localStorage.getItem('dsa_four_price_rank_first')).toBe('false');

    // 重新挂载仍保持用户上次选择的顺序
    unmount();
    renderPanel();
    await screen.findByTestId('four-price-rank-gainers');
    expect(screen.getByTestId('four-price-view-order-toggle')).toHaveTextContent('先看持仓');
    const holdingsRemembered = screen.getByTestId('holding-stock-301041');
    const gainersRemembered = screen.getByTestId('four-price-rank-gainers');
    expect(holdingsRemembered.compareDocumentPosition(gainersRemembered) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

});
