import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ReportOverview } from '../ReportOverview';
import { RelatedBoardsSection } from '../RelatedBoardsSection';
import { MULTI_DIMENSION_ASK_FLAG } from '../../../utils/askStockPrompt';

const { mockNavigate } = vi.hoisted(() => ({ mockNavigate: vi.fn() }));

vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

beforeEach(() => {
  mockNavigate.mockReset();
});

const baseMeta = {
  queryId: 'q-1',
  stockCode: '600519',
  stockName: '贵州茅台',
  reportType: 'detailed' as const,
  reportLanguage: 'zh' as const,
  createdAt: '2026-03-21T08:00:00Z',
};

const baseSummary = {
  analysisSummary: '趋势维持强势',
  operationAdvice: '继续观察买点',
  trendPrediction: '短线震荡偏强',
  sentimentScore: 78,
};

describe('ReportOverview', () => {
  it('renders final market phase and partial-bar labels from report metadata', () => {
    render(
      <ReportOverview
        meta={{
          ...baseMeta,
          marketPhaseSummary: {
            market: 'cn',
            phase: 'intraday',
            marketLocalTime: '2026-03-21T10:30:00+08:00',
            sessionDate: '2026-03-21',
            effectiveDailyBarDate: '2026-03-20',
            isTradingDay: true,
            isMarketOpenNow: true,
            isPartialBar: true,
            minutesToOpen: null,
            minutesToClose: 150,
            triggerSource: 'api',
            analysisIntent: 'auto',
            warnings: [],
          },
        }}
        summary={baseSummary}
      />,
    );

    expect(screen.getByLabelText('市场阶段: CN · 盘中')).toBeInTheDocument();
    expect(screen.getByText('市场阶段: CN · 盘中')).toBeVisible();
    expect(screen.getByLabelText('日线未完成')).toBeInTheDocument();
  });

  it('renders English final market phase and partial-bar labels', () => {
    render(
      <ReportOverview
        meta={{
          ...baseMeta,
          reportLanguage: 'en',
          marketPhaseSummary: {
            market: 'us',
            phase: 'postmarket',
            marketLocalTime: '2026-03-21T16:30:00-04:00',
            sessionDate: '2026-03-21',
            effectiveDailyBarDate: '2026-03-21',
            isTradingDay: true,
            isMarketOpenNow: false,
            isPartialBar: true,
            minutesToOpen: null,
            minutesToClose: null,
            triggerSource: 'api',
            analysisIntent: 'auto',
            warnings: [],
          },
        }}
        summary={baseSummary}
      />,
    );

    expect(screen.getByLabelText('Market phase: US · Post-market')).toBeInTheDocument();
    expect(screen.getByLabelText('Partial bar')).toBeInTheDocument();
  });

  it('renders unknown final phase without partial-bar label', () => {
    render(
      <ReportOverview
        meta={{
          ...baseMeta,
          marketPhaseSummary: {
            market: null,
            phase: 'unknown',
            marketLocalTime: null,
            sessionDate: null,
            effectiveDailyBarDate: null,
            isTradingDay: null,
            isMarketOpenNow: null,
            isPartialBar: false,
            minutesToOpen: null,
            minutesToClose: null,
            triggerSource: 'api',
            analysisIntent: 'auto',
            warnings: ['calendar_unavailable'],
          },
        }}
        summary={baseSummary}
      />,
    );

    expect(screen.getByText('市场阶段: 阶段未知')).toBeVisible();
    expect(screen.queryByText('日线未完成')).not.toBeInTheDocument();
  });

  it('does not render a market phase placeholder for legacy reports', () => {
    render(<ReportOverview meta={baseMeta} summary={baseSummary} />);

    expect(screen.queryByText(/市场阶段/)).not.toBeInTheDocument();
    expect(screen.queryByText('日线未完成')).not.toBeInTheDocument();
  });

  it('renders compact decision metrics and next-day Kronos OHLC', async () => {
    render(
      <ReportOverview
        meta={baseMeta}
        summary={{
          ...baseSummary,
          action: 'hold',
          actionLabel: '持股待涨',
          sentimentLabel: '中性',
        }}
        strategy={{
          idealBuy: '61.80',
          stopLoss: '58.20',
          takeProfit: '68.50',
        }}
        kronosForecast={{
          lastClose: 63.17,
          predFinalClose: 64.20,
          predChangePct: 1.63,
          predMaxClose: 64.60,
          predMinClose: 62.80,
          upDays: 1,
          downDays: 0,
          upRatio: 1,
          nextDayOpen: 63.30,
          nextDayHigh: 64.60,
          nextDayLow: 62.80,
          nextDayClose: 64.20,
          nextDayChangePct: 1.63,
          nextDayProbUp: 72,
          nextDayConfidence: 68,
          nextDayRangeLow: 62.8,
          nextDayRangeHigh: 64.6,
          nextDayActionLabel: '偏多',
        }}
      />,
    );

    expect(screen.queryByText('Kronos K线未来一天')).not.toBeInTheDocument();
    expect(await screen.findByTestId('stock-outlook-panel')).toBeVisible();
    expect(screen.getByText('持股待涨')).toBeVisible();
    expect(screen.getByText('61.80')).toBeVisible();
  });

  it('renders related boards with leading and lagging markers', () => {
    render(<RelatedBoardsSection language="zh" details={{
      belongBoards: [
        { name: ' 白酒 ', type: '行业' },
        { name: '消费', type: '概念' },
        { name: '新能源' },
      ],
      sectorRankings: {
        top: [{ name: '白酒', changePct: 2.31 }],
        bottom: [{ name: '新能源', changePct: -1.2 }],
      },
      conceptRankings: {
        top: [{ name: '消费', changePct: 4.56 }],
        bottom: [],
      },
    }} />);

    expect(screen.getByText('关联板块')).toBeInTheDocument();
    expect(screen.getByText('白酒')).toBeInTheDocument();
    expect(screen.getAllByText('领涨')).toHaveLength(2);
    expect(screen.getByText('+2.31%')).toBeInTheDocument();
    expect(screen.getByText('+4.56%')).toBeInTheDocument();
    expect(screen.getByText('领跌')).toBeInTheDocument();
    expect(screen.getByText('-1.20%')).toBeInTheDocument();
    expect(screen.queryByText('中性')).not.toBeInTheDocument();
  });

  it('does not apply industry ranking to a concept board with the same name', () => {
    render(<RelatedBoardsSection language="zh" details={{ belongBoards: [{ name: '白酒', type: '概念' }], sectorRankings: { top: [{ name: '白酒', changePct: 2.31 }], bottom: [] }, conceptRankings: { top: [], bottom: [{ name: '白酒', changePct: -3.2 }] } }} />);

    expect(screen.getByText('白酒')).toBeInTheDocument();
    expect(screen.getByText('关联板块')).toBeInTheDocument();
    expect(screen.getByText('领跌')).toBeInTheDocument();
    expect(screen.getByText('-3.20%')).toBeInTheDocument();
    expect(screen.queryByText('+2.31%')).not.toBeInTheDocument();
  });

  it('renders untyped boards in a single related-board row with ranking matches', () => {
    const conceptRankingBoard = '榜单样例甲';
    const fallbackConceptBoard = '未标注板块';
    const sectorRankingBoard = '榜单样例乙';

    render(<RelatedBoardsSection language="zh" details={{ belongBoards: [{ name: conceptRankingBoard }, { name: fallbackConceptBoard }, { name: sectorRankingBoard }], sectorRankings: { top: [{ name: sectorRankingBoard, changePct: 1.11 }], bottom: [] }, conceptRankings: { top: [{ name: conceptRankingBoard, changePct: 3.21 }], bottom: [] } }} />);

    const relatedBoardsRegion = screen.getByRole('region', { name: '关联板块' });

    expect(within(relatedBoardsRegion).getByText(sectorRankingBoard)).toBeInTheDocument();
    expect(within(relatedBoardsRegion).getByText(conceptRankingBoard)).toBeInTheDocument();
    expect(within(relatedBoardsRegion).getByText(fallbackConceptBoard)).toBeInTheDocument();
    expect(within(relatedBoardsRegion).getByText('+3.21%')).toBeInTheDocument();
  });

  it('places related boards below action advice in one horizontal row', () => {
    const { container } = render(
      <>
        <ReportOverview meta={baseMeta} summary={baseSummary} />
        <RelatedBoardsSection
          language="zh"
          details={{
            belongBoards: [
              { name: '白酒', type: '行业' },
              { name: '消费', type: '概念' },
              { name: '高端制造' },
              { name: '沪股通' },
            ],
          }}
        />
      </>,
    );

    const actionAdviceTitle = screen.getByText('操作建议');
    const relatedBoardsRegion = screen.getByRole('region', { name: '关联板块' });
    const boardLists = container.querySelectorAll('.home-related-board-list');

    expect(actionAdviceTitle.compareDocumentPosition(relatedBoardsRegion) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText('关联板块')).toBeInTheDocument();
    expect(screen.getByText('沪股通')).toBeInTheDocument();
    expect(boardLists[0]).toHaveClass(
      'home-related-board-list',
      'flex',
      'w-full',
      'min-w-0',
      'flex-wrap',
      'items-start',
    );
  });

  it('shows board list when rankings are unavailable', () => {
    render(<RelatedBoardsSection language="zh" details={{ belongBoards: [{ name: '半导体', type: '行业' }] }} />);

    expect(screen.getByText('关联板块')).toBeInTheDocument();
    expect(screen.getByText('半导体')).toBeInTheDocument();
    expect(screen.queryByText('中性')).not.toBeInTheDocument();
    expect(screen.queryByText('领涨')).not.toBeInTheDocument();
    expect(screen.queryByText('领跌')).not.toBeInTheDocument();
  });

  it('shows only the board when a matching ranking has no change percent', () => {
    render(<RelatedBoardsSection language="zh" details={{ belongBoards: [{ name: '白酒', type: '行业' }], sectorRankings: { top: [{ name: '白酒' }], bottom: [] } }} />);

    expect(screen.getByText('关联板块')).toBeInTheDocument();
    expect(screen.getByText('白酒')).toBeInTheDocument();
    expect(screen.queryByText('行业')).not.toBeInTheDocument();
    // 无涨跌幅但位于 top 榜单：仍按榜单归属标记领涨
    expect(screen.getByText('领涨')).toBeInTheDocument();
    expect(screen.queryByText('领跌')).not.toBeInTheDocument();
  });

  it('hides related boards section when no boards are available', () => {
    render(<ReportOverview meta={baseMeta} summary={baseSummary} details={{ belongBoards: [] }} />);

    expect(screen.queryByText('板块联动')).not.toBeInTheDocument();
  });

  it('fails open on malformed ranking payloads', () => {
    render(<RelatedBoardsSection language="zh" details={{ belongBoards: [{ name: ' 白酒 ' }], sectorRankings: { top: {} as unknown as never[], bottom: [{ name: '白酒', changePct: '-2.5%' as unknown as number }] } }} />);

    expect(screen.getByText('关联板块')).toBeInTheDocument();
    expect(screen.getByText('白酒')).toBeInTheDocument();
    expect(screen.getByText('领跌')).toBeInTheDocument();
    expect(screen.getByText('-2.50%')).toBeInTheDocument();
  });

  it('navigates to the chat page with the multi-dimension auto flag', () => {
    render(<ReportOverview meta={baseMeta} summary={baseSummary} />);

    fireEvent.click(screen.getByRole('button', { name: '一键多维度问股' }));

    expect(mockNavigate).toHaveBeenCalledTimes(1);
    const target = mockNavigate.mock.calls[0][0] as string;
    expect(target.startsWith('/chat?')).toBe(true);
    const params = new URLSearchParams(target.slice('/chat?'.length));
    expect(params.get('stock')).toBe('600519');
    expect(params.get('name')).toBe('贵州茅台');
    expect(params.get('auto')).toBe(MULTI_DIMENSION_ASK_FLAG);
  });

  it('hides the multi-dimension ask button for market review reports', () => {
    render(
      <ReportOverview
        meta={{ ...baseMeta, reportType: 'market_review' }}
        summary={baseSummary}
      />,
    );

    expect(screen.queryByRole('button', { name: '一键多维度问股' })).not.toBeInTheDocument();
  });
});
