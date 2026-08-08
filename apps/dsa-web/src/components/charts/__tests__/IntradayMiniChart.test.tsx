import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { IntradayMiniChart } from '../IntradayMiniChart';

const getMultiPeriodKLine = vi.hoisted(() => vi.fn());

vi.mock('../../../api/kline', () => ({
  klineApi: {
    getMultiPeriodKLine,
  },
}));

const makeBars = () => [
  { date: '2026-08-09 09:31:00', close: 10.0, volume: 100 },
  { date: '2026-08-09 09:32:00', close: 10.2, volume: 200 },
  { date: '2026-08-09 09:33:00', close: 10.5, volume: 150 },
  { date: '2026-08-09 09:34:00', close: 10.3, volume: 180 },
];

describe('IntradayMiniChart', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getMultiPeriodKLine.mockReset();
  });

  it('renders an svg sparkline from 1min bars', async () => {
    getMultiPeriodKLine.mockResolvedValue({
      periods: [{ period: '1min', bars: makeBars() }],
    });
    render(<IntradayMiniChart stockCode="600519" />);
    const svg = await screen.findByRole('img', { name: '600519 当日分时' });
    expect(svg.querySelectorAll('polyline').length).toBeGreaterThanOrEqual(2);
    expect(getMultiPeriodKLine).toHaveBeenCalledWith('600519', {
      periods: ['1min'],
      withAnnotations: false,
    });
  });

  it('renders nothing for non-A-share codes without fetching', () => {
    render(<IntradayMiniChart stockCode="HK00700" />);
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(getMultiPeriodKLine).not.toHaveBeenCalled();
  });

  it('shows placeholder on fetch failure', async () => {
    getMultiPeriodKLine.mockRejectedValue(new Error('network'));
    render(<IntradayMiniChart stockCode="000001" />);
    await waitFor(() => expect(screen.getByText('分时暂无')).toBeInTheDocument());
  });

  it('normalizes prefixed codes before fetching', async () => {
    getMultiPeriodKLine.mockResolvedValue({ periods: [{ period: '1min', bars: makeBars() }] });
    render(<IntradayMiniChart stockCode="SZ000858" />);
    await waitFor(() => expect(getMultiPeriodKLine).toHaveBeenCalledWith('000858', expect.anything()));
  });
});
