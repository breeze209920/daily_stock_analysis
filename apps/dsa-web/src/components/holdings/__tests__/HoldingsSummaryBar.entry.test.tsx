import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { HoldingsOverview, HoldingView } from '../../../hooks/useHoldingsOverview';
import type { PortfolioAccountSnapshot } from '../../../types/portfolio';

// 捕获真实持仓记账弹窗的 props：验证「新增持仓」走 portfolio 记账的 new 模式，
// 而不是锁股标记买入（后者会产生 pendingImport 卡片、没有平仓/做T）。
const { tradeDialogProps, lockedTradeDialogProps } = vi.hoisted(() => ({
  tradeDialogProps: { current: null as Record<string, unknown> | null },
  lockedTradeDialogProps: { current: null as Record<string, unknown> | null },
}));

vi.mock('../RealHoldingTradeDialog', () => ({
  RealHoldingTradeDialog: (props: Record<string, unknown>) => {
    tradeDialogProps.current = props;
    return props.open ? <div data-testid="trade-dialog-stub">portfolio 记账弹窗</div> : null;
  },
}));

vi.mock('../LockedHoldingTradeDialog', () => ({
  LockedHoldingTradeDialog: (props: Record<string, unknown>) => {
    lockedTradeDialogProps.current = props;
    return props.open ? <div data-testid="locked-trade-dialog-stub">盯盘记账弹窗</div> : null;
  },
}));

vi.mock('../StopLossTakeProfitDialog', () => ({
  StopLossTakeProfitDialog: () => null,
}));
vi.mock('../HoldingAlertBanner', () => ({ HoldingAlertBanner: () => null }));
vi.mock('../HoldingForecastHelp', () => ({ HoldingForecastHelpButton: () => null }));

const realHolding: HoldingView = {
  source: 'real',
  lockedStockId: 1,
  code: '688112',
  symbol: '688112',
  name: '黑鸭科技',
  quantity: 100,
  availableQuantity: 100,
  avgCost: 55.22,
  price: 57.5,
  prevClose: 56.5,
  dayChangePct: 0.84,
  pnlPct: 4.13,
  marketValue: 5750,
  stopLoss: null,
  takeProfit: null,
  stopRuleId: null,
  takeRuleId: null,
  stopState: 'normal',
  takeState: 'normal',
  alertState: 'normal',
  portfolioBacked: true,
  portfolioSymbol: '688112',
  portfolioMarket: 'cn',
  pendingImport: false,
};

const realAccount: PortfolioAccountSnapshot = {
  accountId: 99,
  accountName: '真实账户',
  market: 'cn',
  baseCurrency: 'CNY',
  asOf: '2026-12-14',
  costMethod: 'fifo',
  totalCash: 10000,
  totalMarketValue: 5750,
  totalEquity: 15750,
  realizedPnl: 0,
  unrealizedPnl: 228,
  feeTotal: 0,
  taxTotal: 0,
  fxStale: false,
  positions: [],
};

function makeOverview(overrides: Partial<HoldingsOverview> = {}): HoldingsOverview {
  return {
    accountId: 7,
    account: null,
    positions: [],
    holdings: [],
    realHoldings: [realHolding],
    byCode: new Map([[realHolding.code, realHolding]]),
    loading: false,
    error: null,
    summary: { count: 0, dayChangePct: null, pnlPct: null, alertCount: 0, marketValue: 0 },
    realSummary: { count: 1, dayChangePct: 0.84, pnlPct: 4.13, alertCount: 0, marketValue: 5750 },
    realAccount,
    realAccountId: 99,
    realAccountReady: true,
    refresh: vi.fn().mockResolvedValue(undefined),
    thresholds: new Map(),
    triggers: [],
    unreadAlertCount: 0,
    markAlertsRead: vi.fn(),
    ...overrides,
  };
}

import { HoldingsSummaryBar } from '../HoldingsSummaryBar';

