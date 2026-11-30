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

  it('展开「我的持仓」后点击个股行 → 把代码与名称透传给 onSelectStock（中控台跳转）', async () => {
    const onSelectStock = vi.fn();
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <FourPriceRankPanel onSelectStock={onSelectStock} />
      </SWRConfig>,
    );

    await screen.findByTestId('four-price-rank-gainers');
    // 持仓汇总条默认收起：先点标题展开，再点个股行
    const headerButton = screen.getByRole('button', { name: /我的持仓/ });
    fireEvent.click(headerButton);

    const section = headerButton.closest('section') as HTMLElement;
    expect(section).not.toBeNull();
    fireEvent.click(within(section).getByRole('button', { name: /301041/ }));

    expect(onSelectStock).toHaveBeenCalledWith('301041', '甲');
  });
});
