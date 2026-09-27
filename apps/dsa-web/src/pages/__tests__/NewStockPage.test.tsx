import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import NewStockPage from '../NewStockPage';

const {
  listMock,
  statsMock,
  alertsTodayMock,
  refreshMock,
  reviewMock,
  mutateListMock,
  mutateStatsMock,
} = vi.hoisted(() => ({
  listMock: vi.fn(),
  statsMock: vi.fn(),
  alertsTodayMock: vi.fn(),
  refreshMock: vi.fn(),
  reviewMock: vi.fn(),
  mutateListMock: vi.fn(),
  mutateStatsMock: vi.fn(),
}));

const swrState: { list: any; stats: any; alerts: any } = {
  list: null,
  stats: null,
  alerts: null,
};

vi.mock('swr', () => ({
  default: (key: unknown) => {
    const resolvedKey = Array.isArray(key) ? key[0] : key;
    if (resolvedKey === 'new-stocks-stats') {
      return { data: swrState.stats, isLoading: false, error: null, mutate: mutateStatsMock };
    }
    if (resolvedKey === 'new-stocks-alerts-today') {
      return { data: swrState.alerts, isLoading: false, error: null };
    }
    return { data: swrState.list, isLoading: false, error: null, mutate: mutateListMock };
  },
}));

vi.mock('../../api/newStocks', () => ({
  newStocksApi: {
    list: listMock,
    stats: statsMock,
    alertsToday: alertsTodayMock,
    refresh: refreshMock,
    review: reviewMock,
  },
}));

vi.mock('../../components/common', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    notification: { success: vi.fn(), warning: vi.fn(), info: vi.fn(), error: vi.fn() },
  };
});

function makeItem(over: Record<string, unknown> = {}) {
  return {
    code: '300750',
    name: '宁德时代',
    listingDate: '2026-09-20',
    firstTradingDate: '2026-09-22',
    regularStartDate: null,
    board: 'gem',
    boardLabel: '创业板',
    noLimitTradingDays: 5,
    afterLimitPct: 20,
    tradingDaysElapsed: 2,
    remainingWindowDays: 3,
    state: 'in_window',
    stateLabel: '创业板 · 无涨跌幅 第 3/5 日',
    verified: true,
    verifiedBy: 'multi_source',
    conflict: false,
    conflictDetail: null,
    reviewStatus: 'none',
    reviewNote: null,
    reviewedAt: null,
    lastComputedAt: '2026-09-25T09:00:00',
    sources: [{ key: 'akshare', label: 'Akshare', value: '2026-09-20', ok: true }],
    evidence: { firstBar: '2026-09-22', barsCount: 3, ipoDate: '2026-09-20' },
    ...over,
  };
}

const defaultStats = {
  total: 12,
  verified: 9,
  conflicts: 1,
  unverified: 2,
  reviewed: 5,
  corrected: 1,
  accuracyPct: 92.5,
  windowDays: 5,
  generatedAt: '2026-09-25T09:00:00',
  suggestions: ['补充北交所数据源'],
};

beforeEach(() => {
  vi.clearAllMocks();
  swrState.list = { items: [makeItem()], updatedAt: '2026-09-25T09:00:00', windowTradingDays: 5 };
  swrState.stats = { ...defaultStats };
  swrState.alerts = null;
});

