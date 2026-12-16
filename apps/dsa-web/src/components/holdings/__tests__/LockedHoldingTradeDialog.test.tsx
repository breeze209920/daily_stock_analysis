import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LockedHoldingTradeDialog } from '../LockedHoldingTradeDialog';
import type { HoldingView } from '../../../hooks/useHoldingsOverview';

const { unlockStock, addTransaction } = vi.hoisted(() => ({
  unlockStock: vi.fn(),
  addTransaction: vi.fn(),
}));

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: { unlockStock, addTransaction },
}));

function makeHolding(overrides: Partial<HoldingView> = {}): HoldingView {
  return {
    source: 'real',
    lockedStockId: 7,
    code: '002696',
    symbol: '002696',
    name: '百洋股份',
    quantity: 1000,
    availableQuantity: 1000,
    avgCost: 7.57,
    price: 6.57,
    prevClose: 6.77,
    dayChangePct: -3.1,
    pnlPct: -13.21,
    marketValue: 6570,
    stopLoss: null,
    takeProfit: null,
    stopRuleId: null,
    takeRuleId: null,
    stopState: 'normal',
    takeState: 'normal',
    alertState: 'normal',
    portfolioBacked: false,
    portfolioSymbol: null,
    portfolioMarket: null,
    pendingImport: true,
    ...overrides,
  };
}

function changeNumber(labelRegex: RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(labelRegex), { target: { value } });
}

describe('LockedHoldingTradeDialog 盯盘账本交易', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    unlockStock.mockResolvedValue({ success: true });
    addTransaction.mockResolvedValue({ success: true });
  });

  it('平仓走 unlockStock，结算价取输入，回调 onDone/onClose', async () => {
    const onDone = vi.fn();
    const onClose = vi.fn();
    render(<LockedHoldingTradeDialog open holding={makeHolding()} mode="close" onClose={onClose} onDone={onDone} />);

    changeNumber(/结算价/, '6.60');
    fireEvent.click(screen.getByText('确认平仓'));

    await waitFor(() => expect(unlockStock).toHaveBeenCalledWith(7, 6.6));
    expect(onDone).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it('增仓走 addTransaction(buy)', async () => {
    render(<LockedHoldingTradeDialog open holding={makeHolding()} mode="add" onClose={vi.fn()} onDone={vi.fn()} />);

    changeNumber(/增仓数量/, '500');
    changeNumber(/增仓价/, '6.50');
    fireEvent.click(screen.getByText('确认增仓'));

    await waitFor(() => expect(addTransaction).toHaveBeenCalledWith(
      7,
      expect.objectContaining({ transaction_type: 'buy', volume: 500, price: 6.5 }),
    ));
  });

  it('做T先卖后买同数量，两笔均落账', async () => {
    render(<LockedHoldingTradeDialog open holding={makeHolding()} mode="t0" onClose={vi.fn()} onDone={vi.fn()} />);

    changeNumber(/做T数量/, '300');
    changeNumber(/卖出价/, '6.80');
    changeNumber(/买回价/, '6.40');
    fireEvent.click(screen.getByText('确认做T'));

    await waitFor(() => expect(addTransaction).toHaveBeenCalledTimes(2));
    expect(addTransaction).toHaveBeenNthCalledWith(1, 7, expect.objectContaining({ transaction_type: 'sell', volume: 300, price: 6.8 }));
    expect(addTransaction).toHaveBeenNthCalledWith(2, 7, expect.objectContaining({ transaction_type: 'buy', volume: 300, price: 6.4 }));
  });

  it('无 lockedStockId 时拒绝交易并提示', async () => {
    render(
      <LockedHoldingTradeDialog
        open holding={makeHolding({ lockedStockId: null })} mode="close"
        onClose={vi.fn()} onDone={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText('确认平仓'));
    await waitFor(() => expect(screen.getByText(/无关联的盯盘记录/)).toBeTruthy());
    expect(unlockStock).not.toHaveBeenCalled();
  });
});
