import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const { swrState } = vi.hoisted(() => ({
  swrState: { data: undefined as unknown, error: undefined as unknown, isLoading: true },
}));

vi.mock('swr', () => ({
  default: () => swrState,
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getMultiPeriodKLine: vi.fn() },
}));

vi.mock('recharts', () => ({
  LineChart: ({ children }: { children: React.ReactNode }) => <div data-testid="line-chart">{children}</div>,
  Line: () => <div data-testid="line" />,
  YAxis: () => <div data-testid="y-axis" />,
}));

import { TrendSparkline } from '../TrendSparkline';

describe('TrendSparkline', () => {
  it('shows loading placeholder while fetching', () => {
    swrState.isLoading = true;
    render(<TrendSparkline stockCode="600519" />);
    expect(document.querySelector('.animate-pulse')).not.toBeNull();
  });

  it('shows dash on error', () => {
    swrState.isLoading = false;
    swrState.error = new Error('boom');
    swrState.data = undefined;
    render(<TrendSparkline stockCode="600519" />);
    expect(screen.getByText('-')).toBeInTheDocument();
  });

  it('shows dash without day period or bars', () => {
    swrState.isLoading = false;
    swrState.error = undefined;
    swrState.data = { stockCode: '600519', periods: [{ period: 'week', bars: [] }], generatedAt: 'x' };
    render(<TrendSparkline stockCode="600519" />);
    expect(screen.getByText('-')).toBeInTheDocument();
  });

  it('renders chart with last 30 close values', () => {
    swrState.isLoading = false;
    swrState.error = undefined;
    const bars = Array.from({ length: 40 }, (_, i) => ({ date: `d${i}`, close: 100 + i }));
    swrState.data = {
      stockCode: '600519',
      periods: [{ period: 'day', bars }],
      generatedAt: 'x',
    };
    const { container } = render(<TrendSparkline stockCode="600519" />);
    expect(screen.getByTestId('line-chart')).toBeInTheDocument();
    expect(screen.getByTestId('line')).toBeInTheDocument();
    expect(screen.getByTestId('y-axis')).toBeInTheDocument();
    expect(container.querySelector('svg')).toBeNull();
  });
});