describe('NewStockPage', () => {
  it('渲染统计卡与新股列表', () => {
    render(<NewStockPage />);

    expect(screen.getByText('跟踪中')).toBeInTheDocument();
    expect(screen.getByText('12')).toBeInTheDocument();
    expect(screen.getByText('92.5%')).toBeInTheDocument();
    expect(screen.getByText('宁德时代')).toBeInTheDocument();
    expect(screen.getByText('300750')).toBeInTheDocument();
    expect(screen.getByText(/补充北交所数据源/)).toBeInTheDocument();
    expect(screen.getByRole('option', { name: '无涨跌幅期内' })).toBeInTheDocument();
    expect(screen.getAllByText('无涨跌幅期内').length).toBeGreaterThan(0);
    expect(screen.queryByText('5 天期内')).toBeNull();
  });

  it('无涨跌幅期内显示剩余交易日倒计时', () => {
    swrState.list = {
      items: [makeItem({ remainingWindowDays: 3 })],
      updatedAt: '2026-09-25T09:00:00',
      windowTradingDays: 5,
    };

    render(<NewStockPage />);

    expect(screen.getByText('剩 3 个交易日')).toBeInTheDocument();
  });

  it('创业板新股显示「剩 N 个交易日」倒计时', () => {
    swrState.list = {
      items: [
        makeItem({
          board: 'gem',
          boardLabel: '创业板',
          noLimitTradingDays: 5,
          afterLimitPct: 20,
          remainingWindowDays: 2,
          state: 'in_window',
          stateLabel: '创业板 · 无涨跌幅 第 4/5 日',
        }),
      ],
      updatedAt: '2026-09-25T09:00:00',
      windowTradingDays: 5,
    };

    render(<NewStockPage />);

    expect(screen.getByText('剩 2 个交易日')).toBeInTheDocument();
  });

  it('北交所新股显示「首日无涨跌幅」且不显示剩余交易日', () => {
    swrState.list = {
      items: [
        makeItem({
          code: '830799',
          name: '艾融软件',
          board: 'bse',
          boardLabel: '北交所',
          noLimitTradingDays: 1,
          afterLimitPct: 30,
          remainingWindowDays: 0,
          state: 'in_window',
          stateLabel: '北交所 · 首日无涨跌幅',
        }),
      ],
      updatedAt: '2026-09-25T09:00:00',
      windowTradingDays: 5,
    };

    render(<NewStockPage />);

    expect(screen.getByText('首日无涨跌幅')).toBeInTheDocument();
    expect(screen.queryByText(/剩 \d+ 个交易日/)).toBeNull();
  });

  it('主板新股显示「首日 ±44%/−36%」', () => {
    swrState.list = {
      items: [
        makeItem({
          code: '600519',
          name: '贵州茅台',
          board: 'main',
          boardLabel: '主板',
          noLimitTradingDays: 0,
          afterLimitPct: 10,
          remainingWindowDays: 0,
          state: 'in_window',
          stateLabel: '主板 · 首日 ±44%/−36%',
        }),
      ],
      updatedAt: '2026-09-25T09:00:00',
      windowTradingDays: 5,
    };

    render(<NewStockPage />);

    expect(screen.getByText('首日 ±44%/−36%')).toBeInTheDocument();
  });

  it('交易所名录命中显示权威名录标签', () => {
    swrState.list = {
      items: [makeItem({ verified: true, verifiedBy: 'exchange', conflict: false })],
      updatedAt: '2026-09-25T09:00:00',
      windowTradingDays: 5,
    };

    render(<NewStockPage />);

    expect(screen.getByText('权威名录')).toBeInTheDocument();
  });

  it('冲突行显示待复核标记', () => {
    swrState.list = {
      items: [makeItem({ verified: false, conflict: true, conflictDetail: '上市日不一致' })],
      updatedAt: '2026-09-25T09:00:00',
      windowTradingDays: 5,
    };

    render(<NewStockPage />);

    expect(screen.getByText('多源冲突·待复核')).toBeInTheDocument();
  });

  it('复核抽屉提交后调用 review 接口', async () => {
    reviewMock.mockResolvedValue(makeItem({ reviewStatus: 'confirmed' }));

    render(<NewStockPage />);

    fireEvent.click(screen.getByRole('button', { name: '复核 300750' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText('Akshare')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '提交复核' }));
    fireEvent.click(await screen.findByRole('button', { name: '提交' }));

    await waitFor(() => {
      expect(reviewMock).toHaveBeenCalledWith('300750', expect.objectContaining({ decision: 'confirm' }));
    });
  });

  it('无数据时展示空态', () => {
    swrState.list = { items: [], updatedAt: null, windowTradingDays: 5 };
    swrState.stats = null;

    render(<NewStockPage />);

    expect(screen.getByText('暂无新股跟踪数据')).toBeInTheDocument();
  });
});
