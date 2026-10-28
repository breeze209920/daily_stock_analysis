import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { ReportOverview } from '../ReportOverview';
import { RelatedBoardsSection } from '../RelatedBoardsSection';
import { buildFourPriceDecision } from '../../../utils/fourPriceDecision';

// 市场阶段 / 分类 / 竞价 / 多维度问股已上提到中控台页眉的 ReportMetaChips，
// 相关断言随组件迁到 __tests__/ReportMetaChips.test.tsx。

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
  beforeEach(() => {
    // 核心洞察的手动显隐记在 localStorage，用例之间必须隔离，否则会互相污染默认自动态
    window.localStorage.clear();
  });

  it('uses a 70/30 layout for core insight and direction', () => {
    render(
      <ReportOverview
        meta={baseMeta}
        summary={baseSummary}
        insightAside={<div>长线方向（3日）</div>}
      />,
    );

    expect(screen.getByTestId('report-insight-layout')).toHaveClass(
      'md:grid-cols-[minmax(0,7fr)_minmax(0,3fr)]',
    );
  });

  it('collapses core insight when the host hides it but keeps the direction aside', () => {
    render(
      <ReportOverview
        meta={baseMeta}
        summary={baseSummary}
        hideCoreInsight
        insightAside={<div>长线方向（3日）</div>}
      />,
    );

    const layout = screen.getByTestId('report-insight-layout');
    expect(layout).toHaveAttribute('data-core-insight', 'hidden');
    // 正文收起，标题行仍在：保留「展开」入口，用户可手动恢复
    expect(screen.queryByText('趋势维持强势')).not.toBeInTheDocument();
    expect(within(layout).getByText('长线方向（3日）')).toBeInTheDocument();
    expect(within(layout).getByRole('button', { name: '展开核心洞察' }))
      .toHaveAttribute('aria-expanded', 'false');
  });

  it('keeps a one-line collapsed header when hidden without a direction aside', () => {
    render(<ReportOverview meta={baseMeta} summary={baseSummary} hideCoreInsight />);
    const layout = screen.getByTestId('report-insight-layout');
    expect(layout).toHaveAttribute('data-core-insight', 'hidden');
    expect(screen.getByRole('button', { name: '展开核心洞察' })).toBeInTheDocument();
  });

  it('expands a collapsed insight on demand and remembers the choice', () => {
    render(<ReportOverview meta={baseMeta} summary={baseSummary} hideCoreInsight />);

    fireEvent.click(screen.getByRole('button', { name: '展开核心洞察' }));

    expect(screen.getByText('趋势维持强势')).toBeInTheDocument();
    expect(screen.getByTestId('report-insight-layout')).toHaveAttribute('data-core-insight', 'shown');
    expect(window.localStorage.getItem('dsa.reportOverview.coreInsight')).toBe('shown');
  });

  it('lets the user collapse an insight the host would keep open', () => {
    render(<ReportOverview meta={baseMeta} summary={baseSummary} />);

    fireEvent.click(screen.getByRole('button', { name: '收起核心洞察' }));

    expect(screen.queryByText('趋势维持强势')).not.toBeInTheDocument();
    expect(window.localStorage.getItem('dsa.reportOverview.coreInsight')).toBe('hidden');
  });

  it('keeps market sentiment from the original report instead of the four-price decision', () => {
    const decision = buildFourPriceDecision({
      prediction: {
        open: 64,
        high: 66,
        low: 62,
        close: 65,
        prevClose: 62,
        confidence: 70,
        probUp: 75,
      },
      summary: baseSummary,
      currentPrice: 63,
    });
    expect(decision.sentimentScore).not.toBe(48);

    render(
      <ReportOverview
        meta={baseMeta}
        summary={{ ...baseSummary, sentimentScore: 48, sentimentLabel: '中性' }}
        resolvedFourPriceDecision={decision}
      />,
    );

    const sentimentLabel = screen.getByText('市场情绪').parentElement?.parentElement;
    expect(sentimentLabel).toHaveTextContent('48');
    expect(sentimentLabel).toHaveTextContent('中性');
    expect(sentimentLabel).not.toHaveTextContent(String(decision.sentimentScore));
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
});
