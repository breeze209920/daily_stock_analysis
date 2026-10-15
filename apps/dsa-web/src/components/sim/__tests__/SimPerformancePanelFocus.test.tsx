/**
 * 「台帐与绩效」与「人机执行对比」打通用例：
 *  - 摘要条与「查看明细」跳转
 *  - focusSymbol 过滤运营明细 + 清除筛选
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';

import { SimPerformancePanel } from '../SimPerformancePanel';
import type { SimExecutionComparison } from '../../../api/sim';

/** SymbolLink 依赖 Router 上下文（详情页跳转），测试里给一个内存路由 */
const renderPanel = (ui: React.ReactElement) => render(<MemoryRouter>{ui}</MemoryRouter>);

const {
  equityCurveMock,
  performanceMock,
  interventionReportMock,
  listT0Mock,
  listPositionsMock,
  executionMock,
} = vi.hoisted(() => ({
  equityCurveMock: vi.fn(),
  performanceMock: vi.fn(),
  interventionReportMock: vi.fn(),
  listT0Mock: vi.fn(),
  listPositionsMock: vi.fn(),
  executionMock: vi.fn(),
}));

vi.mock('../../../api/sim', () => ({
  simApi: {
    equityCurve: equityCurveMock,
    performance: performanceMock,
    interventionReport: interventionReportMock,
    listT0Records: listT0Mock,
    listPositions: listPositionsMock,
    executionComparison: executionMock,
  },
}));

vi.mock('recharts', () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  LineChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  BarChart: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  Area: () => null,
  Bar: () => null,
  Line: () => null,
  XAxis: () => null,
  YAxis: () => null,
  Tooltip: () => null,
  Legend: () => null,
  ReferenceLine: () => null,
  CartesianGrid: () => null,
}));

const manualOrder = (id: number, symbol: string, name: string) => ({
  id,
  accountId: 1,
  symbol,
  name,
  side: 'buy',
  orderType: 'market',
  quantity: 100,
  quantityFilled: 100,
  limitPrice: 0,
  referencePrice: 10,
  avgFillPrice: 10.01,
  fee: 3,
  realizedPnl: 12,
  status: 'filled',
  source: 'manual',
  reason: '人工建仓',
  createdAt: '2026-10-14T02:00:00Z',
  updatedAt: '2026-10-14T02:00:01Z',
  filledAt: '2026-10-14T02:00:01Z',
});

const execution = (): SimExecutionComparison =>
  ({
    totalOrders: 12,
    sources: {
      manual: {
        orders: 6,
        status: { counts: {}, filled: 5, cancelled: 1, rejected: 0, pending: 0, fillRate: 0.83, cancelRate: 0.17, rejectRate: 0 },
        latency: { n: 5, missing: 0, meanSeconds: 3, medianSeconds: 2.5, p90Seconds: 4 },
        slippage: { n: 5, missing: 0, meanBp: 8, medianBp: 7, meanAbsBp: 8, medianAbsBp: 7, p90AbsBp: 12 },
        cost: { notional: 50000, fee: 15, feeBp: 3, realizedPnl: 200, win: 3, loss: 2 },
        bySideType: {},
      },
      auto: {
        orders: 6,
        status: { counts: {}, filled: 6, cancelled: 0, rejected: 0, pending: 0, fillRate: 1, cancelRate: 0, rejectRate: 0 },
        latency: { n: 6, missing: 0, meanSeconds: 6, medianSeconds: 5.5, p90Seconds: 8 },
        slippage: { n: 6, missing: 0, meanBp: 18, medianBp: 17, meanAbsBp: 18, medianAbsBp: 17, p90AbsBp: 25 },
        cost: { notional: 60000, fee: 18, feeBp: 3, realizedPnl: 320, win: 4, loss: 2 },
        bySideType: {},
      },
    },
    rejections: { manual: [], auto: [] },
    daily: { manual: [], auto: [] },
    sharedSymbols: [],
    trailIntegrity: {},
    verdict: { overall: 'manual', overallLabel: '人工执行', score: { manual: 2, auto: 1, tie: 0 }, notes: [] },
    method: 'method',
    trades: {},
    accountId: 1,
    windowDays: 30,
    sampledOrders: 12,
  }) as SimExecutionComparison;

describe('SimPerformancePanel × 人机执行对比', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    equityCurveMock.mockResolvedValue({ items: [], metrics: {} });
    performanceMock.mockResolvedValue({ trades: { winRatePct: 55, profitFactor: 1.4, closedCount: 5 } });
    interventionReportMock.mockResolvedValue({
      auto: { realizedPnl: 320 },
      manual: { realizedPnl: 200 },
      items: [manualOrder(1, '600519', '贵州茅台'), manualOrder(2, '000001', '平安银行')],
    });
    listT0Mock.mockResolvedValue({ records: [], stats: {} });
    listPositionsMock.mockResolvedValue([
      { id: 1, symbol: '600519', name: '贵州茅台', quantity: 100, availableQuantity: 0, avgCost: 10, lastPrice: 10.5, marketValue: 1050, unrealizedPnl: 50, pnlPct: 5 },
      { id: 2, symbol: '000001', name: '平安银行', quantity: 200, availableQuantity: 200, avgCost: 11, lastPrice: 11.2, marketValue: 2240, unrealizedPnl: 40, pnlPct: 1.8 },
    ]);
    executionMock.mockResolvedValue(execution());
  });

  it('shows the execution summary strip and jumps to the comparison tab', async () => {
    const onOpenExecution = vi.fn();
    renderPanel(<SimPerformancePanel accountId={1} refreshToken={0} onOpenExecution={onOpenExecution} />);

    await waitFor(() => expect(screen.getByText('人机执行对比（近 30 天）')).toBeTruthy());
    expect(screen.getByText('人工执行')).toBeTruthy();
    fireEvent.click(screen.getByText('查看明细'));
    expect(onOpenExecution).toHaveBeenCalled();
  });

  it('filters operation details by the drilled symbol and clears the filter', async () => {
    const onClear = vi.fn();
    renderPanel(
      <SimPerformancePanel accountId={1} refreshToken={0} focusSymbol="600519" onClearFocusSymbol={onClear} />,
    );

    await waitFor(() => expect(screen.getByText('已按 600519 过滤')).toBeTruthy());
    // 人工记录只保留 600519（SymbolLink 渲染的是代码文本）
    await waitFor(() => expect(screen.getByText('600519')).toBeTruthy());
    expect(screen.queryByText('000001')).toBeNull();

    fireEvent.click(screen.getByText('清除筛选'));
    expect(onClear).toHaveBeenCalled();
  });

  it('keeps every symbol when no drill-down filter is active', async () => {
    renderPanel(<SimPerformancePanel accountId={1} refreshToken={0} />);

    await waitFor(() => expect(screen.getByText('600519')).toBeTruthy());
    fireEvent.click(screen.getByText(/人工记录/));
    await waitFor(() => expect(screen.getByText('000001')).toBeTruthy());
    expect(screen.queryByText(/已按 /)).toBeNull();
  });
});
