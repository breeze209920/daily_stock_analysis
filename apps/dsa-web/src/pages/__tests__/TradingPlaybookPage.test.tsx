import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { TradingPlaybookPage } from '../TradingPlaybookPage';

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
});
