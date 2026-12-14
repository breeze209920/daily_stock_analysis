import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { HoldingsOverview, HoldingView } from '../../../hooks/useHoldingsOverview';
import type { PortfolioAccountSnapshot } from '../../../types/portfolio';

const { lockModalProps } = vi.hoisted(() => ({ lockModalProps: { current: null as Record<string, unknown> | null } }));

// 用轻量 stub 替换懒加载的真实弹窗，验证「新增持仓」路口与「标记已买入」同一个弹窗/同一组 props
vi.mock('../../lockedStocks/StockLockActionModal', () => ({
  StockLockActionModal: (props: Record<string, unknown>) => {
    lockModalProps.current = props;
    return <div data-testid="lock-modal-stub">手动录入锁定弹窗</div>;
  },
}));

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

function makeOverview(): HoldingsOverview {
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
  };
}

import { HoldingsSummaryBar } from '../HoldingsSummaryBar';

describe('HoldingsSummaryBar 新增持仓入口一致性', () => {
  beforeEach(() => {
    lockModalProps.current = null;
    vi.clearAllMocks();
  });

  it('「新增持仓」打开标记已买入同款弹窗的手动录入模式，而非 portfolio 记账弹窗', async () => {
    render(<HoldingsSummaryBar overview={makeOverview()} defaultOpen />);

    fireEvent.click(screen.getByRole('button', { name: '新增持仓' }));

    expect(await screen.findByTestId('lock-modal-stub')).toBeInTheDocument();
    expect(lockModalProps.current).toMatchObject({
      visible: true,
      stockCode: '',
      stockName: '',
      allowManualEntry: true,
    });
  });
});
