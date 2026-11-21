import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Modal, notification } from '../../common';
import { TransactionLedgerModal } from '../TransactionLedgerModal';
import type { LockedStock } from '../../../api/lockedStocks';
import { addPriceAlert, getStockPriceAlerts, removePriceAlert } from '../../../hooks/usePriceAlert';

// antd 响应式组件依赖 matchMedia
if (!window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
}

const { getTransactionsMock, addTransactionMock } = vi.hoisted(() => ({
  getTransactionsMock: vi.fn(),
  addTransactionMock: vi.fn(),
}));

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: {
    getTransactions: getTransactionsMock,
    addTransaction: addTransactionMock,
  },
}));

vi.mock('../../../hooks/usePriceAlert', async () => {
  const actual = await import('../../../hooks/usePriceAlert');
  return {
    ...actual,
    addPriceAlert: vi.fn(),
    getStockPriceAlerts: vi.fn(() => []),
    removePriceAlert: vi.fn(),
  };
});

const STOCK: LockedStock = {
  id: 1,
  code: '600519',
  name: '贵州茅台',
  locked_at: '2026-07-01T00:00:00',
  lock_price: 1500,
  buy_price: 1400,
  volume: 100,
  status: 'active',
  priority: 'N1',
  total_realized_pnl: 500,
  total_fee: 12.5,
  buy_fee: 5,
  created_at: '2026-07-01T00:00:00',
  updated_at: '2026-07-01T00:00:00',
};

