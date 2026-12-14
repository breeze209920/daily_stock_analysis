import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Modal } from '../../common';
import { StockLockActionModal } from '../StockLockActionModal';
import type { LockedStock } from '../../../api/lockedStocks';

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

const { getLockedStocksMock, lockStockMock, addTransactionMock, unlockStockMock, upsertMock, ensureT0Mock, removeT0Mock, bootstrapMock } = vi.hoisted(() => ({
  getLockedStocksMock: vi.fn(),
  lockStockMock: vi.fn(),
  addTransactionMock: vi.fn(),
  unlockStockMock: vi.fn(),
  upsertMock: vi.fn(),
  ensureT0Mock: vi.fn(),
  removeT0Mock: vi.fn(),
  bootstrapMock: vi.fn(),
}));

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: {
    getLockedStocks: getLockedStocksMock,
    lockStock: lockStockMock,
    addTransaction: addTransactionMock,
    unlockStock: unlockStockMock,
  },
}));

vi.mock('../../../api/watchlist', () => ({
  watchlistApi: { upsert: upsertMock },
}));

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: { getState: () => ({ ensureT0: ensureT0Mock, removeT0: removeT0Mock }) },
}));

// 盯盘数据初始化（止盈止损规则 + 真实账户记账）：单测聚焦弹窗主流程，副作用独立测试
vi.mock('../../../utils/holdingBootstrap', () => ({
  bootstrapHoldingWatch: bootstrapMock,
}));

const ACTIVE_STOCK: LockedStock = {
  id: 1,
  code: '600519',
  name: '贵州茅台',
  locked_at: '2026-08-01T00:00:00',
  lock_price: 1500,
  buy_price: 1400,
  volume: 200,
  status: 'active',
  priority: 'N1',
  total_realized_pnl: 0,
  total_fee: 0,
  buy_fee: 5,
  created_at: '2026-08-01T00:00:00',
  updated_at: '2026-08-01T00:00:00',
};

const baseProps = {
  stockCode: '600519',
  stockName: '贵州茅台',
  currentPrice: 1520,
  onClose: vi.fn(),
  onChanged: vi.fn(),
};

