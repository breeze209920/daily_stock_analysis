/**
 * 开盘后预测偏差校验面板用例：告警详情 / 二次推演 / 空态 / 停用提示 / 状态读取失败 / 手动校验 / 不可见不请求。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type {
  DeviationGuardRunResult,
  DeviationGuardStatus,
  IntradayDeviationAlert,
} from '../../../api/intraday';
import { useT0Store } from '../../../stores/t0Store';
import { PredictionDeviationGuardPanel } from '../PredictionDeviationGuardPanel';

const { stateMock, alertsMock, runMock } = vi.hoisted(() => ({
  stateMock: vi.fn(),
  alertsMock: vi.fn(),
  runMock: vi.fn(),
}));

vi.mock('../../../api/intraday', () => ({
  intradayApi: {
    getDeviationState: stateMock,
    getDeviationAlerts: alertsMock,
    runDeviationGuard: runMock,
  },
}));

const status = (over: Partial<DeviationGuardStatus> = {}): DeviationGuardStatus => ({
  enabled: true,
  triggerMinute: 595,
  triggerTime: '09:55',
  window: '09:55-14:50',
  thresholds: { openPct: 1, closePct: 1.5, rangePct: 0, reversalPct: 0.8, criticalMult: 2 },
  lastRunDate: '2026-11-03',
  todayRan: true,
  todayAlerts: 1,
  todayCritical: 1,
  todayWarn: 0,
  ...over,
});

const alert = (over: Partial<IntradayDeviationAlert> = {}): IntradayDeviationAlert => ({
  tradeDate: '2026-11-03',
  stockCode: '600519',
  stockName: '贵州茅台',
  checkedAt: '2026-11-03T09:55:00+08:00',
  severity: 'critical',
  reasons: ['实际已触及跌停 9.00，但预测收盘 10.30（高于跌停价 14.44%）', '方向反向：预测上涨 3.00%，实际下跌 10.00%'],
  predicted: { open: 10.2, high: 10.45, low: 10.0, close: 10.3, prevClose: 10.0 },
  actual: { open: 9.5, high: 9.6, low: 9.0, price: 9.0, prevClose: 10.0 },
  deviations: { open: -6.86, high: -8.13, low: -10.0, close: -12.62 },
  context: {
    flags: { limitDownHit: true, limitDown: 9.0, directionReversed: true, priorLimitDownDays: 1 },
    summary: '实际跌停与固定预测严重不符',
  },
  secondary: {
    stockCode: '600519',
    tradeDate: '2026-11-03',
    generatedAt: '2026-11-03T09:55:00+08:00',
    basis: 'intraday_secondary',
    progress: 0.1042,
    open: 9.5,
    high: 10.47,
    low: 9.0,
    close: 9.43,
    dimensions: {
      volumeRatio: 2.1,
      amount: 100000000,
      priceVolatilityPct: 18.0,
      capitalFlow: { status: 'ok', mainNetInflowRatio: -8, mainNetInflow: -8000000 },
    },
    remaining: [
      { time: '10:00', open: 9.0, high: 9.6, low: 9.0, close: 9.05 },
      { time: '15:00', open: 9.35, high: 10.47, low: 9.0, close: 9.43 },
    ],
    notes: ['振幅（价格波动）按已实现振幅/√进度外推'],
  },
  notified: true,
  ...over,
});

const runResult = (over: Partial<DeviationGuardRunResult> = {}): DeviationGuardRunResult => ({
  tradeDate: '2026-11-03',
  checkedAt: '2026-11-03T10:20:00+08:00',
  enabled: true,
  triggered: true,
  codesChecked: 3,
  alerts: 1,
  critical: 1,
  warn: 0,
  skipped: 2,
  items: [alert()],
  skippedItems: [],
  notified: false,
  durationMs: 42,
  ...over,
});

describe('PredictionDeviationGuardPanel', () => {
  beforeEach(() => {
    stateMock.mockReset();
    alertsMock.mockReset();
    runMock.mockReset();
    useT0Store.setState({ t0Watchlist: [] });
  });

  const renderPanel = async (props: { visible?: boolean } = {}) => {
    const onSelectStock = vi.fn();
    const view = render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <PredictionDeviationGuardPanel {...props} onSelectStock={onSelectStock} />
      </SWRConfig>,
    );
    return { ...view, onSelectStock };
  };

  it('渲染告警详情与二次推演的剩余时段 OHLC', async () => {
    stateMock.mockResolvedValue(status());
    alertsMock.mockResolvedValue([alert()]);
    const { onSelectStock } = await renderPanel();

    await screen.findByTestId('deviation-guard-alert-600519');
    expect(screen.getByTestId('deviation-guard-panel')).toBeInTheDocument();
    expect(screen.getByTestId('deviation-guard-enabled')).toHaveTextContent('校验已启用');
    expect(screen.getByTestId('deviation-guard-counts')).toHaveTextContent('严重 1 / 预警 0');
    const schedule = screen.getByTestId('deviation-guard-schedule');
    expect(schedule).toHaveTextContent('固定任务 09:55');
    expect(schedule).toHaveTextContent('今日已执行');
    expect(schedule).toHaveTextContent('窗口 09:55-14:50');
    expect(screen.getByText('触及跌停')).toBeInTheDocument();
    expect(screen.getByText('方向反向')).toBeInTheDocument();
    expect(screen.getByText('前序跌停 1 日')).toBeInTheDocument();
    expect(screen.getByTestId('deviation-guard-secondary')).toBeInTheDocument();
    expect(screen.getByText('二次推演')).toBeInTheDocument();
    expect(screen.getByText('15:00')).toBeInTheDocument();
    expect(screen.getByText('主力 -8.00%')).toBeInTheDocument();
    expect(screen.getByText('-12.62%')).toBeInTheDocument();

    fireEvent.click(screen.getByText('600519'));
    expect(onSelectStock).toHaveBeenCalledWith('600519', '贵州茅台');
  });

  it('无告警时展示空态说明', async () => {
    stateMock.mockResolvedValue(status({ todayAlerts: 0, todayCritical: 0, todayWarn: 0 }));
    alertsMock.mockResolvedValue([]);
    await renderPanel();

    await screen.findByTestId('deviation-guard-empty');
    expect(screen.getByText('今日暂无预测偏差预警')).toBeInTheDocument();
  });

  it('校验停用时展示启用开关提示', async () => {
    stateMock.mockResolvedValue(status({ enabled: false }));
    alertsMock.mockResolvedValue([]);
    await renderPanel();

    await screen.findByTestId('deviation-guard-disabled');
    expect(screen.getByText(/PREDICTION_DEVIATION_GUARD_ENABLED=true/)).toBeInTheDocument();
  });

  it('状态接口失败时展示状态未知而不是已停用', async () => {
    stateMock.mockRejectedValue(new Error('network down'));
    alertsMock.mockResolvedValue([]);
    await renderPanel();

    await screen.findByText('预测偏差数据读取失败');
    const chip = screen.getByTestId('deviation-guard-enabled');
    expect(chip).toHaveTextContent('状态未知');
    expect(chip).toHaveAttribute('data-state', 'unknown');
    expect(screen.getByTestId('deviation-guard-today-state')).toHaveTextContent('状态未获取');
    expect(screen.queryByText('校验已停用')).not.toBeInTheDocument();
  });

  it('手动校验调用接口并展示本轮结果', async () => {
    stateMock.mockResolvedValue(status());
    alertsMock.mockResolvedValue([]);
    runMock.mockResolvedValue(runResult());
    await renderPanel();
    await screen.findByTestId('deviation-guard-empty');

    fireEvent.click(screen.getByTestId('deviation-guard-run'));

    await waitFor(() => expect(runMock).toHaveBeenCalledWith(
      expect.objectContaining({ force: true, notify: false }),
    ));
    await screen.findByTestId('deviation-guard-run-result');
    expect(screen.getByText(/本轮校验 3 只/)).toBeInTheDocument();
    expect(screen.getByText(/耗时 42ms/)).toBeInTheDocument();
  });

  it('自动以当前用户的 T+0 监控矩阵作为核检范围', async () => {
    useT0Store.setState({ t0Watchlist: ['600519', '00700'] });
    stateMock.mockResolvedValue(status());
    alertsMock.mockResolvedValue([]);
    runMock.mockResolvedValue(runResult());
    await renderPanel();
    await screen.findByTestId('deviation-guard-empty');

    expect(alertsMock).toHaveBeenCalledWith(
      expect.objectContaining({ codes: ['600519', '00700'] }),
    );
    expect(screen.getByTestId('deviation-guard-scope')).toHaveTextContent('我的 T+0 监控 2 只');

    fireEvent.click(screen.getByTestId('deviation-guard-run'));
    await waitFor(() => expect(runMock).toHaveBeenCalledWith(
      expect.objectContaining({ codes: ['600519', '00700'] }),
    ));
  });

  it('不可见时不请求接口', async () => {
    stateMock.mockResolvedValue(status());
    alertsMock.mockResolvedValue([]);
    await renderPanel({ visible: false });

    expect(stateMock).not.toHaveBeenCalled();
    expect(alertsMock).not.toHaveBeenCalled();
  });
});
