import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactElement } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SWRConfig } from 'swr';
import { TradingMonitorPanel } from '../TradingMonitorPanel';

const { getSnapshotMock, getAllStrongMock } = vi.hoisted(() => ({
  getSnapshotMock: vi.fn(),
  getAllStrongMock: vi.fn(),
}));

vi.mock('../../../api/tradingMonitor', () => ({
  getTradingMonitorSnapshot: getSnapshotMock,
  getAllStrongSignals: getAllStrongMock,
}));

const renderPanel = (ui: ReactElement) =>
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>{ui}</SWRConfig>,
  );

const focusSnapshot = {
  enabled: true,
  sessionActive: true,
  targetDate: '2026-12-17',
  universe: 67,
  universeTotal: 5411,
  quoted: 67,
  evaluated: 67,
  counts: { deviationWarn: 51, keyConfirm: 4, strongSignal: 2, entry: 6, exit: 4 },
  stats: { avgMatch: 97, medianLcPct: 0.88 },
  signals: [
    {
      stockCode: '300464',
      stockName: '星徽股份',
      level: 'strong_signal',
      levelRank: 3,
      action: 'entry',
      reasons: [],
      actual: { close: 8.55 },
      predicted: { close: 8.36 },
      devPct: {},
      devAvgAbsPct: 2,
      matchScore: 98,
      lcActualLowToClosePct: 8.92,
    },
  ],
  intervalMs: 1000,
  thresholds: {},
};

const strongSignal = (code: string, name: string, lc: number) => ({
  stockCode: code,
  stockName: name,
  level: 'strong_signal',
  levelRank: 3,
  action: 'entry',
  reasons: [],
  actual: { close: 10 },
  predicted: { close: 9 },
  devPct: {},
  devAvgAbsPct: 2,
  matchScore: 95,
  lcActualLowToClosePct: lc,
});

const allStrong = {
  enabled: true,
  scope: 'all',
  targetDate: '2026-12-17',
  universeTotal: 5411,
  universe: 5411,
  quoted: 5411,
  evaluated: 5411,
  strongTotal: 12,
  shown: 12,
  signals: [
    strongSignal('920876', '慧为智能', 26.997),
    strongSignal('301210', '金杨精密', 19.945),
    strongSignal('301602', '超研股份', 19.918),
    strongSignal('000721', '西安饮食', 18.587),
    strongSignal('688651', '盛邦安全', 18.0),
    strongSignal('600001', 'TEST06', 17.0),
    strongSignal('600002', 'TEST07', 16.0),
    strongSignal('600003', 'TEST08', 15.0),
    strongSignal('600004', 'TEST09', 14.0),
    strongSignal('600005', 'TEST10', 13.0),
    strongSignal('600006', 'TEST11', 12.0),
    strongSignal('600007', 'TEST12', 11.0),
  ],
  intervalMs: 1000,
  cacheTtlS: 15,
};

describe('TradingMonitorPanel - 关注池 / 全量所有个股', () => {
  beforeEach(() => {
    getSnapshotMock.mockReset();
    getAllStrongMock.mockReset();
    getSnapshotMock.mockResolvedValue(focusSnapshot);
    getAllStrongMock.mockResolvedValue(allStrong);
  });

  it('默认关注池，不请求全市场强信号', async () => {
    renderPanel(<TradingMonitorPanel />);
    await waitFor(() => expect(screen.getByText('星徽股份')).toBeTruthy());
    expect(getSnapshotMock).toHaveBeenCalled();
    expect(getAllStrongMock).not.toHaveBeenCalled();
    expect(screen.getByTestId('tm-scope-focus').getAttribute('aria-pressed')).toBe('true');
  });

  it('切换全量后扫描全市场并展示强信号，命中较多时显示限流开关', async () => {
    renderPanel(<TradingMonitorPanel />);
    await waitFor(() => expect(screen.getByText('星徽股份')).toBeTruthy());

    fireEvent.click(screen.getByTestId('tm-scope-all'));
    await waitFor(() => expect(getAllStrongMock).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByText('慧为智能')).toBeTruthy());

    expect(screen.getByTestId('tm-scope-all').getAttribute('aria-pressed')).toBe('true');
    // strongTotal=12 > 阈值10 → 限流开关出现
    expect(screen.getByTestId('tm-strong-limit-switch')).toBeTruthy();
    // 默认 TOP10 → 只显示 10 行，第 11/12 只（TEST11/TEST12）不出现
    expect(screen.queryByText('TEST11')).toBeNull();
    expect(screen.getByText('慧为智能')).toBeTruthy();
  });

  it('切到 TOP5 只在展示侧截断，不重复请求全市场', async () => {
    renderPanel(<TradingMonitorPanel />);
    await waitFor(() => expect(screen.getByText('星徽股份')).toBeTruthy());
    fireEvent.click(screen.getByTestId('tm-scope-all'));
    await waitFor(() => expect(screen.getByText('慧为智能')).toBeTruthy());

    const callsAfterSwitch = getAllStrongMock.mock.calls.length;
    fireEvent.click(screen.getByTestId('tm-strong-limit-5'));
    await waitFor(() => expect(screen.getByTestId('tm-strong-limit-5').getAttribute('aria-pressed')).toBe('true'));

    // TOP5：只保留前 5，第 6 只以后消失
    expect(screen.queryByText('TEST06')).toBeNull();
    expect(screen.getByText('慧为智能')).toBeTruthy();
    expect(screen.getByText('盛邦安全')).toBeTruthy();
    expect(getAllStrongMock.mock.calls.length).toBe(callsAfterSwitch);
  });

  it('强制重扫按钮触发 refresh 参数', async () => {
    renderPanel(<TradingMonitorPanel />);
    await waitFor(() => expect(screen.getByText('星徽股份')).toBeTruthy());
    fireEvent.click(screen.getByTestId('tm-scope-all'));
    await waitFor(() => expect(screen.getByText('慧为智能')).toBeTruthy());

    fireEvent.click(screen.getByTestId('tm-all-refresh'));
    await waitFor(() =>
      expect(getAllStrongMock.mock.calls.some((args) => args[1] === true)).toBe(true),
    );
  });
});
