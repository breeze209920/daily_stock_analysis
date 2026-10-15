import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { simApi } from '../../../api/sim';
import type { SimOrder } from '../../../types/sim';
import { SimTradingPanel } from '../SimTradingPanel';

vi.mock('../../../api/sim', () => ({
  simApi: {
    listPositions: vi.fn().mockResolvedValue([]),
    listOrders: vi.fn().mockResolvedValue([]),
    listTrades: vi.fn().mockResolvedValue([]),
    cancelOrder: vi.fn().mockResolvedValue({}),
  },
}));

const makeOrder = (overrides: Partial<SimOrder> = {}): SimOrder => ({
  id: 1,
  accountId: 1,
  symbol: '600519',
  name: '贵州茅台',
  market: 'cn',
  side: 'buy',
  orderType: 'market',
  quantity: 100,
  limitPrice: 0,
  referencePrice: 1500,
  quantityFilled: 100,
  avgFillPrice: 1500,
  fee: 5,
  realizedPnl: 0,
  status: 'filled',
  source: 'manual',
  strategyId: null,
  reason: '人工建仓',
  errorMessage: '',
  createdAt: '2026-10-15T02:00:00Z',
  updatedAt: '2026-10-15T02:00:00Z',
  filledAt: '2026-10-15T02:00:00Z',
  manualUndoEligible: true,
  manualUndoDeadline: new Date(Date.now() + 120_000).toISOString(),
  manualUndoRemainingSeconds: 120,
  ...overrides,
});

const renderPanel = () =>
  render(
    <MemoryRouter>
      <SimTradingPanel accountId={1} accountName="测试账户" onChanged={vi.fn()} />
    </MemoryRouter>,
  );

describe('SimTradingPanel 撤销建仓', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(simApi.listPositions).mockResolvedValue([]);
    vi.mocked(simApi.listOrders).mockResolvedValue([]);
    vi.mocked(simApi.listTrades).mockResolvedValue([]);
    vi.mocked(simApi.cancelOrder).mockResolvedValue({} as SimOrder);
  });

  it('人工买入已成交且在窗口内 → 显示「撤销建仓」按钮，点击调用 cancelOrder 并刷新', async () => {
    vi.mocked(simApi.listOrders).mockResolvedValue([makeOrder()]);
    renderPanel();

    fireEvent.click(await screen.findByRole('tab', { name: /委托记录/ }));

    const undoButton = await screen.findByRole('button', { name: /撤销建仓/ });
    expect(undoButton).toBeTruthy();

    fireEvent.click(undoButton);
    await waitFor(() => expect(vi.mocked(simApi.cancelOrder)).toHaveBeenCalledWith(1, 1));
    // 成功后刷新订单（首次加载 + 撤单后刷新）
    await waitFor(() => expect(vi.mocked(simApi.listOrders).mock.calls.length).toBeGreaterThan(1));
  });

  it('超窗（deadline 已过）→ 不渲染「撤销建仓」按钮', async () => {
    vi.mocked(simApi.listOrders).mockResolvedValue([
      makeOrder({
        manualUndoEligible: false,
        manualUndoDeadline: new Date(Date.now() - 60_000).toISOString(),
        manualUndoRemainingSeconds: 0,
      }),
    ]);
    renderPanel();

    fireEvent.click(await screen.findByRole('tab', { name: /委托记录/ }));
    // 等订单行渲染出来（状态标签「已成交」只在委托记录出现）
    await screen.findByText('已成交');

    expect(screen.queryByRole('button', { name: /撤销建仓/ })).toBeNull();
  });

  it('已撤销建仓的单 → 状态标记「已撤销建仓」并在说明列显示撤销原因', async () => {
    const detail = '10 分钟内撤销建仓：回滚 700/1000 股；差额 300 股在窗口内已被卖出，不回滚';
    vi.mocked(simApi.listOrders).mockResolvedValue([
      makeOrder({
        status: 'cancelled',
        quantityFilled: 0,
        avgFillPrice: 0,
        fee: 0,
        filledAt: null,
        manualUndoEligible: false,
        manualUndoDeadline: null,
        manualUndoRemainingSeconds: 0,
        undoReverted: true,
        undoDetail: detail,
      }),
    ]);
    renderPanel();

    fireEvent.click(await screen.findByRole('tab', { name: /委托记录/ }));

    expect(await screen.findByText('已撤销建仓')).toBeTruthy();
    expect(screen.getByText(detail)).toBeTruthy();
    // 已撤销的单不再提供撤销/撤单入口
    expect(screen.queryByRole('button', { name: /撤销建仓/ })).toBeNull();
  });
});
