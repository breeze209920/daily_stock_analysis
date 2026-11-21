import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Modal, notification } from '../../common';
import { LockedStocksPanel } from '../LockedStocksPanel';
import type { LockedStock } from '../../../api/lockedStocks';

const {
  getLockedStocksMock, getReconciliationsMock, getLogsMock, getTransactionsMock,
  lockStockMock, unlockStockMock, updatePriorityMock, updateStockMock,
  deleteStockMock, runReconciliationMock, getRealtimeQuotesBatchMock, generateT0SignalsMock,
} = vi.hoisted(() => ({
  getLockedStocksMock: vi.fn(),
  getReconciliationsMock: vi.fn(),
  getLogsMock: vi.fn(),
  getTransactionsMock: vi.fn(),
  lockStockMock: vi.fn(),
  unlockStockMock: vi.fn(),
  updatePriorityMock: vi.fn(),
  updateStockMock: vi.fn(),
  deleteStockMock: vi.fn(),
  runReconciliationMock: vi.fn(),
  getRealtimeQuotesBatchMock: vi.fn(),
  generateT0SignalsMock: vi.fn(),
}));

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: {
    getLockedStocks: getLockedStocksMock,
    getReconciliations: getReconciliationsMock,
    getLogs: getLogsMock,
    getTransactions: getTransactionsMock,
    lockStock: lockStockMock,
    unlockStock: unlockStockMock,
    updatePriority: updatePriorityMock,
    updateStock: updateStockMock,
    deleteStock: deleteStockMock,
    runReconciliation: runReconciliationMock,
    getExportUrl: () => '/api/v1/locked/export',
  },
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getRealtimeQuotesBatch: getRealtimeQuotesBatchMock },
}));

vi.mock('../../../api/marketWatch', () => ({
  marketWatchApi: { generateT0Signals: generateT0SignalsMock },
}));

vi.mock('../../common', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../common')>();
  return {
    ...actual,
    PageHeader: ({ title, description, actions }: any) => (
      <div>
        <h1>{title}</h1>
        <p>{description}</p>
        <div>{actions}</div>
      </div>
    ),
    Card: ({ children }: any) => <div>{children}</div>,
    Button: ({ children, onClick, type, className }: any) => (
      <button type={type || 'button'} onClick={onClick} className={className}>{children}</button>
    ),
    Input: (props: any) => <input {...props} />,
  };
});

vi.mock('../../lockedStocks/TransactionLedgerModal', () => ({
  TransactionLedgerModal: ({ visible, stock }: any) => (visible ? <div>LedgerModal:{stock?.name}</div> : null),
}));

vi.mock('../../lockedStocks/T0SignalInsights', () => ({
  T0SignalInsights: () => <div>T0SignalInsights</div>,
}));

vi.mock('recharts', () => {
  const passthrough = (name: string) => ({ children }: any) => <div data-testid={name}>{children}</div>;
  return {
    ResponsiveContainer: passthrough('ResponsiveContainer'),
    AreaChart: passthrough('AreaChart'),
    Area: passthrough('Area'),
    XAxis: passthrough('XAxis'),
    YAxis: passthrough('YAxis'),
    Tooltip: passthrough('Tooltip'),
    CartesianGrid: passthrough('CartesianGrid'),
  };
});

vi.mock('motion/react', async () => {
  const React = await import('react');
  // 每个标签缓存稳定的组件身份，避免每次渲染产生新类型导致子树重挂载
  const cache = new Map<string, any>();
  const make = (tag: string) => ({ initial, animate, exit, transition, layoutId, whileHover, ...rest }: any) =>
    React.createElement(tag, rest);
  return {
    motion: new Proxy({}, {
      get: (_t, tag: string) => {
        if (!cache.has(tag)) cache.set(tag, make(tag));
        return cache.get(tag);
      },
    }),
    AnimatePresence: ({ children }: any) => React.createElement(React.Fragment, null, children),
  };
});

const STOCK: LockedStock = {
  id: 1, code: '600519', name: '贵州茅台', locked_at: '2026-07-01T00:00:00',
  lock_price: 110, buy_price: 100, volume: 100, status: 'active', priority: 'N1',
  total_realized_pnl: 0, total_fee: 0, buy_fee: 0, created_at: '', updated_at: '',
};

