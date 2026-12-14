import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { UiLanguageProvider } from '../../../contexts/UiLanguageContext';
import { StockHistoryTrendDrawer } from '../StockHistoryTrendDrawer';
import type { AnalysisReport, HistoryItem } from '../../../types/analysis';

const report: AnalysisReport = {
  meta: {
    id: 1,
    queryId: 'q-1',
    stockCode: '600519',
    stockName: '贵州茅台',
    reportType: 'detailed',
    createdAt: '2026-03-20T08:00:00Z',
  },
  summary: {
    analysisSummary: '等待确认',
    operationAdvice: '买入',
    action: 'avoid',
    actionLabel: '回避',
    trendPrediction: '震荡',
    sentimentScore: 35,
  },
};

const items: HistoryItem[] = [
  {
    id: 1,
    queryId: 'q-1',
    stockCode: '600519',
    stockName: '贵州茅台',
    sentimentScore: 35,
    operationAdvice: '买入',
    action: 'avoid',
    actionLabel: '回避',
    trendPrediction: '震荡',
    createdAt: '2026-03-20T08:00:00Z',
  },
];


const { getMultiPeriodKLine } = vi.hoisted(() => ({
  getMultiPeriodKLine: vi.fn(),
}));
const { getLockedStocks } = vi.hoisted(() => ({
  getLockedStocks: vi.fn(),
}));
const { lockModalPropsRef } = vi.hoisted(() => ({
  lockModalPropsRef: { value: null as any },
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getMultiPeriodKLine },
}));

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: { getLockedStocks },
}));

vi.mock('../../../components/common/PredictionPanel', () => ({
  PredictionPanel: () => <div>PredictionPanel stub</div>,
}));

vi.mock('../../charts/MultiPeriodKLineChart', () => ({
  MultiPeriodKLineChart: ({ stockCode }: { stockCode: string }) => <div>chart-{stockCode}</div>,
}));

vi.mock('../../lockedStocks/StockLockActionModal', () => ({
  StockLockActionModal: (props: any) => {
    lockModalPropsRef.value = props;
    return props.visible ? <div data-testid="lock-action-modal" /> : null;
  },
}));

