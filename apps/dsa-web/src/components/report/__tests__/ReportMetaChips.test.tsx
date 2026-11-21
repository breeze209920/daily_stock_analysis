import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { ReportMetaChips } from '../ReportMetaChips';
import { MULTI_DIMENSION_ASK_FLAG } from '../../../utils/askStockPrompt';
import type { ReportMeta } from '../../../types/analysis';

const { mockNavigate } = vi.hoisted(() => ({ mockNavigate: vi.fn() }));

vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

vi.mock('../../../api/stockCategory', () => ({
  stockCategoryApi: {
    getCategories: vi.fn().mockResolvedValue([]),
    getBatchTags: vi.fn().mockResolvedValue({}),
  },
}));

vi.mock('../../../api/callAuction', () => ({
  callAuctionApi: {
    getEvaluation: vi.fn().mockResolvedValue(null),
  },
}));

beforeEach(() => {
  mockNavigate.mockReset();
});

const baseMeta: ReportMeta = {
  queryId: 'q-1',
  stockCode: '600519',
  stockName: '贵州茅台',
  reportType: 'detailed',
  reportLanguage: 'zh',
  createdAt: '2026-03-21T08:00:00Z',
};

const renderChips = (meta: ReportMeta) =>
  render(
    <MemoryRouter>
      <ReportMetaChips meta={meta} />
    </MemoryRouter>,
  );

describe('ReportMetaChips', () => {
  it('renders final market phase and partial-bar labels from report metadata', () => {
    renderChips({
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
    });

    expect(screen.getByLabelText('市场阶段: CN · 盘中')).toBeInTheDocument();
    expect(screen.getByText('市场阶段: CN · 盘中')).toBeVisible();
    expect(screen.getByLabelText('日线未完成')).toBeInTheDocument();
  });

  it('renders English final market phase and partial-bar labels', () => {
    renderChips({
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
    });

    expect(screen.getByLabelText('Market phase: US · Post-market')).toBeInTheDocument();
    expect(screen.getByLabelText('Partial bar')).toBeInTheDocument();
  });

  it('renders unknown final phase without partial-bar label', () => {
    renderChips({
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
    });

    expect(screen.getByText('市场阶段: 阶段未知')).toBeVisible();
    expect(screen.queryByText('日线未完成')).not.toBeInTheDocument();
  });

  it('does not render a market phase placeholder for legacy reports', () => {
    renderChips(baseMeta);

    expect(screen.queryByText(/市场阶段/)).not.toBeInTheDocument();
    expect(screen.queryByText('日线未完成')).not.toBeInTheDocument();
  });

  it('navigates to the chat page with the multi-dimension auto flag', () => {
    renderChips(baseMeta);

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
    renderChips({ ...baseMeta, reportType: 'market_review' });

    expect(screen.queryByRole('button', { name: '一键多维度问股' })).not.toBeInTheDocument();
  });
});
