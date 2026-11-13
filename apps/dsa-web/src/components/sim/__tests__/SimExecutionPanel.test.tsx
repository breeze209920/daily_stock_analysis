/**
 * 人机执行对比面板用例：指标对比、结论与留痕提示、窗口切换、空态与失败态。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SimExecutionPanel } from '../SimExecutionPanel';
import type { SimExecutionComparison, SimExecutionSourceBlock } from '../../../api/sim';

const { comparisonMock } = vi.hoisted(() => ({ comparisonMock: vi.fn() }));

vi.mock('../../../api/sim', () => ({
  simApi: { executionComparison: comparisonMock },
}));

// recharts 在 jsdom 下尺寸为 0，这里退化为占位，断言仍聚焦数据与文案
vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  LineChart: ({ children }: { children: React.ReactNode }) => <div data-testid="line-chart">{children}</div>,
  Line: () => null,
  XAxis: () => null,
  YAxis: () => null,
  Tooltip: () => null,
  Legend: () => null,
  CartesianGrid: () => null,
}));

const block = (over: Partial<SimExecutionSourceBlock> = {}): SimExecutionSourceBlock => ({
  orders: 10,
  status: {
    counts: { filled: 8, cancelled: 2 },
    filled: 8,
    cancelled: 2,
    rejected: 0,
    pending: 0,
    fillRate: 0.8,
    cancelRate: 0.2,
    rejectRate: 0,
  },
  latency: { n: 8, missing: 0, meanSeconds: 4, medianSeconds: 3, p90Seconds: 6 },
  slippage: { n: 8, missing: 0, meanBp: 12, medianBp: 10, meanAbsBp: 12, medianAbsBp: 10, p90AbsBp: 20 },
  cost: { notional: 100000, fee: 30, feeBp: 3, realizedPnl: 500, win: 5, loss: 3 },
  bySideType: {
    'buy:market': { orders: 6, fillRate: 0.83, medianLatencySeconds: 2, medianAbsSlippageBp: 8 },
    'sell:limit': { orders: 4, fillRate: 0.75, medianLatencySeconds: 8, medianAbsSlippageBp: 14 },
  },
  ...over,
});

const payload = (over: Partial<SimExecutionComparison> = {}): SimExecutionComparison => ({
  totalOrders: 20,
  sources: { manual: block(), auto: block({ orders: 10, slippage: { n: 8, missing: 0, meanBp: 25, medianBp: 20, meanAbsBp: 25, medianAbsBp: 20, p90AbsBp: 40 } }) },
  rejections: { manual: [], auto: [] },
  daily: {
    manual: [
      { date: '2026-10-13', orders: 1, fillRate: 1, medianAbsSlippageBp: 8, medianLatencySeconds: 2 },
      { date: '2026-10-14', orders: 2, fillRate: 1, medianAbsSlippageBp: 10, medianLatencySeconds: 3 },
    ],
    auto: [
      { date: '2026-10-13', orders: 2, fillRate: 1, medianAbsSlippageBp: 15, medianLatencySeconds: 5 },
      { date: '2026-10-14', orders: 3, fillRate: 0.67, medianAbsSlippageBp: 20, medianLatencySeconds: 7 },
    ],
  },
  sharedSymbols: [
    {
      symbol: '600519',
      name: '贵州茅台',
      manualOrders: 4,
      autoOrders: 3,
      manualMedianAbsBp: 9,
      autoMedianAbsBp: 18,
      manualFillRate: 1,
      autoFillRate: 0.67,
    },
  ],
  trailIntegrity: { missingSource: 0, missingReason: 1, missingReferencePrice: 0, missingFillTime: 0 },
  verdict: {
    overall: 'manual',
    overallLabel: '人工执行',
    score: { manual: 3, auto: 1, tie: 1 },
    notes: ['滑点(中位bp)：人工更优（10 vs 20）'],
  },
  method: '滑点=成交均价相对下单参考价的不利偏离(bp，正=不利)…',
  trades: {},
  accountId: 1,
  windowDays: 30,
  sampledOrders: 20,
  ...over,
});

describe('SimExecutionPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    comparisonMock.mockResolvedValue(payload());
  });

  it('renders the two-track comparison, verdict, shared symbols and chart', async () => {
    render(<SimExecutionPanel accountId={1} />);
    await waitFor(() => expect(comparisonMock).toHaveBeenCalledWith(1, { days: 30 }));

    expect(screen.getByText('人机执行对比')).toBeTruthy();
    // 「人工执行」既是结论徽标也是对比表表头 → 允许出现多次
    expect(screen.getAllByText('人工执行').length).toBeGreaterThan(0);
    expect(screen.getAllByText('自动执行').length).toBeGreaterThan(0);
    expect(screen.getByText('样本 20 单')).toBeTruthy();
    expect(screen.getByText(/滑点\(中位bp\)：人工更优/)).toBeTruthy();
    // 指标行：人工滑点 10 vs 自动 20 → 人工更优
    expect(screen.getByText('滑点（中位 |bp|）')).toBeTruthy();
    expect(screen.getByText('买入 · 市价')).toBeTruthy();
    expect(screen.getByText('600519')).toBeTruthy();
    expect(screen.getByTestId('line-chart')).toBeTruthy();
    // 留痕缺失提示（缺下单理由 1 条）
    expect(screen.getByText(/留痕不完整/)).toBeTruthy();
  });

  it('switches the statistics window and refetches', async () => {
    render(<SimExecutionPanel accountId={1} />);
    await waitFor(() => expect(comparisonMock).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('tab', { name: /近 7 天/ }));
    await waitFor(() => expect(comparisonMock).toHaveBeenLastCalledWith(1, { days: 7 }));
  });

  it('drills into the performance tab from a shared symbol and from the header action', async () => {
    const onOpenPerformance = vi.fn();
    render(<SimExecutionPanel accountId={1} onOpenPerformance={onOpenPerformance} />);
    await waitFor(() => expect(screen.getByText('600519')).toBeTruthy());

    fireEvent.click(screen.getByText('600519'));
    expect(onOpenPerformance).toHaveBeenLastCalledWith('600519');

    fireEvent.click(screen.getByText('台帐与绩效'));
    expect(onOpenPerformance).toHaveBeenLastCalledWith();
  });

  it('shows an empty state when there is nothing to compare', async () => {
    comparisonMock.mockResolvedValue(payload({ totalOrders: 0, sampledOrders: 0 }));
    render(<SimExecutionPanel accountId={1} />);
    await waitFor(() => expect(screen.getByText('暂无可对比的委托')).toBeTruthy());
  });

  it('renders without crashing when the response omits source and daily blocks', async () => {
    // 回归：接口/缓存缺少 sources、daily、verdict 时，不能把整条路由打进错误边界
    comparisonMock.mockResolvedValue({ totalOrders: 5 } as unknown as SimExecutionComparison);
    render(<SimExecutionPanel accountId={1} />);
    await waitFor(() => expect(comparisonMock).toHaveBeenCalled());
    expect(screen.getByText('人机执行对比')).toBeTruthy();
  });

  it('shows an actionable error when loading fails', async () => {
    comparisonMock.mockRejectedValue(new Error('500'));
    render(<SimExecutionPanel accountId={1} />);
    await waitFor(() => expect(screen.getByText('执行对比数据加载失败，请稍后重试')).toBeTruthy());
  });

  it('asks for an account when none is selected', async () => {
    render(<SimExecutionPanel accountId={null} />);
    expect(screen.getByText('请先在「资金管理」中创建并选择模拟账户。')).toBeTruthy();
    expect(comparisonMock).not.toHaveBeenCalled();
  });
});
