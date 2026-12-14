import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { StopLossTakeProfitDialog } from '../StopLossTakeProfitDialog';
import type { HoldingView } from '../../../hooks/useHoldingsOverview';

const { createRule, updateRule, disableRule } = vi.hoisted(() => ({
  createRule: vi.fn(),
  updateRule: vi.fn(),
  disableRule: vi.fn(),
}));

vi.mock('../../../api/alerts', () => ({
  alertsApi: { createRule, updateRule, disableRule },
}));

function makeHolding(overrides: Partial<HoldingView> = {}): HoldingView {
  return {
    source: 'sim',
    lockedStockId: null,
    code: '600519',
    symbol: '600519',
    name: '贵州茅台',
    quantity: 200,
    availableQuantity: 200,
    avgCost: 10,
    price: 10.5,
    prevClose: 10.4,
    dayChangePct: 0.96,
    pnlPct: 5,
    marketValue: 2100,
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
    ...overrides,
  };
}

function renderDialog(holding: HoldingView, onDone = vi.fn(), onClose = vi.fn()) {
  render(<StopLossTakeProfitDialog open onClose={onClose} holding={holding} onDone={onDone} />);
  return { onDone, onClose };
}

describe('StopLossTakeProfitDialog', () => {
  beforeEach(() => {
    createRule.mockReset().mockResolvedValue({});
    updateRule.mockReset().mockResolvedValue({});
    disableRule.mockReset().mockResolvedValue({});
  });

  it('首次设置时创建止损/止盈两条 price_cross 规则，并提示不会自动卖出', async () => {
    const { onDone, onClose } = renderDialog(makeHolding());

    expect(screen.getByText(/不会自动卖出/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('止损价（跌破提醒）'), { target: { value: '9.5' } });
    fireEvent.change(screen.getByLabelText('止盈价（突破提醒）'), { target: { value: '12' } });
    fireEvent.click(screen.getByText('保存阈值'));

    await waitFor(() => expect(createRule).toHaveBeenCalledTimes(2));
    expect(createRule).toHaveBeenCalledWith(
      expect.objectContaining({
        name: '持仓止损-600519',
        targetScope: 'single_symbol',
        target: '600519',
        alertType: 'price_cross',
        parameters: { direction: 'below', price: 9.5 },
      }),
    );
    expect(createRule).toHaveBeenCalledWith(
      expect.objectContaining({
        name: '持仓止盈-600519',
        parameters: { direction: 'above', price: 12 },
      }),
    );
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(onClose).toHaveBeenCalled();
  });

  it('已有规则时原位更新，不重复创建', async () => {
    renderDialog(makeHolding({ stopLoss: 9.5, stopRuleId: 11 }));

    const input = screen.getByLabelText('止损价（跌破提醒）') as HTMLInputElement;
    expect(input.value).toBe('9.50');

    fireEvent.change(input, { target: { value: '9.2' } });
    fireEvent.click(screen.getByText('保存阈值'));

    await waitFor(() => expect(updateRule).toHaveBeenCalledTimes(1));
    expect(updateRule).toHaveBeenCalledWith(
      11,
      expect.objectContaining({
        name: '持仓止损-600519',
        enabled: true,
        parameters: { direction: 'below', price: 9.2 },
      }),
    );
    expect(createRule).not.toHaveBeenCalled();
  });

  it('清空输入时停用已有规则，而不是删除或重建', async () => {
    renderDialog(makeHolding({ stopLoss: 9.5, stopRuleId: 11 }));

    fireEvent.change(screen.getByLabelText('止损价（跌破提醒）'), { target: { value: '' } });
    fireEvent.click(screen.getByText('保存阈值'));

    await waitFor(() => expect(disableRule).toHaveBeenCalledWith(11));
    expect(createRule).not.toHaveBeenCalled();
    expect(updateRule).not.toHaveBeenCalled();
  });

  it('两项都为空且没有历史规则时不发起请求', async () => {
    renderDialog(makeHolding());

    fireEvent.click(screen.getByText('保存阈值'));

    expect(await screen.findByText('请至少填写止损价或止盈价')).toBeInTheDocument();
    expect(createRule).not.toHaveBeenCalled();
  });
});
