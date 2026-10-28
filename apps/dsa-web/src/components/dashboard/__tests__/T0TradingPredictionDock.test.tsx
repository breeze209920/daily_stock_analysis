import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { T0TradingPredictionDock } from '../T0TradingPredictionDock';
import { t0PredictionDockApi } from '../../../api/t0PredictionDockApi';

// 确认弹窗在用例里直接走「确定」，避免依赖真实 DOM 交互。
vi.mock('../../common', async () => {
  const actual = await vi.importActual<typeof import('../../common')>('../../common');
  return {
    ...actual,
    Modal: {
      ...actual.Modal,
      confirm: ({ onOk }: { onOk?: () => void }) => onOk?.(),
    },
  };
});

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: {
    lockStock: vi.fn().mockResolvedValue({ success: true }),
    deleteStock: vi.fn().mockResolvedValue({ success: true }),
  },
}));

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: {
    getState: () => ({
      ensureT0: vi.fn(),
      removeT0: vi.fn(),
    }),
  },
}));

vi.mock('../../../api/t0PredictionDockApi', () => ({
  t0PredictionDockApi: {
    getPredictions: vi.fn().mockResolvedValue({
      items: [
        {
          id: 1,
          code: '600519',
          name: '贵州茅台',
          entry_signal: '低吸买入 B',
          predicted_trend: 'UP',
          win_probability: 82.5,
          price: 1800.5,
          target_price: 1850.0,
          stop_loss_price: 1765.0,
          signal_reason: '放量突破 + 均线看多',
          status: 'pending',
          date: '2026-08-18',
        },
        {
          id: 2,
          code: '002582',
          name: '好想你',
          entry_signal: '低吸买入 B',
          predicted_trend: 'UP',
          win_probability: 75.0,
          price: 8.5,
          target_price: 9.2,
          stop_loss_price: 8.0,
          signal_reason: '窄幅震荡低吸',
          status: 'pending',
          date: '2026-08-18',
        },
        {
          id: 3,
          code: '605179',
          name: '一鸣食品',
          entry_signal: '高抛卖出 S',
          predicted_trend: 'DOWN',
          win_probability: 71.0,
          price: 14.8,
          target_price: 13.5,
          stop_loss_price: 15.5,
          signal_reason: '冲高阻力位看空',
          status: 'pending',
          date: '2026-08-18',
        },
      ],
      updated_at: '2026-08-18T11:50:00Z',
    }),
    getSettlements: vi.fn().mockResolvedValue({
      summary: {
        total_pnl: 8430.0,
        total_pnl_pct: 8.43,
        win_rate: 73.8,
        win_loss_ratio: 2.41,
        total_trades: 45,
        winning_trades: 33,
        losing_trades: 12,
        avg_win: 300.91,
        avg_loss: 125.0,
        max_drawdown: 3.42,
      },
      trades: [
        {
          id: 101,
          code: '600519',
          name: '贵州茅台',
          entry_date: '2026-08-17',
          entry_price: 1780.0,
          exit_date: '2026-08-18',
          exit_price: 1825.0,
          volume: 200,
          realized_pnl: 9000.0,
          realized_pnl_pct: 2.53,
          status: 'WIN',
          signal_type: '低吸买入 B',
          win_probability: 82.5,
        },
      ],
    }),
    triggerSettle: vi.fn().mockResolvedValue({
      summary: {
        total_pnl: 8430.0,
        total_pnl_pct: 8.43,
        win_rate: 73.8,
        win_loss_ratio: 2.41,
        total_trades: 45,
        winning_trades: 33,
        losing_trades: 12,
        avg_win: 300.91,
        avg_loss: 125.0,
        max_drawdown: 3.42,
      },
      trades: [],
    }),
    deletePredictionsByCode: vi.fn().mockResolvedValue({ status: 'success', deleted: 1 }),
    clearAllItems: vi.fn().mockResolvedValue({
      status: 'success',
      deleted_predictions: 1,
      deleted_locked_stocks: 1,
    }),
  },
}));

