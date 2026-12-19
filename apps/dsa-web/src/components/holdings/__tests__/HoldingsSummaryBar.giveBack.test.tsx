import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { HoldingsOverview, HoldingView } from '../../../hooks/useHoldingsOverview';
import type { PortfolioAccountSnapshot } from '../../../types/portfolio';
import { buildHoldingDecisionFromRankless } from '../../../utils/holdingDecision';
import { HoldingsSummaryBar } from '../HoldingsSummaryBar';

vi.mock('../HoldingIntradayChart', () => ({ HoldingIntradayChart: () => null }));
vi.mock('../RealHoldingTradeDialog', () => ({ RealHoldingTradeDialog: () => null }));
vi.mock('../LockedHoldingTradeDialog', () => ({ LockedHoldingTradeDialog: () => null }));
vi.mock('../HoldingAlertBanner', () => ({ HoldingAlertBanner: () => null }));
vi.mock('../HoldingForecastHelp', () => ({ HoldingForecastHelpButton: () => null }));

// 截图案例：东方海洋 002086，成本 6.40 / 盘中高 6.96 / 收盘 6.20
const giveBackHolding: HoldingView = {
  source: 'real',
  lockedStockId: 1,
  code: '002086',
  symbol: '002086',
  name: '东方海洋',
  quantity: 2400,
  availableQuantity: 2400,
  avgCost: 6.4,
  price: 6.2,
  prevClose: 6.77,
  dayHigh: 6.96,
  dayChangePct: -8.28,
  pnlPct: -3.13,
  marketValue: 14880,
  stopLoss: 6.08,
  takeProfit: 7.04,
  stopRuleId: null,
  takeRuleId: null,
  stopState: 'normal',
  takeState: 'normal',
  alertState: 'normal',
  portfolioBacked: true,
  portfolioSymbol: '002086',
  portfolioMarket: 'cn',
  pendingImport: false,
};

const realAccount: PortfolioAccountSnapshot = {
  accountId: 99,
  accountName: '真实账户',
  market: 'cn',
  baseCurrency: 'CNY',
  asOf: '2026-12-18',
  costMethod: 'fifo',
  totalCash: 5389.99,
  totalMarketValue: 14880,
  totalEquity: 20269.99,
  realizedPnl: -116,
  unrealizedPnl: -480,
  feeTotal: 0,
  taxTotal: 0,
  fxStale: false,
  positions: [],
};

const makeOverview = (holdings: HoldingView[]): HoldingsOverview => ({
  accountId: 7,
  account: null,
  positions: [],
  holdings: [],
  realHoldings: holdings,
  byCode: new Map(holdings.map((h) => [h.code, h])),
  loading: false,
  error: null,
  summary: { count: 0, dayChangePct: null, pnlPct: null, alertCount: 0, marketValue: 0 },
  realSummary: { count: holdings.length, dayChangePct: null, pnlPct: null, alertCount: 0, marketValue: 0 },
  realAccount,
  realAccountId: 99,
  realAccountReady: true,
  refresh: vi.fn().mockResolvedValue(undefined),
  thresholds: new Map(),
  triggers: [],
  unreadAlertCount: 0,
  markAlertsRead: vi.fn(),
});

describe('HoldingsSummaryBar 日内冲高回落保护提示', () => {
  it('冲高回落时主结论渲染回吐提示，执行行给出减仓锁定（截图案例）', () => {
    const decision = buildHoldingDecisionFromRankless(giveBackHolding);
    render(
      <HoldingsSummaryBar
        overview={makeOverview([giveBackHolding])}
        decisions={[decision]}
        defaultOpen
      />,
    );

    const detail = screen.getByTestId('four-price-decision-detail-002086');
    expect(detail).toHaveTextContent('日内冲高回落');
    expect(detail).toHaveTextContent('6.96');
    expect(detail).toHaveTextContent('执行：冲高回落，减仓锁定');
  });

  it('无回吐时主结论保持「未触及止损/止盈」原样', () => {
    const calm = { ...giveBackHolding, dayHigh: 6.45, price: 6.42, pnlPct: 0.3 };
    const decision = buildHoldingDecisionFromRankless(calm);
    render(
      <HoldingsSummaryBar overview={makeOverview([calm])} decisions={[decision]} defaultOpen />,
    );

    const detail = screen.getByTestId('four-price-decision-detail-002086');
    expect(detail).toHaveTextContent('未触及止损/止盈');
    expect(detail).not.toHaveTextContent('日内冲高回落');
  });

  it('当日买入 T+1 锁仓 + 回吐 → UI 显示「今日锁仓/明日成本价保本」，不出现矛盾的「减仓锁定利润」', () => {
    const t1Holding = { ...giveBackHolding, availableQuantity: 0 };
    const decision = buildHoldingDecisionFromRankless(t1Holding);
    render(
      <HoldingsSummaryBar overview={makeOverview([t1Holding])} decisions={[decision]} defaultOpen />,
    );

    const detail = screen.getByTestId('four-price-decision-detail-002086');
    expect(decision.blocked).toBe(true);
    // 详情区渲染 reasons[0] + entry，均为明日预案口径
    expect(detail).toHaveTextContent('T+1 锁定不可卖');
    expect(detail).toHaveTextContent('成本价 6.40');
    expect(detail).toHaveTextContent('明日 6.40 附近减仓保本');
    expect(detail).not.toHaveTextContent('冲高回落，减仓锁定'); // 无矛盾的当日减仓话术
  });
});