describe('HoldingsSummaryBar 新增持仓入口', () => {
  beforeEach(() => {
    tradeDialogProps.current = null;
    lockedTradeDialogProps.current = null;
    vi.clearAllMocks();
  });

  it('账户就绪时「新增持仓」走 portfolio 记账弹窗的 new 模式（新增卡片才有平仓/做T）', async () => {
    render(<HoldingsSummaryBar overview={makeOverview()} defaultOpen />);

    fireEvent.click(screen.getByRole('button', { name: '新增持仓' }));

    await waitFor(() => expect(screen.getByTestId('trade-dialog-stub')).toBeInTheDocument());
    expect(tradeDialogProps.current).toMatchObject({
      open: true,
      accountId: 99,
      mode: 'new',
      holding: null,
    });
  });

  it('账户未就绪时不显示「新增持仓」，引导创建账户', () => {
    render(
      <HoldingsSummaryBar
        overview={makeOverview({
          realAccountReady: false,
        })}
        defaultOpen
      />,
    );
    expect(screen.queryByRole('button', { name: '新增持仓' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '创建账户' })).toBeInTheDocument();
  });

  it('portfolioBacked 的持仓卡片显示平仓/做T/增仓', () => {
    render(<HoldingsSummaryBar overview={makeOverview()} defaultOpen />);
    const actions = screen.getByTestId('holding-row-actions-688112');
    expect(actions.textContent).toContain('平仓');
    expect(actions.textContent).toContain('做T');
    expect(actions.textContent).toContain('增仓');
  });

  it('pendingImport（仅盯盘标记买入）卡片同样有平仓/做T/增仓，点击走盯盘账本弹窗', async () => {
    const pending: HoldingView = {
      ...realHolding,
      code: '002696',
      symbol: '002696',
      name: '百洋股份',
      portfolioBacked: false,
      portfolioSymbol: null,
      portfolioMarket: null,
      pendingImport: true,
      lockedStockId: 7,
    };
    render(
      <HoldingsSummaryBar
        overview={makeOverview({
          realHoldings: [pending],
          byCode: new Map([[pending.code, pending]]),
        })}
        defaultOpen
      />,
    );
    const actions = screen.getByTestId('holding-row-actions-002696');
    expect(actions.textContent).toContain('平仓');
    expect(actions.textContent).toContain('做T');
    expect(actions.textContent).toContain('增仓');

    const closeBtn = Array.from(actions.querySelectorAll('button')).find((b) => b.textContent === '平仓')!;
    fireEvent.click(closeBtn);
    await waitFor(() => expect(screen.getByTestId('locked-trade-dialog-stub')).toBeInTheDocument());
    expect(lockedTradeDialogProps.current).toMatchObject({
      open: true,
      mode: 'close',
      holding: expect.objectContaining({ code: '002696', pendingImport: true }),
    });
  });

  it('数量与可用一致时只显示一次数量，部分可用时补充可用数量', () => {
    const { rerender } = render(<HoldingsSummaryBar overview={makeOverview()} defaultOpen />);
    expect(screen.getByText('数量 · 全部可用')).toBeInTheDocument();
    expect(screen.queryByText('可用 100')).not.toBeInTheDocument();

    const partial: HoldingView = { ...realHolding, quantity: 200, availableQuantity: 100 };
    rerender(
      <HoldingsSummaryBar
        overview={makeOverview({ realHoldings: [partial], byCode: new Map([[partial.code, partial]]) })}
        defaultOpen
      />,
    );
    expect(screen.getByText('数量 / 可用')).toBeInTheDocument();
    expect(screen.getByText('可用 100')).toBeInTheDocument();
  });

  it('浮盈磁贴同框显示总盈亏金额 = (现价−成本)×数量', () => {
    render(<HoldingsSummaryBar overview={makeOverview()} defaultOpen />);
    // fixture: avgCost=55.22, price=57.5, quantity=100 → (57.5-55.22)*100 = +228.00
    const pnl = screen.getByTestId('holding-pnl-amount-688112');
    expect(pnl.textContent).toBe('+228.00');
  });

  it('总盈亏金额为负时用负号且归绿（A股跌绿）', () => {
    const loss: HoldingView = { ...realHolding, avgCost: 60, price: 55, pnlPct: -8.33 };
    render(<HoldingsSummaryBar overview={makeOverview({ realHoldings: [loss], byCode: new Map([[loss.code, loss]]) })} defaultOpen />);
    // (55-60)*100 = -500.00
    const pnl = screen.getByTestId('holding-pnl-amount-688112');
    expect(pnl.textContent).toBe('-500.00');
    expect(pnl.className).toContain('text-holding-down');
  });
});