describe('TransactionLedgerModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getTransactionsMock.mockResolvedValue({ success: true, data: [] });
  });

  const baseProps = {
    visible: true,
    stock: STOCK,
    onClose: vi.fn(),
    onSuccess: vi.fn(),
    currentPrice: 1520,
  };

  it('渲染对账明细标题与持仓摘要', async () => {
    render(<TransactionLedgerModal {...baseProps} />);
    expect(screen.getByText(/贵州茅台 \(600519\) - T0多段式对账明细/)).toBeInTheDocument();
    await waitFor(() => {
      expect(getTransactionsMock).toHaveBeenCalledWith(1);
    });
    // 清仓按钮
    expect(screen.getByRole('button', { name: /清仓卖出了结/ })).toBeInTheDocument();
  });

  it('手续费自动计算：买入不收印花税', async () => {
    render(<TransactionLedgerModal {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/贵州茅台 \(600519\) - T0多段式对账明细/)).toBeInTheDocument();
    });
    // combobox[0]=提醒方向，combobox[1]=操作类型
    fireEvent.change(screen.getAllByRole('combobox')[1], { target: { value: 'buy' } });
    fireEvent.change(screen.getAllByPlaceholderText('价格')[0], { target: { value: '100' } });
    fireEvent.change(screen.getAllByPlaceholderText('数量')[0], { target: { value: '100' } });
    // 佣金 max(5, 10000*0.00025)=5，过户费 0.1 → 5.10
    await waitFor(() => {
      expect(screen.getAllByPlaceholderText('手续费')[0]).toHaveValue(5.1);
    });
  });

  it('手续费自动计算：卖出加印花税', async () => {
    render(<TransactionLedgerModal {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/贵州茅台 \(600519\) - T0多段式对账明细/)).toBeInTheDocument();
    });
    fireEvent.change(screen.getAllByRole('combobox')[1], { target: { value: 'sell' } });
    fireEvent.change(screen.getAllByPlaceholderText('价格')[0], { target: { value: '10000' } });
    fireEvent.change(screen.getAllByPlaceholderText('数量')[0], { target: { value: '1000' } });
    // 佣金 max(5, 1e7*0.00025)=2500，过户费 100，印花税 5000 → 7600
    await waitFor(() => {
      expect(screen.getAllByPlaceholderText('手续费')[0]).toHaveValue(7600);
    });
  });

  it('记录流水成功后刷新列表并通知父组件', async () => {
    addTransactionMock.mockResolvedValue({ success: true, data: {} });
    const successSpy = vi.spyOn(notification, 'success');
    render(<TransactionLedgerModal {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/贵州茅台 \(600519\) - T0多段式对账明细/)).toBeInTheDocument();
    });

    fireEvent.change(screen.getAllByRole('combobox')[1], { target: { value: 'buy' } });
    fireEvent.change(screen.getAllByPlaceholderText('价格')[0], { target: { value: '100' } });
    fireEvent.change(screen.getAllByPlaceholderText('数量')[0], { target: { value: '10' } });
    fireEvent.click(screen.getByRole('button', { name: /记录流水/ }));

    await waitFor(() => {
      expect(addTransactionMock).toHaveBeenCalledWith(1, expect.objectContaining({
        transaction_type: 'buy',
        price: 100,
        volume: 10,
      }));
    });
    expect(successSpy).toHaveBeenCalled();
    expect(baseProps.onSuccess).toHaveBeenCalled();
    successSpy.mockRestore();
  });

  it('添加目标价提醒并展示在列表中', async () => {
    const addSpy = vi.mocked(addPriceAlert);
    render(<TransactionLedgerModal {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/贵州茅台 \(600519\) - T0多段式对账明细/)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByPlaceholderText(/目标价（现价/), { target: { value: '1600' } });
    fireEvent.click(screen.getByRole('button', { name: /添加提醒/ }));

    await waitFor(() => {
      expect(addSpy).toHaveBeenCalledWith(expect.objectContaining({
        stockCode: '600519',
        targetPrice: 1600,
        direction: 'above',
      }));
    });
  });

  it('无效目标价提示错误', async () => {
    const errorSpy = vi.spyOn(notification, 'error');
    render(<TransactionLedgerModal {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/贵州茅台 \(600519\) - T0多段式对账明细/)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByPlaceholderText(/目标价（现价/), { target: { value: '0' } });
    fireEvent.click(screen.getByRole('button', { name: /添加提醒/ }));
    await waitFor(() => {
      expect(errorSpy).toHaveBeenCalledWith({ message: '请输入有效目标价' });
    });
    errorSpy.mockRestore();
  });

  it('清仓卖出了结：确认后提交卖出并解锁', async () => {
    const confirmSpy = vi.spyOn(Modal, 'confirm').mockImplementation((config: any) => {
      config.onOk?.();
      return {} as any;
    });
    addTransactionMock.mockResolvedValue({ success: true, data: {} });
    render(<TransactionLedgerModal {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/贵州茅台 \(600519\) - T0多段式对账明细/)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /清仓卖出了结/ }));
    await waitFor(() => {
      expect(addTransactionMock).toHaveBeenCalledWith(1, expect.objectContaining({
        transaction_type: 'sell',
        volume: 100,
        price: 1520,
        notes: '清仓卖出了结',
      }));
    });
    expect(baseProps.onSuccess).toHaveBeenCalled();
    confirmSpy.mockRestore();
  });

  it('已平仓股票展示结算总盈亏（含费用，不重复扣）', async () => {
    render(<TransactionLedgerModal {...baseProps} stock={{ ...STOCK, status: 'unlocked', volume: 0, total_realized_pnl: 1000, buy_fee: 20 }} />);
    await waitFor(() => {
      expect(screen.getByText(/贵州茅台 \(600519\) - T0多段式对账明细/)).toBeInTheDocument();
    });
    // 结算总盈亏 = 1000 - 20 = 980
    expect(screen.getByText(/\+CNY 980\.00/)).toBeInTheDocument();
    expect(screen.getByText(/结算总盈亏（含费用）/)).toBeInTheDocument();
  });

  it('清仓失败展示错误通知', async () => {
    const confirmSpy = vi.spyOn(Modal, 'confirm').mockImplementation((config: any) => {
      config.onOk?.();
      return {} as any;
    });
    const errorSpy = vi.spyOn(notification, 'error');
    addTransactionMock.mockRejectedValue({ response: { data: { detail: '持仓已锁定' } } });
    render(<TransactionLedgerModal {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/贵州茅台 \(600519\) - T0多段式对账明细/)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /清仓卖出了结/ }));
    await waitFor(() => {
      expect(errorSpy).toHaveBeenCalledWith(expect.objectContaining({
        message: '清仓失败',
        description: '持仓已锁定',
      }));
    });
    confirmSpy.mockRestore();
    errorSpy.mockRestore();
  });

  it('删除目标价提醒', async () => {
    vi.mocked(getStockPriceAlerts).mockReturnValue([
      { id: 'a1', stockCode: '600519', targetPrice: 1600, direction: 'above', createdAt: Date.now() },
    ]);
    render(<TransactionLedgerModal {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/上穿 1600.00/)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByTitle('删除提醒'));
    expect(removePriceAlert).toHaveBeenCalledWith('a1');
  });
});