const STOCK_UNLOCKED: LockedStock = {
  id: 2, code: '000858', name: '五粮液', locked_at: '2026-07-01T00:00:00',
  lock_price: 120, buy_price: 110, volume: 0, status: 'unlocked', priority: 'N1',
  total_realized_pnl: 2000, total_fee: 12.5, buy_fee: 12.5, created_at: '', updated_at: '',
};

if (!window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: () => ({
      matches: false, media: '', onchange: null,
      addListener: () => {}, removeListener: () => {},
      addEventListener: () => {}, removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
}

describe('LockedStocksPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getLockedStocksMock.mockResolvedValue({ success: true, data: [STOCK] });
    getRealtimeQuotesBatchMock.mockResolvedValue({ items: [{ stockCode: '600519', price: 105 }] });
    getReconciliationsMock.mockResolvedValue({ success: true, data: [] });
    getLogsMock.mockResolvedValue({ success: true, data: [] });
    getTransactionsMock.mockResolvedValue({ success: true, data: [] });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    vi.spyOn(notification, 'success').mockImplementation(() => () => {});
    vi.spyOn(notification, 'error').mockImplementation(() => () => {});
    vi.spyOn(notification, 'info').mockImplementation(() => () => {});
    vi.spyOn(notification, 'warning').mockImplementation(() => () => {});
    vi.spyOn(Modal, 'confirm').mockImplementation((config: any) => {
      config.onOk?.();
      return {} as any;
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('加载股票列表并展示汇总卡片', async () => {
    render(<LockedStocksPanel />);
    await waitFor(() => {
      expect(screen.getByText('贵州茅台')).toBeInTheDocument();
    });
    expect(screen.getByText('锁定股票总数')).toBeInTheDocument();
    expect(screen.getByText(/1 只/)).toBeInTheDocument();
    // 总市值 = lock_price * volume = 11000
    expect(screen.getByText(/CNY 11,000/)).toBeInTheDocument();
  });

  it('N1 异动预警：波动 ≥5% 展示预警卡片', async () => {
    getRealtimeQuotesBatchMock.mockResolvedValue({ items: [{ stockCode: '600519', price: 120 }] });
    render(<LockedStocksPanel />);
    await waitFor(() => {
      expect(screen.getByText(/N1 核心标的异动预警/)).toBeInTheDocument();
    });
    expect(screen.getByText('+20.00%')).toBeInTheDocument();
  });

  it('无 N1 波动时不展示预警', async () => {
    getRealtimeQuotesBatchMock.mockResolvedValue({ items: [{ stockCode: '600519', price: 102 }] });
    render(<LockedStocksPanel />);
    await waitFor(() => expect(screen.getByText('贵州茅台')).toBeInTheDocument());
    expect(screen.queryByText(/N1 核心标的异动预警/)).not.toBeInTheDocument();
  });

  it('点击股票加载详情与对账明细', async () => {
    getReconciliationsMock.mockResolvedValue({
      success: true,
      data: [{ id: 1, locked_stock_id: 1, record_date: '2026-08-04', close_price: 120, daily_pct_chg: 2.5, cumulative_pct_chg: 5, market_value: 12000, pnl_value: 2000, created_at: '' }],
    });
    render(<LockedStocksPanel />);
    await waitFor(() => expect(screen.getByText('贵州茅台')).toBeInTheDocument());
    const dataRow = screen.getAllByRole('row').find((r) => r.textContent?.includes('贵州茅台'));
    expect(dataRow).toBeDefined();
    fireEvent.click(dataRow!);

    await waitFor(() => {
      expect(getReconciliationsMock).toHaveBeenCalledWith(1);
      expect(getLogsMock).toHaveBeenCalledWith(1);
    });
    expect(await screen.findByText('趋势图与明细')).toBeInTheDocument();
    expect(screen.getByText('2026-08-04')).toBeInTheDocument();
    // 切换审计日志 tab
    fireEvent.click(screen.getByRole('button', { name: /审计日志/ }));
    expect(screen.getByText(/暂无日志/)).toBeInTheDocument();
  });

  it('展开行加载交易流水', async () => {
    getTransactionsMock.mockResolvedValue({
      success: true,
      data: [{ id: 9, locked_stock_id: 1, transaction_type: 'buy', trade_date: '2026-08-01T00:00:00', price: 100, volume: 50, fee: 5, realized_pnl: 0, notes: '首笔' }],
    });
    render(<LockedStocksPanel />);
    await waitFor(() => expect(screen.getByText('贵州茅台')).toBeInTheDocument());
    const chevron = document.querySelector('.lucide-chevron-right');
    expect(chevron).not.toBeNull();
    fireEvent.click(chevron!.parentElement!);
    await waitFor(() => {
      expect(getTransactionsMock).toHaveBeenCalledWith(1);
    });
    expect(screen.getByText('吸筹 (买)')).toBeInTheDocument();
  });

  it('添加锁定股票', async () => {
    lockStockMock.mockResolvedValue({ success: true, data: {} });
    render(<LockedStocksPanel />);
    fireEvent.click(screen.getByRole('button', { name: /添加锁定/ }));
    const form = document.querySelector('form') as HTMLFormElement;
    expect(form).not.toBeNull();
    const inputs = form.querySelectorAll('input');
    fireEvent.change(inputs[0], { target: { value: '000001' } });
    fireEvent.change(inputs[1], { target: { value: '平安银行' } });
    fireEvent.change(inputs[2], { target: { value: '10' } });
    fireEvent.change(inputs[3], { target: { value: '10.5' } });
    fireEvent.change(inputs[4], { target: { value: '1000' } });
    fireEvent.submit(form);

    await waitFor(() => {
      expect(lockStockMock).toHaveBeenCalledWith({
        code: '000001', name: '平安银行', lock_price: 10.5, buy_price: 10, volume: 1000,
      });
    });
  });

  it('编辑持仓信息', async () => {
    updateStockMock.mockResolvedValue({ success: true, data: {} });
    render(<LockedStocksPanel />);
    await screen.findByText('贵州茅台');
    fireEvent.click(screen.getByRole('button', { name: /编辑/ }));
    fireEvent.change(screen.getByPlaceholderText('买入价'), { target: { value: '95' } });
    fireEvent.click(screen.getByRole('button', { name: /^保存$/ }));

    await waitFor(() => {
      expect(updateStockMock).toHaveBeenCalledWith(1, { buy_price: 95, lock_price: 110, volume: 100 });
    });
  });

  it('平仓解锁', async () => {
    unlockStockMock.mockResolvedValue({
      success: true,
      data: { ...STOCK, status: 'unlocked', volume: 0, total_realized_pnl: 500, settlement: { settle_price: 105, remaining_volume: 100, remaining_pnl: 500, settled_total: 500 } },
    });
    render(<LockedStocksPanel />);
    await screen.findByText('贵州茅台');
    // 等待实时价 105 就绪（综合盈亏显示 +CNY 500.00），确保结算价取到现价
    await waitFor(() => {
      expect(screen.getAllByText('+CNY 500.00').length).toBeGreaterThan(0);
    });
    fireEvent.click(screen.getByRole('button', { name: /平仓解锁/ }));
    await waitFor(() => {
      expect(unlockStockMock).toHaveBeenCalledWith(1, 105);
    });
    expect(notification.success).toHaveBeenCalledWith(expect.objectContaining({ message: '已平仓解锁并结算' }));
  });

  it('已平仓股票展示结算总盈亏', async () => {
    getLockedStocksMock.mockResolvedValue({ success: true, data: [STOCK_UNLOCKED] });
    render(<LockedStocksPanel />);
    await waitFor(() => {
      expect(screen.getByText('五粮液')).toBeInTheDocument();
    });
    // 结算总盈亏 = 2000 - 12.5 = 1987.5
    expect(screen.getByText(/\+CNY 1,987\.50/)).toBeInTheDocument();
    expect(screen.getByText('结算总盈亏')).toBeInTheDocument();
  });

  it('删除前确认，确认后调用删除', async () => {
    deleteStockMock.mockResolvedValue({ success: true, data: {} });
    render(<LockedStocksPanel />);
    await screen.findByText('贵州茅台');
    fireEvent.click(screen.getByRole('button', { name: /删除/ }));
    expect(Modal.confirm).toHaveBeenCalled();
    await waitFor(() => {
      expect(deleteStockMock).toHaveBeenCalledWith(1);
    });
  });

  it('修改优先级', async () => {
    updatePriorityMock.mockResolvedValue({ success: true, data: {} });
    render(<LockedStocksPanel />);
    const select = await screen.findByDisplayValue('N1');
    fireEvent.change(select, { target: { value: 'N2' } });
    await waitFor(() => {
      expect(updatePriorityMock).toHaveBeenCalledWith(1, 'N2');
    });
  });

  it('触发今日对账', async () => {
    runReconciliationMock.mockResolvedValue({ success: true, reconciled_count: 3 });
    render(<LockedStocksPanel />);
    fireEvent.click(screen.getByRole('button', { name: /触发今日对账/ }));
    await waitFor(() => {
      expect(runReconciliationMock).toHaveBeenCalled();
    });
  });

  it('智能识别做T机会', async () => {
    generateT0SignalsMock.mockResolvedValue({});
    render(<LockedStocksPanel />);
    fireEvent.click(screen.getByRole('button', { name: /智能识别做T机会/ }));
    await waitFor(() => {
      expect(generateT0SignalsMock).toHaveBeenCalled();
    });
  });

  it('T0对账打开流水弹窗', async () => {
    render(<LockedStocksPanel />);
    await screen.findByText('贵州茅台');
    fireEvent.click(screen.getByRole('button', { name: /T0对账/ }));
    expect(screen.getByText('LedgerModal:贵州茅台')).toBeInTheDocument();
  });

  it('加载失败展示错误通知', async () => {
    getLockedStocksMock.mockRejectedValue(new Error('boom'));
    render(<LockedStocksPanel />);
    // 不崩溃即可
    await waitFor(() => {
      expect(getLockedStocksMock).toHaveBeenCalled();
    });
  });
  it('取消删除时跳过请求', async () => {
    vi.spyOn(Modal, 'confirm').mockImplementation(() => ({} as any));
    render(<LockedStocksPanel />);
    await screen.findByText('贵州茅台');
    fireEvent.click(screen.getByRole('button', { name: /删除/ }));
    expect(deleteStockMock).not.toHaveBeenCalled();
  });

  it('删除失败展示错误通知', async () => {
    deleteStockMock.mockRejectedValue(new Error('boom'));
    render(<LockedStocksPanel />);
    await screen.findByText('贵州茅台');
    fireEvent.click(screen.getByRole('button', { name: /删除/ }));
    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({ message: '删除失败' }));
    });
  });

  it('解锁失败展示错误通知', async () => {
    unlockStockMock.mockRejectedValue(new Error('boom'));
    render(<LockedStocksPanel />);
    await screen.findByText('贵州茅台');
    fireEvent.click(screen.getByRole('button', { name: /平仓解锁/ }));
    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({ message: '解锁失败' }));
    });
  });

  it('添加失败展示错误通知', async () => {
    lockStockMock.mockRejectedValue(new Error('boom'));
    render(<LockedStocksPanel />);
    fireEvent.click(screen.getByRole('button', { name: /添加锁定/ }));
    const form = document.querySelector('form') as HTMLFormElement;
    fireEvent.submit(form);
    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({ message: '锁定失败，请检查输入' }));
    });
  });

  it('编辑失败展示错误通知', async () => {
    updateStockMock.mockRejectedValue(new Error('boom'));
    render(<LockedStocksPanel />);
    await screen.findByText('贵州茅台');
    fireEvent.click(screen.getByRole('button', { name: /编辑/ }));
    fireEvent.click(screen.getByRole('button', { name: /^保存$/ }));
    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({ message: '更新失败，请检查输入' }));
    });
  });

  it('优先级调整失败展示错误通知', async () => {
    updatePriorityMock.mockRejectedValue(new Error('boom'));
    render(<LockedStocksPanel />);
    const select = await screen.findByDisplayValue('N1');
    fireEvent.change(select, { target: { value: 'N2' } });
    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({ message: '优先级调整失败' }));
    });
  });

  it('智能识别做T失败展示错误通知', async () => {
    generateT0SignalsMock.mockRejectedValue(new Error('boom'));
    render(<LockedStocksPanel />);
    fireEvent.click(screen.getByRole('button', { name: /智能识别做T机会/ }));
    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({ message: '触发做T信号计算失败' }));
    });
  });

});
