import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { TrackedPredictionsPanel } from '../TrackedPredictionsPanel';
import { trackedPredictionsApi } from '../../../api/trackedPredictions';
import { klineApi } from '../../../api/kline';
import { Modal } from '../../common';

vi.mock('../../../api/trackedPredictions', () => ({
  trackedPredictionsApi: {
    getTrackedPredictions: vi.fn(),
    addTrackedPrediction: vi.fn(),
    deleteTrackedPrediction: vi.fn(),
    verifyPrediction: vi.fn(),
    verifyAll: vi.fn(),
  },
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getRealtimeQuotesBatch: vi.fn() },
}));

const predictions = [
  {
    id: 1,
    code: '600519',
    name: '贵州茅台',
    prediction_price: 1800,
    hit_status: 'hit',
    verification_price: 1850,
    screening_tag: '妖股',
  },
  {
    id: 2,
    code: '000001',
    name: '平安银行',
    prediction_price: 12,
    hit_status: 'miss',
    verification_price: 10,
  },
  {
    id: 3,
    code: '300750',
    name: '宁德时代',
    prediction_price: 200,
    hit_status: 'pending',
  },
];

describe('TrackedPredictionsPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('loads predictions and computes win rate', async () => {
    vi.mocked(trackedPredictionsApi.getTrackedPredictions).mockResolvedValue(predictions as never);
    vi.mocked(klineApi.getRealtimeQuotesBatch).mockResolvedValue({ items: [], total: 0, fetchedAt: 'x' } as never);

    render(<TrackedPredictionsPanel />);

    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
    expect(screen.getByText('平安银行')).toBeInTheDocument();
    expect(screen.getByText(/50%/)).toBeInTheDocument();
  });

  it('handles load errors gracefully', async () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.mocked(trackedPredictionsApi.getTrackedPredictions).mockRejectedValue(new Error('boom') as never);
    vi.mocked(klineApi.getRealtimeQuotesBatch).mockResolvedValue({ items: [], total: 0, fetchedAt: 'x' } as never);

    render(<TrackedPredictionsPanel />);
    await waitFor(() => expect(consoleSpy).toHaveBeenCalled());
  });

  it('shows empty state when no predictions exist', async () => {
    vi.mocked(trackedPredictionsApi.getTrackedPredictions).mockResolvedValue([] as never);
    vi.mocked(klineApi.getRealtimeQuotesBatch).mockResolvedValue({ items: [], total: 0, fetchedAt: 'x' } as never);

    render(<TrackedPredictionsPanel />);

    expect(await screen.findByText('暂无留存记录，请在选股结果中打勾留存')).toBeInTheDocument();
    expect(screen.getByText('0%')).toBeInTheDocument();
  });

  it('sorts by live change percentage when unlocked, using realtime quotes', async () => {
    vi.mocked(trackedPredictionsApi.getTrackedPredictions).mockResolvedValue(predictions as never);
    vi.mocked(klineApi.getRealtimeQuotesBatch).mockResolvedValue({
      items: [
        { stockCode: '300750', price: 400 },
        { stockCode: '600519', price: 1700 },
      ],
      total: 2,
      fetchedAt: 'x',
    } as never);

    render(<TrackedPredictionsPanel />);
    await screen.findByText('贵州茅台');

    // 宁德时代实时价 +100%，应排在最前
    await waitFor(() => {
      const rows = screen.getAllByRole('row').slice(1);
      expect(rows[0]).toHaveTextContent('宁德时代');
    });

    // 解锁后仍保持该顺序（unlocked 分支重新排序）
    fireEvent.click(screen.getByLabelText(/锁定行位置/));
    await waitFor(() => {
      const rows = screen.getAllByRole('row').slice(1);
      expect(rows[0]).toHaveTextContent('宁德时代');
    });
  });

  it('runs batch verification via 一键自动对账', async () => {
    vi.mocked(trackedPredictionsApi.getTrackedPredictions).mockResolvedValue(predictions as never);
    vi.mocked(klineApi.getRealtimeQuotesBatch).mockResolvedValue({ items: [], total: 0, fetchedAt: 'x' } as never);
    vi.mocked(trackedPredictionsApi.verifyAll).mockResolvedValue({} as never);

    render(<TrackedPredictionsPanel />);
    await screen.findByText('贵州茅台');

    fireEvent.click(screen.getByRole('button', { name: /一键自动对账/ }));
    await waitFor(() => expect(trackedPredictionsApi.verifyAll).toHaveBeenCalled());
    expect(trackedPredictionsApi.getTrackedPredictions).toHaveBeenCalledTimes(2);
  });

  it('verifies a single pending prediction and alerts when result is still pending', async () => {
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {});
    vi.mocked(trackedPredictionsApi.getTrackedPredictions).mockResolvedValue(predictions as never);
    vi.mocked(klineApi.getRealtimeQuotesBatch).mockResolvedValue({ items: [], total: 0, fetchedAt: 'x' } as never);
    vi.mocked(trackedPredictionsApi.verifyPrediction).mockResolvedValue({
      status: 'success',
      hit_status: 'pending',
      message: '时间或幅度不足以判定结果',
    } as never);

    render(<TrackedPredictionsPanel />);
    await screen.findByText('宁德时代');

    fireEvent.click(screen.getByRole('button', { name: '首验待定' }));
    await waitFor(() => expect(trackedPredictionsApi.verifyPrediction).toHaveBeenCalledWith(3));
    expect(alertSpy).toHaveBeenCalledWith('时间或幅度不足以判定结果');
  });

  it('verifies a single prediction with a final verdict and alerts on failure', async () => {
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {});
    vi.mocked(trackedPredictionsApi.getTrackedPredictions).mockResolvedValue(predictions as never);
    vi.mocked(klineApi.getRealtimeQuotesBatch).mockResolvedValue({ items: [], total: 0, fetchedAt: 'x' } as never);
    vi.mocked(trackedPredictionsApi.verifyPrediction).mockResolvedValue({
      status: 'success',
      hit_status: 'hit',
    } as never);

    render(<TrackedPredictionsPanel />);
    await screen.findByText('宁德时代');
    fireEvent.click(screen.getByRole('button', { name: '首验待定' }));
    await waitFor(() => expect(trackedPredictionsApi.verifyPrediction).toHaveBeenCalledWith(3));

    vi.mocked(trackedPredictionsApi.verifyPrediction).mockRejectedValue(new Error('verify down') as never);
    fireEvent.click(screen.getAllByRole('button', { name: '首验待定' })[0]);
    await waitFor(() => expect(alertSpy).toHaveBeenCalledWith('验证失败，请稍后重试'));
  });

  it('deletes a tracked prediction after confirmation', async () => {
    vi.mocked(trackedPredictionsApi.getTrackedPredictions).mockResolvedValue(predictions as never);
    vi.mocked(klineApi.getRealtimeQuotesBatch).mockResolvedValue({ items: [], total: 0, fetchedAt: 'x' } as never);
    vi.mocked(trackedPredictionsApi.deleteTrackedPrediction).mockResolvedValue({} as never);
    vi.spyOn(Modal, 'confirm').mockImplementation((config: any) => {
      config.onOk?.();
      return {} as any;
    });

    render(<TrackedPredictionsPanel />);
    await screen.findByText('贵州茅台');

    fireEvent.click(screen.getAllByTitle('删除')[0]);
    await waitFor(() => expect(trackedPredictionsApi.deleteTrackedPrediction).toHaveBeenCalledWith(1));
    expect(trackedPredictionsApi.getTrackedPredictions).toHaveBeenCalledTimes(2);
  });
});
