import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { TradingPlaybookPage } from '../TradingPlaybookPage';

const t0WatchlistValue: string[] = [];

vi.mock('swr', () => ({
  default: () => ({ data: null, isLoading: false, mutate: vi.fn() }),
}));

vi.mock('../../stores/t0Store', () => ({
  useT0Store: () => ({ t0Watchlist: t0WatchlistValue }),
}));

vi.mock('../../api/kline', () => ({
  klineApi: { getRealtimeQuotesBatch: vi.fn() },
}));

describe('TradingPlaybookPage', () => {
  it('renders the header and trend content by default', () => {
    render(<TradingPlaybookPage />);
    expect(screen.getByText('三线走势与趋势判定框架及规则总结，作为日常分析与量化回测的理论基础。')).toBeInTheDocument();
    expect(screen.getByText('上升趋势')).toBeInTheDocument();
    expect(screen.getByText('下降趋势')).toBeInTheDocument();
    expect(screen.getByText('震荡/横盘')).toBeInTheDocument();
  });

  it('switches between all four tabs', () => {
    render(<TradingPlaybookPage />);

    fireEvent.click(screen.getByRole('button', { name: '信号系统' }));
    expect(screen.getByText('信号系统')).toBeInTheDocument();
    expect(screen.queryByText('上升趋势')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '五大规则' }));
    expect(screen.getByText('五大规则')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'T0规则' }));
    expect(screen.getByText(/正 T/)).toBeInTheDocument();
    expect(screen.getByText(/反 T/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '趋势框架' }));
    expect(screen.getByText('上升趋势')).toBeInTheDocument();
  });

  it('shows the turnover monitor tab merged into the playbook', () => {
    render(<TradingPlaybookPage />);
    fireEvent.click(screen.getByRole('button', { name: '换手率' }));
    expect(screen.getByText('换手率监控（盯盘池）')).toBeInTheDocument();
    // 空盯盘池提示
    expect(screen.getByText(/盯盘池为空/)).toBeInTheDocument();
  });
});
