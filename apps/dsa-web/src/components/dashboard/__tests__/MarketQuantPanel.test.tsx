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

const { getLimitUpLadderMock } = vi.hoisted(() => ({
  getLimitUpLadderMock: vi.fn(),
}));

vi.mock('../../../api/shortTermReview', () => ({
  shortTermReviewApi: { getLimitUpLadder: getLimitUpLadderMock },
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

const ladderFixture = {
  maxContinuousLimit: 9,
  ladder: { '1': 57, '2': 8, '4': 1 } as Record<string, number>,
  gaps: [3],
  topStocks: [],
  boardStocks: [
    {
      code: '600825',
      name: '新华传媒',
      boardCount: 9,
      boardType: '连板',
      industry: '出版',
      pctChg: 10.02,
      price: 6.71,
      sealAmount: 1421180000,
      sealAmountYi: 14.2118,
      sealStrengthPct: 10.85,
      firstSealTime: '09:25:00',
      lastSealTime: '09:25:00',
      brokenCount: 0,
      resealed: false,
      limitStat: '9/9',
      turnoverRate: 3.2,
      sectorZtCount: 5,
      promoteScore: 90,
      promoteLevel: '高',
      promoteReasons: ['09:25:00 早盘强封', '封单/流通市值 10.9%，封单极厚'],
      // 次日涨停概率（后端新字段：逐因子倍率 + 文字依据）
      limitUpProb: 46.9,
      limitUpProbFactors: [
        { name: '封单强度', value: '6.63%', multiplier: 1.15 },
        { name: '首封时间', value: '09:25:00', multiplier: 1.35 },
        { name: '板块合力', value: '同板块 6 只', multiplier: 1.25 },
      ],
      limitUpProbReasons: [
        '基准：昨日 1 板→今日晋级率 24.2%（8/33）',
        '封单强度 6.63% ×1.15',
        '首封 09:25:00 ×1.35',
      ],
      // 四价 × 涨停概率一致性标注（后端交叉校验，矛盾时标 ⚠）
      fourPriceCheck: {
        level: 'conflict' as const,
        note: '四价与涨停概率来自不同模型：该行两者口径不一致，封板/断板以涨停概率与连板晋级率为准。',
        prob: 46.9,
        limitUpPrice: 7.38,
        reachesLimitUp: false,
        predClosePct: -2.22,
      },
      // 甲乙综合评分（后端注入，命中评分快照才有）
      compositeScore: 71.4,
      rating: 'B',
      ratingLabel: '上涨潜力较强',
      prediction: {
        open: 6.9,
        high: 7.12,
        low: 6.66,
        close: 7.05,
        prevClose: 6.71,
        confidence: 62,
        probUp: 55,
        changePct: 4.3,
        source: 'panel',
        rawOpen: 6.82,
        rawHigh: 7.03,
        rawLow: 6.31,
        rawClose: 6.58,
        note: '开盘/收盘为幅度收缩+锚定昨收后的展示口径，不可用于判断涨停；最高/最低为模型原始输出。',
      },
      // 结构化基本面（列表页 ROE 独立列数据源）
      fundamentals: {
        roe: 13.44,
        roeReportDate: '2025-12-31',
        pe: 6.5,
        pb: 0.9,
        source: 'tencent_quote+eastmoney_roe',
      },
    },
    {
      code: '605399',
      name: '晨光新材',
      boardCount: 1,
      boardType: '首板',
      industry: '化学制品',
      pctChg: 10,
      price: 22.5,
      sealAmount: 42000000,
      sealAmountYi: 0.42,
      sealStrengthPct: 0.89,
      firstSealTime: '09:33:16',
      lastSealTime: '10:12:40',
      brokenCount: 1,
      resealed: true,
      limitStat: '1/1',
      turnoverRate: 6.4,
      sectorZtCount: 2,
      promoteScore: 67,
      promoteLevel: '中',
      promoteReasons: ['09:33:16 早盘强封', '炸板 1 次后回封', '首板，次日看承接与板块延续'],
      limitUpProb: null,
      limitUpProbFactors: [],
      limitUpProbReasons: [],
    },
  ],
  boardStats: { total: 69, firstBoard: 57, continuous: 12, resealed: 26 },
  promotionStats: [
    { fromBoard: 1, total: 33, promoted: 8, ratePct: 24.2 },
    { fromBoard: 2, total: 3, promoted: 0, ratePct: 0 },
  ],
  limitUpProbNote: '涨停概率为「基准晋级率 × 逐因子倍率」的启发式合成；倍率未经拟合，仅作参考。收盘预测不可用于判断涨停。',
  yesterdayHighPosTracking: [],
  compositeMeta: {
    available: true,
    generatedAt: '2026-10-09T19:31:02',
    tradeDate: '2026-10-08',
    counts: { total: 69, predictionPanel: 20, predictionEngine: 49 },
    ttlSeconds: 600,
    weights: { prediction: 0.35 },
    ratingBands: [],
  },
};

describe('MarketQuantPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    getOverviewMock.mockResolvedValue(overview);
    refreshMock.mockResolvedValue({ success: true, status: 'refreshing', message: 'ok' });
    getLimitUpLadderMock.mockResolvedValue(ladderFixture);
  });

  it('renders full-market value ranking and opens the selected stock', async () => {
    const onSelectStock = vi.fn();
    render(<MarketQuantPanel onSelectStock={onSelectStock} />);

    expect(await screen.findByText('全市场量化雷达')).toBeInTheDocument();
    expect(screen.getByText('最有价值：今天买、隔天卖候选')).toBeInTheDocument();
    expect(screen.getByText('严格机会 23')).toBeInTheDocument();
    expect(getOverviewMock).toHaveBeenCalledWith(10, false, undefined, undefined);
    fireEvent.click(screen.getByText('贵州茅台'));

    expect(onSelectStock).toHaveBeenCalledWith('600519');
  });

  it('changes top-n and ranking view without recomputing on the client', async () => {
    render(<MarketQuantPanel />);
    await screen.findByText('贵州茅台');

    // 默认已是 10：改选 20 验证会按新条数重新取数
    fireEvent.change(screen.getByLabelText('每个榜单显示条数'), { target: { value: '20' } });
    await waitFor(() => expect(getOverviewMock).toHaveBeenLastCalledWith(20, false, undefined, undefined));

    fireEvent.click(screen.getByRole('button', { name: '当日涨幅' }));
    expect(await screen.findByText('特锐德')).toBeInTheDocument();
  });

  it('re-ranks the full market within the selected price range', async () => {
    render(<MarketQuantPanel />);
    await screen.findByText('贵州茅台');

    fireEvent.change(screen.getByLabelText('价格区间'), { target: { value: '10to20' } });

    await waitFor(() => expect(getOverviewMock).toHaveBeenLastCalledWith(10, false, 10, 20));
  });
  it('applies a custom price range after the debounce window', async () => {
    render(<MarketQuantPanel />);
    await screen.findByText('贵州茅台');

    fireEvent.change(screen.getByLabelText('价格区间'), { target: { value: 'custom' } });
    fireEvent.change(screen.getByLabelText('自定义最低价'), { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText('自定义最高价'), { target: { value: '20' } });

    await waitFor(() => expect(getOverviewMock).toHaveBeenLastCalledWith(10, false, 5, 20), { timeout: 2000 });
  });

  it('严格机会无候选时给出引导空态，并可一键切到隔日价值', async () => {
    // SWR 按 key 缓存了上一个用例的榜单数据，这里换 TOP 值走未缓存 key
    window.localStorage.setItem('dsa_market_quant_top_n_v2', '3');
    getOverviewMock.mockResolvedValue({
      ...overview,
      dataStandard: { ...overview.dataStandard, strictOpportunityCount: 0, strictOpportunityRatioPct: 0 },
      rankings: { ...overview.rankings, strictOpportunity: [] },
    });
    render(<MarketQuantPanel />);

    // 默认显示隔日价值，需切到严格机会才能看到空态（等榜单按钮渲出即数据已就绪）
    fireEvent.click(await screen.findByRole('button', { name: '严格机会' }));
    expect(await screen.findByText('严格机会暂无候选')).toBeInTheDocument();
    // 空态不再渲染表头，避免整块空白
    expect(screen.queryByText('预期收益/风险')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '查看隔日价值候选' }));
    expect(await screen.findByText('最有价值：今天买、隔天卖候选')).toBeInTheDocument();
    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
  });

  it('展示打板个股（全量涨停梯队）并可点选', async () => {
    const onSelectStock = vi.fn();
    render(<MarketQuantPanel onSelectStock={onSelectStock} />);

    expect(await screen.findByText('打板个股 · 全量涨停梯队')).toBeInTheDocument();
    expect(await screen.findByText('新华传媒')).toBeInTheDocument();
    // 首板同样在池内（不再只收连板）
    expect(screen.getByText('晨光新材')).toBeInTheDocument();
    expect(screen.getByText('最高 9 连板')).toBeInTheDocument();
    expect(screen.getByText('9 连板')).toBeInTheDocument();
    expect(screen.getByText('断层 3 板')).toBeInTheDocument();
    // 炸板回封标注 + 昨日晋级率（打板环境参考）
    expect(screen.getAllByText('炸板回封').length).toBeGreaterThan(0);
    expect(screen.getByText(/1→2板 24.2%/)).toBeInTheDocument();

    // 新增「综合分/评级」「预测四价」列 + 排序口径 + 评分数据时间
    expect(screen.getByText('综合分/评级')).toBeInTheDocument();
    expect(screen.getByText('预测四价')).toBeInTheDocument();
    expect(screen.getByText('71.4')).toBeInTheDocument();
    expect(screen.getByText('B')).toBeInTheDocument();
    expect(screen.getByText('7.12')).toBeInTheDocument();
    expect(screen.getByText('Kronos 面板')).toBeInTheDocument();
    expect(screen.getByText(/按甲乙综合评分降序/)).toBeInTheDocument();
    expect(screen.getByText(/评分数据/)).toBeInTheDocument();

    // 新增「涨停概率」列 + 上行空间（预测最高，融合口径）+ 概率口径说明
    expect(screen.getByText('涨停概率')).toBeInTheDocument();
    expect(screen.getByText('46.9%')).toBeInTheDocument();
    expect(screen.getByText(/预测最高/)).toBeInTheDocument();
    expect(screen.getByLabelText('四价与涨停概率不一致')).toBeInTheDocument();
    expect(screen.getByText('幅度参考')).toBeInTheDocument();
    // 默认限高只露 4~5 行，可展开/收起
    const expandToggle = screen.getByRole('button', { name: /展开全部/ });
    expect(document.getElementById('market-quant-board-table')?.className).toContain('max-h-[236px]');
    fireEvent.click(expandToggle);
    expect(document.getElementById('market-quant-board-table')?.className).not.toContain('max-h-[236px]');
    expect(screen.getByText(/涨停概率口径/)).toBeInTheDocument();

    // 新增「ROE」独立列（年报加权，与详情页基本面块同源）
    expect(screen.getByText('ROE')).toBeInTheDocument();
    expect(screen.getByText('13.44%')).toBeInTheDocument();

    fireEvent.click(screen.getByText('新华传媒'));
    expect(onSelectStock).toHaveBeenCalledWith('600825');
  });

  it('涨停概率列悬停展示逐因子倍率与依据（项目 Tooltip，非原生 title）', async () => {
    render(<MarketQuantPanel />);
    await screen.findByText('新华传媒');

    fireEvent.mouseEnter(screen.getByText('46.9%'));

    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent('封单强度 6.63% ×1.15');
    expect(tip).toHaveTextContent('首封 09:25:00 ×1.35');
    expect(tip).toHaveTextContent(/基准：昨日 1 板→今日晋级率 24\.2%/);
  });

  it('按「首板」筛选后只保留首板个股', async () => {
    render(<MarketQuantPanel />);
    await screen.findByText('新华传媒');

    fireEvent.click(screen.getByRole('button', { name: '首板' }));

    expect(await screen.findByText('晨光新材')).toBeInTheDocument();
    expect(screen.queryByText('新华传媒')).not.toBeInTheDocument();
  });
});
