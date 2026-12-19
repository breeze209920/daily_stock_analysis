import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { HoldingsOverview, HoldingView } from '../../../hooks/useHoldingsOverview';
import type { PortfolioAccountSnapshot } from '../../../types/portfolio';

// 分时图懒加载组件替换为可观测 stub：展开时应渲染、收起时应卸载。
vi.mock('../HoldingIntradayChart', () => ({
  HoldingIntradayChart: ({ stockCode }: { stockCode: string }) => (
    <div data-testid={`intraday-stub-${stockCode}`}>分时图 {stockCode}</div>
  ),
}));

vi.mock('../RealHoldingTradeDialog', () => ({ RealHoldingTradeDialog: () => null }));
vi.mock('../LockedHoldingTradeDialog', () => ({ LockedHoldingTradeDialog: () => null }));
vi.mock('../HoldingAlertBanner', () => ({ HoldingAlertBanner: () => null }));
vi.mock('../HoldingForecastHelp', () => ({ HoldingForecastHelpButton: () => null }));

function makeHolding(code: string, name: string): HoldingView {
  return {
    source: 'real',
    lockedStockId: 1,
    code,
    symbol: code,
    name,
    quantity: 100,
    availableQuantity: 100,
    avgCost: 10,
    price: 11,
    prevClose: 10.5,
    dayChangePct: 0.84,
    pnlPct: 4.13,
    marketValue: 1100,
    stopLoss: null,
    takeProfit: null,
    stopRuleId: null,
    takeRuleId: null,
    stopState: 'normal',
    takeState: 'normal',
    alertState: 'normal',
    portfolioBacked: true,
    portfolioSymbol: code,
    portfolioMarket: 'cn',
    pendingImport: false,
  };
}

const realAccount: PortfolioAccountSnapshot = {
  accountId: 99,
  accountName: '真实账户',
  market: 'cn',
  baseCurrency: 'CNY',
  asOf: '2026-12-18',
  costMethod: 'fifo',
  totalCash: 10000,
  totalMarketValue: 1100,
  totalEquity: 11100,
  realizedPnl: 0,
  unrealizedPnl: 100,
  feeTotal: 0,
  taxTotal: 0,
  fxStale: false,
  positions: [],
};

function makeOverview(holdings: HoldingView[]): HoldingsOverview {
  return {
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
  };
}

import { HoldingsSummaryBar } from '../HoldingsSummaryBar';

describe('HoldingsSummaryBar 卡片下方分时图开关', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('A 股卡片显示「分时图」开关，点击展开内联图、再点收起卸载', async () => {
    render(<HoldingsSummaryBar overview={makeOverview([makeHolding('002086', '东方海洋')])} defaultOpen />);

    const toggle = screen.getByTestId('holding-intraday-toggle-002086');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('intraday-stub-002086')).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(await screen.findByTestId('intraday-stub-002086')).toBeInTheDocument();
    expect(screen.getByTestId('holding-intraday-toggle-002086')).toHaveAttribute('aria-expanded', 'true');

    fireEvent.click(screen.getByTestId('holding-intraday-toggle-002086'));
    expect(screen.queryByTestId('intraday-stub-002086')).not.toBeInTheDocument();
  });

  it('多张卡独立开合，展开一张不影响另一张', async () => {
    render(
      <HoldingsSummaryBar
        overview={makeOverview([
          makeHolding('002086', '东方海洋'),
          makeHolding('600519', '贵州茅台'),
        ])}
        defaultOpen
      />,
    );

    fireEvent.click(screen.getByTestId('holding-intraday-toggle-002086'));
    expect(await screen.findByTestId('intraday-stub-002086')).toBeInTheDocument();
    expect(screen.queryByTestId('intraday-stub-600519')).not.toBeInTheDocument();
  });

  it('非 6 位数字代码（港股/指数）不渲染分时图开关', () => {
    render(<HoldingsSummaryBar overview={makeOverview([makeHolding('HK00700', '腾讯控股')])} defaultOpen />);

    expect(screen.queryByTestId('holding-intraday-toggle-HK00700')).not.toBeInTheDocument();
  });
});