describe('StockLockActionModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getLockedStocksMock.mockResolvedValue({ success: true, data: [] });
    lockStockMock.mockResolvedValue({ success: true, data: {} });
    addTransactionMock.mockResolvedValue({ success: true, data: {} });
    unlockStockMock.mockResolvedValue({ success: true, data: {} });
    upsertMock.mockResolvedValue({});
    bootstrapMock.mockResolvedValue({ stopRuleCreated: true, takeRuleCreated: true, portfolioTraded: true, warnings: [] });
  });

  it('未锁定：先读取锁定数据，展示真实买入价格/股数表单', async () => {
    render(<StockLockActionModal visible {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/记录买入（锁定） 贵州茅台 \(600519\)/)).toBeInTheDocument();
    });
    expect(getLockedStocksMock).toHaveBeenCalledWith('active');
    expect(screen.getByText('真实买入价格（元）')).toBeInTheDocument();
    expect(screen.getByText('真实买入股数')).toBeInTheDocument();
  });

  it('读取失败：降级为录入表单并提示用户（8s 超时兜底）', async () => {
    getLockedStocksMock.mockRejectedValueOnce(new Error('timeout of 8000ms exceeded'));
    render(<StockLockActionModal visible {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/未能读取已有锁定状态/)).toBeInTheDocument();
    });
    expect(screen.getByText('真实买入价格（元）')).toBeInTheDocument();
  });

  it('未锁定：填写真实价格与股数提交 lockStock 并加入盯盘', async () => {
    render(<StockLockActionModal visible {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /确认锁定买入/ })).toBeInTheDocument();
    });

    const priceInput = screen.getByPlaceholderText('如 12.35');
    const volumeInput = screen.getByPlaceholderText('如 1000');
    fireEvent.change(priceInput, { target: { value: '1388.66' } });
    fireEvent.change(volumeInput, { target: { value: '500' } });
    fireEvent.click(screen.getByRole('button', { name: /确认锁定买入/ }));

    await waitFor(() => {
      expect(lockStockMock).toHaveBeenCalledWith({
        code: '600519',
        name: '贵州茅台',
        buy_price: 1388.66,
        lock_price: 1388.66,
        volume: 500,
        priority: 'N1',
        is_today: true,
      });
    });
    expect(upsertMock).toHaveBeenCalledWith({ symbol: '600519', level: 'special' });
    expect(ensureT0Mock).toHaveBeenCalledWith('600519');
    expect(bootstrapMock).toHaveBeenCalledWith({
      code: '600519', name: '贵州茅台', buyPrice: 1388.66, volume: 500,
    });
    expect(baseProps.onChanged).toHaveBeenCalled();
    expect(baseProps.onClose).toHaveBeenCalled();
  });

  it('未锁定：选「T+0 窗观望」仅加入做T盯盘、不记录买入', async () => {
    render(<StockLockActionModal visible {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /确认锁定买入/ })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('radio', { name: /T\+0 窗观望/ }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /确认加入 T\+0 窗/ })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /确认加入 T\+0 窗/ }));

    await waitFor(() => {
      expect(ensureT0Mock).toHaveBeenCalledWith('600519');
    });
    expect(lockStockMock).not.toHaveBeenCalled();
    expect(upsertMock).not.toHaveBeenCalled();
    expect(bootstrapMock).not.toHaveBeenCalled();
    expect(baseProps.onChanged).toHaveBeenCalled();
    expect(baseProps.onClose).toHaveBeenCalled();
  });

  it('已锁定：先读取锁定数据，展示持仓管理与补仓/清仓选项', async () => {
    getLockedStocksMock.mockResolvedValue({ success: true, data: [ACTIVE_STOCK] });
    render(<StockLockActionModal visible {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText(/持仓管理/)).toBeInTheDocument();
    });
    expect(getLockedStocksMock).toHaveBeenCalledWith('active');
    expect(screen.getByText('当前持仓：')).toBeInTheDocument();
    expect(screen.getByText('200 股')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /补仓/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /清仓/ })).toBeInTheDocument();
  });

  it('已锁定：补仓填真实价格与股数提交 addTransaction buy', async () => {
    getLockedStocksMock.mockResolvedValue({ success: true, data: [ACTIVE_STOCK] });
    render(<StockLockActionModal visible {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /补仓/ })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /补仓/ }));

    const priceInput = screen.getAllByPlaceholderText('真实成交价')[0];
    const volumeInput = screen.getByPlaceholderText('真实股数');
    fireEvent.change(priceInput, { target: { value: '1510.5' } });
    fireEvent.change(volumeInput, { target: { value: '300' } });
    fireEvent.click(screen.getByRole('button', { name: /确认补仓/ }));

    await waitFor(() => {
      expect(addTransactionMock).toHaveBeenCalledWith(1, expect.objectContaining({
        transaction_type: 'buy',
        price: 1510.5,
        volume: 300,
        notes: '个股栏补仓',
      }));
    });
    expect(baseProps.onChanged).toHaveBeenCalled();
  });

  it('已锁定：清仓确认后提交 unlockStock 并退出盯盘', async () => {
    getLockedStocksMock.mockResolvedValue({ success: true, data: [ACTIVE_STOCK] });
    const confirmSpy = vi.spyOn(Modal, 'confirm').mockImplementation((config: any) => {
      config.onOk?.();
      return {} as any;
    });
    render(<StockLockActionModal visible {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /清仓/ })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /清仓/ }));

    const priceInput = screen.getByPlaceholderText('真实成交价');
    fireEvent.change(priceInput, { target: { value: '1530' } });
    fireEvent.click(screen.getByRole('button', { name: /确认清仓/ }));

    await waitFor(() => {
      expect(unlockStockMock).toHaveBeenCalledWith(1, 1530);
    });
    expect(removeT0Mock).toHaveBeenCalledWith('600519');
    expect(baseProps.onChanged).toHaveBeenCalled();
    expect(baseProps.onClose).toHaveBeenCalled();
    confirmSpy.mockRestore();
  });

  it('手动录入模式（新增持仓路口）：录入代码/名称后走同一个 lockStock 接口', async () => {
    // 持仓模块「新增持仓」与个股「标记已买入」共用一个弹窗与接口；无预设代码时展示代码/名称输入
    const onChanged = vi.fn();
    const onClose = vi.fn();
    render(
      <StockLockActionModal
        visible
        stockCode=""
        stockName=""
        currentPrice={null}
        allowManualEntry
        onClose={onClose}
        onChanged={onChanged}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText('新增持仓（记录买入）')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByPlaceholderText('如 688112'), { target: { value: '688112' } });
    fireEvent.change(screen.getByPlaceholderText('如 黑鸭科技'), { target: { value: '黑鸭科技' } });
    fireEvent.change(screen.getByPlaceholderText('如 12.35'), { target: { value: '55.22' } });
    fireEvent.change(screen.getByPlaceholderText('如 1000'), { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: /确认锁定买入/ }));

    await waitFor(() => {
      expect(lockStockMock).toHaveBeenCalledWith({
        code: '688112',
        name: '黑鸭科技',
        buy_price: 55.22,
        lock_price: 55.22,
        volume: 100,
        priority: 'N1',
        is_today: true,
      });
    });
    expect(upsertMock).toHaveBeenCalledWith({ symbol: '688112', level: 'special' });
    expect(ensureT0Mock).toHaveBeenCalledWith('688112');
    expect(onChanged).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it('手动录入模式：代码为空时阻止提交，不调用 lockStock', async () => {
    render(
      <StockLockActionModal
        visible
        stockCode=""
        stockName=""
        allowManualEntry
        onClose={vi.fn()}
        onChanged={vi.fn()}
      />,
    );
    await waitFor(() => {
      expect(screen.getByText('新增持仓（记录买入）')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByPlaceholderText('如 12.35'), { target: { value: '10' } });
    fireEvent.change(screen.getByPlaceholderText('如 1000'), { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: /确认锁定买入/ }));

    expect(lockStockMock).not.toHaveBeenCalled();
  });
});
