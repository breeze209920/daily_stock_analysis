import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  runCycle: vi.fn(),
  listCycles: vi.fn(),
  settleCycle: vi.fn(),
  runSettlement: vi.fn(),
  getReview: vi.fn(),
  getState: vi.fn(),
  getAudit: vi.fn(),
  getConfig: vi.fn(),
}));

vi.mock('../../../api/globalStrategy', () => ({
  globalStrategyApi: mocks,
}));

import { GlobalStrategyPanel } from '../GlobalStrategyPanel';

const cycle = {
  cycleId: 'gs-20261214203000-abc123',
  targetDate: '2026-12-14',
  status: 'ok',
  pipeline: { selection: { evaluated: 1200, selected: 8 }, monitorSignals: [], exitDecisions: [] },
  review: {
    signals: { total: 3 },
    exits: { byAction: { hold: 1, reduce: 0, exit: 0 } },
    dispatch: { requested: false, executed: false, byMode: { dry_run: 2 } },
  },
  shadowIds: ['gs-20261214203000-abc123:600000'],
  dispatch: [],
  dispatchRequested: false,
  dispatchExecuted: false,
  createdAtMs: 1765700000000,
  note: '',
};

describe('GlobalStrategyPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.runCycle.mockResolvedValue(cycle);
    mocks.listCycles.mockResolvedValue([]);
    mocks.settleCycle.mockResolvedValue({
      cycleId: cycle.cycleId, matched: 1, settled: 1, pending: 0, review: {},
    });
    mocks.runSettlement.mockResolvedValue({
      scannedCycles: 3,
      processedCycles: 2,
      settledRecords: 4,
      pendingRecords: 1,
      cycles: [],
      errors: [],
      review: {},
      policy: { strictT1: true },
    });
    mocks.getReview.mockResolvedValue({
      records: { total: 1, settled: 1, pending: 0 },
      signals: { triggered: 3, hit: 2, falseAlarm: 1, missed: 0, hitRate: 0.667, falseAlarmRate: 0.333 },
      calibrationSuggestions: ['样本不足：继续积累'],
    });
    mocks.getState.mockResolvedValue({
      '600000': { stockCode: '600000', peakPrice: 10.5, dynamicStop: 9.87, dynamicTarget: null },
    });
    mocks.getAudit.mockResolvedValue([
      { cycleId: cycle.cycleId, stockCode: '600000', mode: 'dry_run', alertType: null },
    ]);
    mocks.getConfig.mockResolvedValue({
      selection: {}, monitor: {}, exit: {},
      principles: ['默认 dry-run：预览不建规则、不下单', '只投提醒：不引用任何下单模块'],
      serverDispatchGate: false,
      limits: { maxRows: 5000, maxPositions: 200 },
    });
  });

  it('runs preview with dryRun=true and authorized=false', async () => {
    render(<GlobalStrategyPanel />);
    fireEvent.click(screen.getByTestId('gs-run-button'));

    await waitFor(() => expect(mocks.runCycle).toHaveBeenCalledTimes(1));
    const payload = mocks.runCycle.mock.calls[0][0];
    expect(payload.dryRun).toBe(true);
    expect(payload.authorized).toBe(false);
    expect(payload.fourPriceRows).toEqual([]);
    expect(payload.positions).toEqual([]);

    await waitFor(() => expect(screen.getByTestId('gs-result')).toBeInTheDocument());
    expect(screen.getByTestId('gs-dispatch-state')).toHaveTextContent('落地：请求 false / 执行 false');
  });

  it('merges per-symbol params into features before running', async () => {
    render(<GlobalStrategyPanel />);
    fireEvent.change(screen.getByLabelText('标的 1 代码'), { target: { value: '600000' } });
    fireEvent.change(screen.getByLabelText('标的 1 止损百分比'), { target: { value: '0.05' } });
    fireEvent.change(screen.getByLabelText('标的 1 止盈百分比'), { target: { value: '0.12' } });
    fireEvent.click(screen.getByTestId('gs-run-button'));

    await waitFor(() => expect(mocks.runCycle).toHaveBeenCalledTimes(1));
    const params = mocks.runCycle.mock.calls[0][0].features['600000'].params;
    expect(params).toEqual({ stop_loss_pct: 0.05, take_profit_pct: 0.12 });
  });

  it('shows parse error instead of calling API for invalid JSON', async () => {
    render(<GlobalStrategyPanel />);
    fireEvent.change(screen.getByTestId('gs-rows-input'), { target: { value: '{not-json' } });
    fireEvent.click(screen.getByTestId('gs-run-button'));

    await waitFor(() => expect(screen.getByTestId('gs-error')).toBeInTheDocument());
    expect(mocks.runCycle).not.toHaveBeenCalled();
  });

  it('settles real outcome only through explicit settle endpoint', async () => {
    render(<GlobalStrategyPanel />);
    fireEvent.click(screen.getByTestId('gs-run-button'));
    await waitFor(() => expect(screen.getByDisplayValue(cycle.cycleId)).toBeInTheDocument());

    fireEvent.change(screen.getByTestId('gs-settle-input'), {
      target: { value: '{"600000":{"open":10.2,"high":10.9,"low":10.1,"close":10.55}}' },
    });
    fireEvent.click(screen.getByTestId('gs-settle-button'));

    await waitFor(() => expect(mocks.settleCycle).toHaveBeenCalledTimes(1));
    expect(mocks.settleCycle.mock.calls[0][1]).toEqual({
      actualByCode: { '600000': { open: 10.2, high: 10.9, low: 10.1, close: 10.55 } },
    });
  });

  it('runs real T+1 settlement without granting same-day access', async () => {
    render(<GlobalStrategyPanel />);
    fireEvent.click(screen.getByTestId('gs-auto-settle-button'));

    await waitFor(() => expect(mocks.runSettlement).toHaveBeenCalledTimes(1));
    expect(mocks.runSettlement).toHaveBeenCalledWith({});
    await waitFor(() => expect(screen.getByText(/真实回填：处理 2 周期/)).toBeInTheDocument());
    expect(screen.getByText(/严格 T\+1/)).toBeInTheDocument();
    expect(mocks.settleCycle).not.toHaveBeenCalled();
  });

  it('shows review metrics and principles in help modal', async () => {
    render(<GlobalStrategyPanel />);
    await waitFor(() => expect(screen.getByTestId('gs-review')).toHaveTextContent('命中率 66.70%'));

    fireEvent.click(screen.getByTestId('global-strategy-help-trigger'));
    await waitFor(() => expect(screen.getByTestId('gs-help-content')).toBeInTheDocument());
    expect(screen.getByTestId('gs-help-content')).toHaveTextContent('默认 dry-run');
    expect(screen.getByTestId('gs-help-content')).toHaveTextContent('只投提醒');
  });

  it('renders state and audit snapshots', async () => {
    render(<GlobalStrategyPanel />);
    await waitFor(() => expect(screen.getByText('峰值 10.5')).toBeInTheDocument());
    expect(screen.getAllByText('600000').length).toBeGreaterThan(0);
    expect(screen.getByText('dry_run')).toBeInTheDocument();
  });
});