describe('StockHistoryTrendDrawer', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.localStorage.setItem('dsa.uiLanguage', 'zh');
    getMultiPeriodKLine.mockReset();
    getMultiPeriodKLine.mockResolvedValue({
      periods: [
        { period: '1min', bars: [{ time: '09:30', open: 10, high: 11, low: 9.5, close: 10.5, volume: 100 }] },
        { period: 'day', bars: [{ time: '2026-03-20', open: 10, high: 11, low: 9.5, close: 10.5, volume: 1000 }] },
      ],
      chip: undefined,
      latestAction: undefined,
    });
    getLockedStocks.mockReset();
    getLockedStocks.mockResolvedValue({ data: [{ code: '600519', buy_price: 9.9 }] });
  });

  it('uses structured action in summary and rows', () => {
    render(
      <StockHistoryTrendDrawer
        report={report}
        items={items}
        total={1}
        hasMore={false}
        isLoading={false}
        isLoadingMore={false}
        filters={{ range: 'all', model: 'all', sort: 'desc' }}
        onClose={vi.fn()}
        onRangeChange={vi.fn()}
        onLoadMore={vi.fn()}
        onSelectRecord={vi.fn()}
        onRetry={vi.fn()}
      />,
    );

    expect(screen.getAllByText('回避').length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText('买入')).not.toBeInTheDocument();
  });

  it('keeps full legacy operation advice when structured action is absent', () => {
    render(
      <StockHistoryTrendDrawer
        report={{
          ...report,
          summary: {
            ...report.summary,
            operationAdvice: '继续持有，等待突破',
            action: null,
            actionLabel: null,
          },
        }}
        items={[
          {
            ...items[0],
            operationAdvice: '继续持有，等待突破',
            action: null,
            actionLabel: null,
          },
        ]}
        total={1}
        hasMore={false}
        isLoading={false}
        isLoadingMore={false}
        filters={{ range: 'all', model: 'all', sort: 'desc' }}
        onClose={vi.fn()}
        onRangeChange={vi.fn()}
        onLoadMore={vi.fn()}
        onSelectRecord={vi.fn()}
        onRetry={vi.fn()}
      />,
    );

    expect(screen.getAllByText('继续持有，等待突破').length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText('持有')).not.toBeInTheDocument();
  });

  it('keeps multi-guard legacy advice as full text when structured action is absent', () => {
    render(
      <StockHistoryTrendDrawer
        report={{
          ...report,
          summary: {
            ...report.summary,
            operationAdvice: 'risk alert, avoid buying',
            action: null,
            actionLabel: null,
          },
        }}
        items={[
          {
            ...items[0],
            operationAdvice: 'risk alert, avoid buying',
            action: null,
            actionLabel: null,
          },
        ]}
        total={1}
        hasMore={false}
        isLoading={false}
        isLoadingMore={false}
        filters={{ range: 'all', model: 'all', sort: 'desc' }}
        onClose={vi.fn()}
        onRangeChange={vi.fn()}
        onLoadMore={vi.fn()}
        onSelectRecord={vi.fn()}
        onRetry={vi.fn()}
      />,
    );

    expect(screen.getAllByText('risk alert, avoid buying').length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText('回避')).not.toBeInTheDocument();
    expect(screen.queryByText('预警')).not.toBeInTheDocument();
  });

  it('uses localized Chinese taxonomy labels before server labels in fixed-language mode', async () => {
    render(
      <UiLanguageProvider>
        <StockHistoryTrendDrawer
          report={{
            ...report,
            summary: {
              ...report.summary,
              action: 'sell',
              actionLabel: '买入',
            },
          }}
          items={[
            {
              ...items[0],
              action: 'sell',
              actionLabel: '买入',
            },
          ]}
          total={1}
          hasMore={false}
          isLoading={false}
          isLoadingMore={false}
          filters={{ range: 'all', model: 'all', sort: 'desc' }}
          onClose={vi.fn()}
          onRangeChange={vi.fn()}
          onLoadMore={vi.fn()}
          onSelectRecord={vi.fn()}
          onRetry={vi.fn()}
        />
      </UiLanguageProvider>,
    );

    expect((await screen.findAllByText('卖出')).length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText('买入')).not.toBeInTheDocument();
  });
  it('renders loading, error, and empty states', async () => {
    const onRetry = vi.fn();
    const onRangeChange = vi.fn();
    const { rerender } = render(
      <StockHistoryTrendDrawer
        report={report}
        items={items}
        total={1}
        hasMore={false}
        isLoading={false}
        isLoadingMore={false}
        error="boom"
        filters={{ range: 'all', model: 'all', sort: 'desc' }}
        onClose={vi.fn()}
        onRangeChange={onRangeChange}
        onLoadMore={vi.fn()}
        onSelectRecord={vi.fn()}
        onRetry={onRetry}
      />,
    );

    expect(screen.getByText('历史趋势加载失败')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重新加载' }));
    expect(onRetry).toHaveBeenCalled();

    rerender(
      <StockHistoryTrendDrawer
        report={report}
        items={items}
        total={1}
        hasMore={false}
        isLoading
        isLoadingMore={false}
        filters={{ range: 'all', model: 'all', sort: 'desc' }}
        onClose={vi.fn()}
        onRangeChange={onRangeChange}
        onLoadMore={vi.fn()}
        onSelectRecord={vi.fn()}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByText('加载同股历史中...')).toBeInTheDocument();

    rerender(
      <StockHistoryTrendDrawer
        report={report}
        items={[]}
        total={0}
        hasMore={false}
        isLoading={false}
        isLoadingMore={false}
        filters={{ range: 'all', model: 'all', sort: 'desc' }}
        onClose={vi.fn()}
        onRangeChange={onRangeChange}
        onLoadMore={vi.fn()}
        onSelectRecord={vi.fn()}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByText('暂无更多同股历史分析')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '近30天' }));
    expect(onRangeChange).toHaveBeenCalledWith('30d');
    fireEvent.click(screen.getByRole('button', { name: '近90天' }));
    expect(onRangeChange).toHaveBeenCalledWith('90d');
  });

  it('loads more records, selects a row, and opens the report', async () => {
    const onLoadMore = vi.fn();
    const onSelectRecord = vi.fn();
    const onClose = vi.fn();
    render(
      <StockHistoryTrendDrawer
        report={report}
        items={items}
        total={3}
        hasMore
        isLoading={false}
        isLoadingMore={false}
        filters={{ range: 'all', model: 'all', sort: 'desc' }}
        onClose={onClose}
        onRangeChange={vi.fn()}
        onLoadMore={onLoadMore}
        onSelectRecord={onSelectRecord}
        onRetry={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: '加载更多' }));
    expect(onLoadMore).toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '查看报告' }));
    expect(onSelectRecord).toHaveBeenCalledWith(1);
    expect(onClose).toHaveBeenCalled();
  });

  it('reloads kline data when switching periods', async () => {
    render(
      <StockHistoryTrendDrawer
        report={report}
        items={items}
        total={1}
        hasMore={false}
        isLoading={false}
        isLoadingMore={false}
        filters={{ range: 'all', model: 'all', sort: 'desc' }}
        onClose={vi.fn()}
        onRangeChange={vi.fn()}
        onLoadMore={vi.fn()}
        onSelectRecord={vi.fn()}
        onRetry={vi.fn()}
      />,
    );

    // 首屏走 fast 通道（无标注、优先返回），随后再补齐完整数据；
    // 日线按全量历史加载，让图表能缩放查看 2021 至今的更早行情。
    await waitFor(() => {
      expect(getMultiPeriodKLine).toHaveBeenCalledWith('600519', {
        periods: ['1min', 'day'],
        withAnnotations: false,
        fast: true,
        fullHistory: true,
      });
    });
    await waitFor(() => {
      expect(getMultiPeriodKLine).toHaveBeenCalledWith('600519', {
        periods: ['1min', 'day'],
        withAnnotations: true,
        fast: false,
        fullHistory: true,
      });
    });

    // 切换周期时按需加载该周期（loadPeriod）
    fireEvent.click(screen.getByRole('button', { name: '5分' }));
    await waitFor(() => {
      expect(getMultiPeriodKLine).toHaveBeenCalledWith('600519', {
        periods: ['5min'],
        withAnnotations: true,
      });
    });
    expect(screen.getByRole('button', { name: '5分' })).toHaveClass('bg-primary/15');
  });

  it('toggles T0 watch, forecast panel, and lock modal', async () => {
    render(
      <StockHistoryTrendDrawer
        report={report}
        items={items}
        total={1}
        hasMore={false}
        isLoading={false}
        isLoadingMore={false}
        filters={{ range: 'all', model: 'all', sort: 'desc' }}
        onClose={vi.fn()}
        onRangeChange={vi.fn()}
        onLoadMore={vi.fn()}
        onSelectRecord={vi.fn()}
        onRetry={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: '做T盯盘' }));
    expect(screen.getByRole('button', { name: '已盯盘' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /未来预测/ }));
    expect(await screen.findByText('PredictionPanel stub')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /标记买入/ }));
    await waitFor(() => {
      expect(lockModalPropsRef.value).toMatchObject({
        visible: true,
        stockCode: '600519',
        stockName: '贵州茅台',
      });
    });
  });

});
