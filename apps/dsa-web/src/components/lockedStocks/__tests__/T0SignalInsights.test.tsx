import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { T0SignalInsights } from '../T0SignalInsights';
import { decisionSignalsApi } from '../../../api/decisionSignals';

vi.mock('../../../api/decisionSignals', () => ({
  decisionSignalsApi: { getLatest: vi.fn() },
}));

const signal = {
  id: 1,
  stockCode: '600519',
  action: 'buy',
  actionLabel: '低吸',
  reason: '回踩支撑企稳',
  entryLow: 1750,
  entryHigh: 1780,
  targetPrice: 1820,
  stopLoss: 1740,
  triggerSource: 'intelligent_t0',
  createdAt: '2026-08-04T10:00:00',
  updatedAt: '2026-08-04T10:00:00',
};

describe('T0SignalInsights', () => {
  it('shows loading state initially', () => {
    vi.mocked(decisionSignalsApi.getLatest).mockReturnValue(new Promise(() => {}) as never);
    render(<T0SignalInsights stockCode="600519" />);
    expect(document.querySelector('.animate-spin')).not.toBeNull();
  });

  it('shows empty message without intelligent_t0 signal', async () => {
    vi.mocked(decisionSignalsApi.getLatest).mockResolvedValue({ items: [], total: 0 } as never);
    render(<T0SignalInsights stockCode="600519" />);
    expect(await screen.findByText(/暂无最新的 T0 智能分析记录/)).toBeInTheDocument();
  });

  it('shows empty message on api error', async () => {
    vi.mocked(decisionSignalsApi.getLatest).mockRejectedValue(new Error('boom') as never);
    render(<T0SignalInsights stockCode="600519" />);
    expect(await screen.findByText(/暂无最新的 T0 智能分析记录/)).toBeInTheDocument();
  });

  it('renders the intelligent t0 signal details', async () => {
    vi.mocked(decisionSignalsApi.getLatest).mockResolvedValue({ items: [signal], total: 1 } as never);
    render(<T0SignalInsights stockCode="600519" />);

    expect(await screen.findByText(/大模型 T0 建议/)).toBeInTheDocument();
    expect(screen.getByText('1750 - 1780')).toBeInTheDocument();
    expect(screen.getByText('1820')).toBeInTheDocument();
    expect(screen.getByText('1740')).toBeInTheDocument();
    expect(screen.getByText('回踩支撑企稳')).toBeInTheDocument();
    expect(screen.getByText('低吸')).toBeInTheDocument();
  });

  it('ignores non-t0 signals', async () => {
    vi.mocked(decisionSignalsApi.getLatest).mockResolvedValue({
      items: [{ ...signal, triggerSource: 'manual' }],
      total: 1,
    } as never);
    render(<T0SignalInsights stockCode="600519" />);
    expect(await screen.findByText(/暂无最新的 T0 智能分析记录/)).toBeInTheDocument();
  });
});
