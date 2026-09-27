import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MarketQuantPanel } from '../MarketQuantPanel';
import type { MarketQuantOverview, MarketQuantStock } from '../../../api/marketQuant';

const { getOverviewMock, refreshMock } = vi.hoisted(() => ({
  getOverviewMock: vi.fn(),
  refreshMock: vi.fn(),
}));

vi.mock('../../../api/marketQuant', () => ({
  marketQuantApi: {
    getOverview: getOverviewMock,
    refresh: refreshMock,
  },
}));

vi.mock('recharts', async () => {
  const ReactModule = await import('react');
  const Container = ({ children }: { children?: React.ReactNode }) => ReactModule.createElement('div', null, children);
  return {
    ResponsiveContainer: Container,
    LineChart: Container,
    Line: () => null,
    CartesianGrid: () => null,
    XAxis: () => null,
    YAxis: () => null,
    Tooltip: () => null,
  };
});

const stock = (over: Partial<MarketQuantStock> = {}): MarketQuantStock => ({
  code: '600519',
  name: '贵州茅台',
  tradeDate: '2026-09-17',
  close: 101.2,
  changePct: 1.8,
  amplitudePct: 3.2,
  volume: 12345678,
  nextDayProbabilityPct: 68.5,
  expectedReturnPct: 1.4,
  expectedUpsidePct: 3.1,
  expectedDownsidePct: 1.7,
  nextDayValueScore: 76.2,
  confidence: 72,
  riskLevel: '低',
  action: '关注',
  strictOpportunity: true,
  opportunityGrade: 'A严格机会',
  entryReady: true,
  entryCondition: '回踩 MA5 或核心支撑附近，分 2-3 批入场',
  holdingHorizon: '1-3个交易日',
  dataQualityScore: 92,
  dataQualityStatus: 'pass',
  missingFields: [],
  hardFilterReasons: [],
  reasons: ['量比放大'],
  priceHistory: [
    { date: '2026-09-16', close: 99.5 },
    { date: '2026-09-17', close: 101.2 },
  ],
  ...over,
});

const overview: MarketQuantOverview = {
  success: true,
  topN: 5,
  generatedAt: '2026-09-18T08:30:00',
  tradeDate: '2026-09-17',
  targetTradeDate: '2026-09-18',
  dataSource: 'warehouse.duckdb',
  dataStaleDays: 1,
  universeSize: 5000,
  model: {
    trainingSamples: 120000,
    featureCount: 14,
    evaluation: { hitAccuracy: 0.68 },
  },
  dataStandard: {
    version: 'market-data-standard-v1',
    asOf: '2026-09-17',
    freshnessDays: 1,
    universeSize: 5000,
    qualityPassCount: 4100,
    qualityPassRatioPct: 82,
    strictOpportunityCount: 23,
    strictOpportunityRatioPct: 0.46,
    rejectedReasons: { 成交额不足: 800, 概率不足: 510 },
  },
  market: {
    upCount: 3000,
    downCount: 1900,
    upRatioPct: 61.2,
    avgChangePct: 0.8,
    totalAmountYi: 18000,
    sentimentScore: 66,
    sentimentLabel: '情绪偏暖',
    breadthSeries: [
      { date: '2026-09-16', upCount: 2800, downCount: 2100, upRatioPct: 57.1 },
      { date: '2026-09-17', upCount: 3000, downCount: 1900, upRatioPct: 61.2 },
    ],
  },
  rankings: {
    strictOpportunity: [stock()],
    overnightValue: [stock()],
    nextDayProbability: [stock({ code: '000001', name: '平安银行', nextDayProbabilityPct: 72.1 })],
    pctChange: [stock({ code: '300001', name: '特锐德', changePct: 9.8 })],
    volume: [stock({ code: '000002', name: '万科A', volume: 90000000 })],
    amplitude: [stock({ code: '688001', name: '华兴源创', amplitudePct: 12.3 })],
  },
};

describe('MarketQuantPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    getOverviewMock.mockResolvedValue(overview);
    refreshMock.mockResolvedValue({ success: true, status: 'refreshing', message: 'ok' });
  });

  it('renders full-market value ranking and opens the selected stock', async () => {
    const onSelectStock = vi.fn();
    render(<MarketQuantPanel onSelectStock={onSelectStock} />);

    expect(await screen.findByText('全市场量化雷达')).toBeInTheDocument();
    expect(screen.getByText('严格机会：通过全部门禁的候选')).toBeInTheDocument();
    expect(screen.getByText('严格机会 23')).toBeInTheDocument();
    expect(getOverviewMock).toHaveBeenCalledWith(5, false, undefined, undefined);
    fireEvent.click(screen.getByText('贵州茅台'));

    expect(onSelectStock).toHaveBeenCalledWith('600519');
  });

  it('changes top-n and ranking view without recomputing on the client', async () => {
    render(<MarketQuantPanel />);
    await screen.findByText('贵州茅台');

    fireEvent.change(screen.getByLabelText('每个榜单显示条数'), { target: { value: '10' } });
    await waitFor(() => expect(getOverviewMock).toHaveBeenLastCalledWith(10, false, undefined, undefined));

    fireEvent.click(screen.getByRole('button', { name: '当日涨幅' }));
    expect(await screen.findByText('特锐德')).toBeInTheDocument();
  });

  it('re-ranks the full market within the selected price range', async () => {
    render(<MarketQuantPanel />);
    await screen.findByText('贵州茅台');

    fireEvent.change(screen.getByLabelText('价格区间'), { target: { value: '10to20' } });

    await waitFor(() => expect(getOverviewMock).toHaveBeenLastCalledWith(5, false, 10, 20));
  });
  it('applies a custom price range after the debounce window', async () => {
    render(<MarketQuantPanel />);
    await screen.findByText('贵州茅台');

    fireEvent.change(screen.getByLabelText('价格区间'), { target: { value: 'custom' } });
    fireEvent.change(screen.getByLabelText('自定义最低价'), { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText('自定义最高价'), { target: { value: '20' } });

    await waitFor(() => expect(getOverviewMock).toHaveBeenLastCalledWith(5, false, 5, 20), { timeout: 2000 });
  });

  it('严格机会无候选时给出引导空态，并可一键切到隔日价值', async () => {
    // SWR 按 key 缓存了上一个用例的榜单数据，这里换 TOP 值走未缓存 key
    window.localStorage.setItem('dsa_market_quant_top_n', '20');
    getOverviewMock.mockResolvedValue({
      ...overview,
      dataStandard: { ...overview.dataStandard, strictOpportunityCount: 0, strictOpportunityRatioPct: 0 },
      rankings: { ...overview.rankings, strictOpportunity: [] },
    });
    render(<MarketQuantPanel />);

    expect(await screen.findByText('严格机会暂无候选')).toBeInTheDocument();
    // 空态不再渲染表头，避免整块空白
    expect(screen.queryByText('预期收益/风险')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '查看隔日价值候选' }));
    expect(await screen.findByText('最有价值：今天买、隔天卖候选')).toBeInTheDocument();
    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
  });
});
