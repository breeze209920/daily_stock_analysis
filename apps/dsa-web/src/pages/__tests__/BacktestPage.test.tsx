import { fireEvent, render, screen, act } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import BacktestPage from '../BacktestPage';

const { mockSubmit, mockStatus } = vi.hoisted(() => ({
  mockSubmit: vi.fn(),
  mockStatus: vi.fn(),
}));

vi.mock('../../api/backtest', () => ({
  backtestApi: {
    submitAsyncBacktest: mockSubmit,
    getBacktestTaskStatus: mockStatus,
  },
}));

// 图表组件依赖 canvas，jsdom 下不可用，直接渲染占位
vi.mock('../../components/backtest/EquityCurveChart', () => ({
  EquityCurveChart: () => <div data-testid="mock-equity-curve">Equity Curve</div>,
}));

const successResult = {
  metrics: {
    total_return_pct: 12.3,
    max_drawdown_pct: -8.1,
    win_rate_pct: 55.5,
    sharpe_ratio: 1.8,
    trades_count: 30,
  },
  equity_curve: [{ date: '2023-01-01', value: 1.0 }],
};

beforeEach(() => {
  vi.clearAllMocks();
  mockSubmit.mockResolvedValue({ taskId: 'task-1', status: 'pending' });
  mockStatus.mockResolvedValue({ status: 'success', result: successResult });
});

describe('BacktestPage', () => {
  it('renders the quant backtest config form and empty state', () => {
    render(<BacktestPage />);

    expect(screen.getByText('分布式量化回测')).toBeInTheDocument();
    expect(screen.getByText('量化因子引擎')).toBeInTheDocument();
    expect(screen.getByLabelText('测试标的 (股票代码)')).toHaveValue('sh000001');
    expect(screen.getByLabelText('选择策略因子')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '启动向量化回测' })).toBeInTheDocument();
    expect(screen.getByText('调整左侧参数并点击启动以查看资金曲线')).toBeInTheDocument();
  });

  it('submits an async backtest and renders success metrics after polling', async () => {
    vi.useFakeTimers();
    try {
      render(<BacktestPage />);

      fireEvent.change(screen.getByLabelText('测试标的 (股票代码)'), { target: { value: 'sh600519' } });
      fireEvent.click(screen.getByRole('button', { name: '启动向量化回测' }));

      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(mockSubmit).toHaveBeenCalledWith(
        expect.objectContaining({
          strategyName: 'macd',
          code: 'sh600519',
          startDate: '2023-01-01',
          endDate: '2024-01-01',
          params: { fast_period: 12, slow_period: 26, signal_period: 9 },
        }),
      );
      expect(screen.getByText('分布式节点处理中...')).toBeInTheDocument();

      // 第一个轮询周期（1.5s）后进入成功态
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1600);
      });
      expect(mockStatus).toHaveBeenCalledWith('task-1');
      expect(screen.getByText('回测完成')).toBeInTheDocument();
      expect(screen.getByText('+12.30%')).toBeInTheDocument();
      expect(screen.getByText('-8.10%')).toBeInTheDocument();
      expect(screen.getByText('55.50%')).toBeInTheDocument();
      expect(screen.getByText('1.80')).toBeInTheDocument();
      expect(screen.getByTestId('mock-equity-curve')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('renders failure state and error message when the task fails', async () => {
    vi.useFakeTimers();
    try {
      mockStatus.mockResolvedValue({ status: 'failure', error: '策略参数非法' });

      render(<BacktestPage />);
      fireEvent.click(screen.getByRole('button', { name: '启动向量化回测' }));

      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1600);
      });

      expect(screen.getByText('回测失败')).toBeInTheDocument();
      expect(screen.getByText('策略参数非法')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});
