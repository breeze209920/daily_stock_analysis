/**
 * 人工下单票单测：字段联动、智能推荐、快捷数量与校验提示。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ManualOrderTicket } from '../ManualOrderTicket';
import type { SimOrderAdvice } from '../../../api/sim';

const { getAccountMock, orderAdviceMock } = vi.hoisted(() => ({
  getAccountMock: vi.fn(),
  orderAdviceMock: vi.fn(),
}));

vi.mock('../../../api/sim', () => ({
  simApi: {
    getAccount: getAccountMock,
    orderAdvice: orderAdviceMock,
  },
}));

// 自动补全内部依赖股票索引加载，这里退化为普通输入框（组件契约不变）
vi.mock('../../StockAutocomplete/StockAutocomplete', () => ({
  StockAutocomplete: ({
    value,
    onChange,
    placeholder,
  }: {
    value: string;
    onChange: (value: string) => void;
    placeholder?: string;
  }) => (
    <input
      aria-label="标的（代码/名称）"
      placeholder={placeholder}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  ),
}));

const advice = (over: Partial<SimOrderAdvice> = {}): SimOrderAdvice => ({
  ok: true,
  errors: [],
  warnings: [],
  recommendedOrderType: 'market',
  recommendedQuantity: 1900,
  reasons: ['波动温和且金额占比正常，市价单可保证即时成交'],
  estimatedNotional: 10_000,
  estimatedFee: 3,
  referencePrice: 10,
  limitBand: { limitRate: 0.1, upper: 11, lower: 9, basis: 'prev_close' },
  checks: {},
  marketAvailable: true,
  holdingQuantity: 0,
  availableCash: 100_000,
  ...over,
});

interface HarnessProps {
  side?: 'buy' | 'sell';
  orderType?: 'market' | 'limit';
  quantity?: string;
  limitPrice?: string;
  positions?: Array<{ symbol: string; quantity: number }>;
}

const renderTicket = (props: HarnessProps = {}) => {
  const state = {
    symbol: '600519',
    side: props.side ?? ('buy' as const),
    orderType: props.orderType ?? ('market' as const),
    quantity: props.quantity ?? '100',
    limitPrice: props.limitPrice ?? '',
    reason: '',
  };
  const onSubmit = vi.fn();
  const view = render(
    <ManualOrderTicket
      accountId={1}
      symbol={state.symbol}
      onSymbolChange={vi.fn()}
      side={state.side}
      onSideChange={vi.fn()}
      orderType={state.orderType}
      onOrderTypeChange={vi.fn()}
      quantity={state.quantity}
      onQuantityChange={vi.fn()}
      limitPrice={state.limitPrice}
      onLimitPriceChange={vi.fn()}
      reason={state.reason}
      onReasonChange={vi.fn()}
      positions={(props.positions ?? []) as never}
      onSubmit={onSubmit}
    >
      <button type="button">撮合挂单</button>
    </ManualOrderTicket>,
  );
  return { ...view, onSubmit };
};

describe('ManualOrderTicket', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getAccountMock.mockResolvedValue({ cashAvailable: 100_000, cashFrozen: 0 });
    orderAdviceMock.mockResolvedValue(advice());
  });

  it('renders the ticket fields, honouring children and limiting the price field to limit orders', async () => {
    renderTicket();
    expect(screen.getByLabelText('标的（代码/名称）')).toBeTruthy();
    expect(screen.getByText('提交买入委托')).toBeTruthy();
    expect(screen.getByText('撮合挂单')).toBeTruthy();
    expect(screen.queryByText('限价（必填）')).toBeNull();
    expect(screen.getByText('全仓')).toBeTruthy();
    expect(screen.getByText('半仓')).toBeTruthy();
    for (const preset of ['100 股', '200 股', '500 股', '1000 股']) {
      expect(screen.getByText(preset)).toBeTruthy();
    }
    await waitFor(() => expect(orderAdviceMock).toHaveBeenCalled());
  });

  it('shows the limit price field only for limit orders and blocks submit when it is empty', async () => {
    renderTicket({ orderType: 'limit', limitPrice: '' });
    expect(screen.getByText('限价（必填）')).toBeTruthy();

    fireEvent.click(screen.getByText('提交买入委托'));
    expect(screen.getByRole('alert').textContent).toContain('限价单必须填写委托价');
  });

  it('surfaces advisor errors and blocks submission', async () => {
    orderAdviceMock.mockResolvedValue(
      advice({ ok: false, errors: ['可用资金不足：需要 10000.30 元，可用 5000.00 元'] }),
    );
    renderTicket({ quantity: '1000' });
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('可用资金不足'),
    );
    fireEvent.click(screen.getByText('提交买入委托'));
    expect(screen.queryByText('撮合挂单')).toBeTruthy();
  });

  it('offers a one-click switch to the recommended order type', async () => {
    orderAdviceMock.mockResolvedValue(
      advice({ recommendedOrderType: 'limit', reasons: ['当日波动较大，推荐限价单'] }),
    );
    renderTicket({ orderType: 'market' });
    await waitFor(() => expect(screen.getByText('建议改限价')).toBeTruthy());
    expect(screen.getByText(/当日波动较大/)).toBeTruthy();
  });

  it('renders advisor warnings without blocking a valid order', async () => {
    orderAdviceMock.mockResolvedValue(
      advice({ warnings: ['本单将占用可用资金 60%，注意单一标的集中度'] }),
    );
    const { onSubmit } = renderTicket({ quantity: '1000' });
    await waitFor(() => expect(screen.getByText(/集中度/)).toBeTruthy());
    fireEvent.click(screen.getByText('提交买入委托'));
    expect(onSubmit).toHaveBeenCalled();
  });

  it('sizes quantity by cash for buys and by position for sells', async () => {
    const buyState: string[] = [];
    render(
      <ManualOrderTicket
        accountId={1}
        symbol="600519"
        onSymbolChange={vi.fn()}
        side="buy"
        onSideChange={vi.fn()}
        orderType="market"
        onOrderTypeChange={vi.fn()}
        quantity="100"
        onQuantityChange={(value) => buyState.push(value)}
        limitPrice=""
        onLimitPriceChange={vi.fn()}
        reason=""
        onReasonChange={vi.fn()}
        positions={[]}
        onSubmit={vi.fn()}
      />,
    );
    await waitFor(() => expect(getAccountMock).toHaveBeenCalled());
    // 可用 10 万、现价 10 元 → 全仓 10000 股（对齐整手）
    fireEvent.click(screen.getByText('全仓'));
    await waitFor(() => expect(buyState[buyState.length - 1]).toBe('10000'));

    const sellState: string[] = [];
    render(
      <ManualOrderTicket
        accountId={1}
        symbol="600519"
        onSymbolChange={vi.fn()}
        side="sell"
        onSideChange={vi.fn()}
        orderType="market"
        onOrderTypeChange={vi.fn()}
        quantity="100"
        onQuantityChange={(value) => sellState.push(value)}
        limitPrice=""
        onLimitPriceChange={vi.fn()}
        reason=""
        onReasonChange={vi.fn()}
        positions={[{ symbol: '600519', quantity: 1500 } as never]}
        onSubmit={vi.fn()}
      />,
    );
    fireEvent.click(screen.getAllByText('半仓')[1]);
    await waitFor(() => expect(sellState[sellState.length - 1]).toBe('700'));
  });
});
