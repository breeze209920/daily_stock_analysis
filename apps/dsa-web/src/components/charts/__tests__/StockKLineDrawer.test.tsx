import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { StockKLineDrawer } from '../StockKLineDrawer';

const { getMultiPeriodKLineMock, getLockedStocksMock, toggleT0Mock, lockModalPropsRef, chartPropsRef } = vi.hoisted(() => {
  const getMultiPeriodKLineMock = vi.fn();
  const getLockedStocksMock = vi.fn();
  const toggleT0Mock = vi.fn();
  const lockModalPropsRef: { value: any } = { value: null };
  const chartPropsRef: { value: any } = { value: null };
  return { getMultiPeriodKLineMock, getLockedStocksMock, toggleT0Mock, lockModalPropsRef, chartPropsRef };
});

vi.mock('../../common', () => ({
  Drawer: ({ isOpen, title, children }: any) => (isOpen ? (
    <div data-testid="drawer">
      <div>{title}</div>
      {children}
    </div>
  ) : null),
  Loading: () => <div>Loading</div>,
}));

vi.mock('../MultiPeriodKLineChart', () => ({
  MultiPeriodKLineChart: (props: any) => {
    chartPropsRef.value = props;
    return <div data-testid="kline-chart" />;
  },
}));

vi.mock('../../common/PredictionPanel', () => ({
  PredictionPanel: () => <div>PredictionPanel</div>,
}));

vi.mock('../../lockedStocks/StockLockActionModal', () => ({
  StockLockActionModal: (props: any) => {
    lockModalPropsRef.value = props;
    return props.visible ? <div data-testid="lock-action-modal" /> : null;
  },
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getMultiPeriodKLine: getMultiPeriodKLineMock },
}));

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: { getLockedStocks: getLockedStocksMock },
}));

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: (selector: any) => selector({ isT0: () => false, toggleT0: toggleT0Mock }),
}));

vi.mock('../../../utils/stockCode', () => ({
  areStockCodesEquivalent: (a: string, b: string) => a === b,
}));

const PERIODS = [
  { period: 'day', periodLabel: '日K', bars: [{ date: '2026-04-01', open: 10, close: 10.2 }], isPartial: false },
];

describe('StockKLineDrawer', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    chartPropsRef.value = null;
    lockModalPropsRef.value = null;
    getMultiPeriodKLineMock.mockResolvedValue({ periods: PERIODS });
    getLockedStocksMock.mockResolvedValue({ data: [] });
  });

  const baseProps = {
    isOpen: true,
    onClose: vi.fn(),
    stockCode: '600519',
    stockName: '贵州茅台',
  };

  it('打开后加载分时+日K并渲染图表', async () => {
    render(<StockKLineDrawer {...baseProps} />);
    expect(screen.getByText('加载中...')).toBeInTheDocument();
    expect(screen.getByText('正在加载 K 线数据...')).toBeInTheDocument();

    await waitFor(() => {
      expect(getMultiPeriodKLineMock).toHaveBeenCalledWith('600519', {
        periods: ['1min', 'day'],
        withAnnotations: false,
        fast: true,
        fullHistory: true,
      });
      expect(getMultiPeriodKLineMock).toHaveBeenCalledWith('600519', {
        periods: ['1min', 'day'],
        withAnnotations: true,
        fast: false,
        fullHistory: true,
      });
    });
    expect(screen.getByText('贵州茅台 (600519) 走势分析')).toBeInTheDocument();
    expect(await screen.findByTestId('kline-chart')).toBeInTheDocument();
    expect(chartPropsRef.value.activePeriod).toBe('1min');
    // 图表高度按视口自适应：clamp(视口高-240, 280, 600) 再减 40 留白
    // （桌面大屏仍会得到 560，小屏才会收缩）
    const expectedChartHeight = Math.max(
      220,
      Math.max(280, Math.min(600, window.innerHeight - 240)) - 40,
    );
    expect(chartPropsRef.value.height).toBe(expectedChartHeight);
  });

  it('接口失败时展示错误信息', async () => {
    getMultiPeriodKLineMock.mockRejectedValue(new Error('网络异常'));
    render(<StockKLineDrawer {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText('网络异常')).toBeInTheDocument();
    });
  });

  it('空数据时展示占位文案', async () => {
    getMultiPeriodKLineMock.mockResolvedValue({ periods: [] });
    render(<StockKLineDrawer {...baseProps} />);
    await waitFor(() => {
      expect(screen.getByText('暂无 K 线数据')).toBeInTheDocument();
    });
  });

  it('切换周期按需加载（周K）', async () => {
    getMultiPeriodKLineMock.mockResolvedValue({
      periods: [...PERIODS, { period: 'week', periodLabel: '周K', bars: [], isPartial: false }],
    });
    render(<StockKLineDrawer {...baseProps} />);
    await waitFor(() => expect(screen.getByTestId('kline-chart')).toBeInTheDocument());

    getMultiPeriodKLineMock.mockClear();
    fireEvent.click(screen.getByRole('button', { name: /周K/ }));
    await waitFor(() => {
      expect(getMultiPeriodKLineMock).toHaveBeenCalledWith('600519', {
        periods: ['week'],
        withAnnotations: true,
      });
    });
    expect(screen.getByRole('button', { name: /周K/ })).toHaveClass('bg-primary/15');
  });

  it('做T盯盘按钮触发 toggleT0', () => {
    render(<StockKLineDrawer {...baseProps} />);
    fireEvent.click(screen.getByRole('button', { name: /加入做T盯盘/ }));
    expect(toggleT0Mock).toHaveBeenCalledWith('600519');
  });

  it('标记买入打开锁定弹窗（先读取锁定数据区分状态）', async () => {
    render(<StockKLineDrawer {...baseProps} />);
    await waitFor(() => expect(screen.getByTestId('kline-chart')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /标记买入/ }));
    await waitFor(() => {
      expect(screen.getByTestId('lock-action-modal')).toBeInTheDocument();
    });
    expect(lockModalPropsRef.value).toMatchObject({
      visible: true,
      stockCode: '600519',
      stockName: '贵州茅台',
    });
  });

  it('未来预测面板可展开', async () => {
    render(<StockKLineDrawer {...baseProps} />);
    await waitFor(() => expect(screen.getByTestId('kline-chart')).toBeInTheDocument());

    expect(screen.queryByText('PredictionPanel')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /未来预测/ }));
    expect(await screen.findByText('PredictionPanel')).toBeInTheDocument();
  });

  it('获取持仓买入价作为成本线', async () => {
    getLockedStocksMock.mockResolvedValue({ data: [{ code: '600519', buy_price: 1555 }] });
    render(<StockKLineDrawer {...baseProps} />);
    await waitFor(() => {
      expect(chartPropsRef.value.costPrice).toBe(1555);
    });
  });

  it('关闭状态下不请求数据', () => {
    getMultiPeriodKLineMock.mockClear();
    render(<StockKLineDrawer {...baseProps} isOpen={false} />);
    expect(getMultiPeriodKLineMock).not.toHaveBeenCalled();
  });
});