describe('T0TradingPredictionDock', () => {
  const onSelectStock = vi.fn();

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders dock header, KPI summary, and compact predictions tab with B, S, +, - symbols', async () => {
    render(<T0TradingPredictionDock onSelectStock={onSelectStock} visible={true} />);

    expect(screen.getByText('T+0 个股交易分析与预测 DOCK')).toBeInTheDocument();
    expect(screen.getByText('实时监控 (≤5s)')).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText('+¥8,430')).toBeInTheDocument();
      expect(screen.getByText('73.8%')).toBeInTheDocument();
      expect(screen.getByText('贵州茅台')).toBeInTheDocument();
      expect(screen.getByText('好想你')).toBeInTheDocument();
      expect(screen.getByText('一鸣食品')).toBeInTheDocument();

      // Check compact symbols B and S
      const bBadges = screen.getAllByText('B');
      expect(bBadges.length).toBeGreaterThanOrEqual(2);
      expect(screen.getByText('S')).toBeInTheDocument();

      // Check compact + and - buttons
      const plusButtons = screen.getAllByText('+');
      expect(plusButtons.length).toBe(3);
      const minusButtons = screen.getAllByText('-');
      expect(minusButtons.length).toBe(3);
    });
  });

  it('switches between tabs cleanly', async () => {
    render(<T0TradingPredictionDock onSelectStock={onSelectStock} visible={true} />);

    // Switch to 多维度盈亏统计
    fireEvent.click(screen.getByText(/多维度盈亏统计/));
    expect(screen.getByText('胜率分布统计')).toBeInTheDocument();
    expect(screen.getByText('期望值与盈亏比')).toBeInTheDocument();

    // Switch to 历史复盘与结算明细
    fireEvent.click(screen.getByText(/历史复盘与结算明细/));
    await waitFor(() => {
      expect(screen.getByPlaceholderText('搜索个股代码 / 名称...')).toBeInTheDocument();
      expect(screen.getAllByText(/盈利 WIN/).length).toBeGreaterThan(0);
    });
  });

  it('calls onSelectStock when stock item or trade row is clicked', async () => {
    render(<T0TradingPredictionDock onSelectStock={onSelectStock} visible={true} />);

    await waitFor(() => {
      expect(screen.getByText('贵州茅台')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText('贵州茅台'));
    expect(onSelectStock).toHaveBeenCalledWith('600519');
  });

  it('returns null when visible is false', () => {
    const { container } = render(<T0TradingPredictionDock onSelectStock={onSelectStock} visible={false} />);
    expect(container.firstChild).toBeNull();
  });

  it('opens add stock modal and submits stock to database persistence', async () => {
    render(<T0TradingPredictionDock onSelectStock={onSelectStock} visible={true} />);

    fireEvent.click(screen.getByText('管理持仓/添加个股'));
    expect(screen.getByText('管理持仓个股 • 写入数据库留存')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText(/如 600519/), { target: { value: '000001' } });
    fireEvent.change(screen.getByPlaceholderText(/如 贵州茅台/), { target: { value: '平安银行' } });
    fireEvent.change(screen.getByPlaceholderText(/如 1800.50/), { target: { value: '11.50' } });

    fireEvent.click(screen.getByText('提交留存数据库'));

    await waitFor(() => {
      expect(screen.queryByText('管理持仓个股 • 写入数据库留存')).not.toBeInTheDocument();
    });
  });

  it('按股票代码清理预测行，并把 404 视为已删除（不报错）', async () => {
    vi.mocked(t0PredictionDockApi.deletePredictionsByCode).mockRejectedValueOnce({
      response: { status: 404 },
    });
    render(<T0TradingPredictionDock onSelectStock={onSelectStock} visible={true} />);

    await waitFor(() => {
      expect(screen.getByText('好想你')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: '移除 好想你' }));

    await waitFor(() => {
      expect(t0PredictionDockApi.deletePredictionsByCode).toHaveBeenCalledWith('002582');
    });
    // 404 已在后端侧清理过：前端按「已删除」处理，不再弹「请稍后重试」
    expect(screen.queryByText(/移除 好想你 失败/)).toBeNull();
  });

  it('一键清空所有 DOCK 卡片', async () => {
    render(<T0TradingPredictionDock onSelectStock={onSelectStock} visible={true} />);

    await waitFor(() => {
      expect(screen.getByText('好想你')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: '一键清空 DOCK 全部卡片' }));

    await waitFor(() => {
      expect(t0PredictionDockApi.clearAllItems).toHaveBeenCalledTimes(1);
    });
  });
});
