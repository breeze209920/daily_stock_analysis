import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SWRConfig } from 'swr';
import { StockBar } from '../StockBar';

const { quotesRef, getLatestTaskMock } = vi.hoisted(() => ({
  quotesRef: { value: new Map<string, any>() },
  getLatestTaskMock: vi.fn(),
}));

vi.mock('../../../api/valueAssessment', () => ({
  valueAssessmentApi: {
    getValueAssessments: vi.fn().mockResolvedValue({ items: [], last_updated_at: null }),
    refreshValueAssessments: vi.fn(),
    getValueAssessmentHistory: vi.fn(),
  },
}));

vi.mock('../../../hooks', async () => {
  const actual = await vi.importActual<typeof import('../../../hooks')>('../../../hooks');
  return {
    ...actual,
    useRealtimeQuotesBatch: () => ({ quotes: quotesRef.value, isLoading: false }),
  };
});

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: { getLockedStocks: vi.fn().mockResolvedValue({ success: true, data: [] }) },
}));

vi.mock('../../../api/screening', () => ({
  screeningApi: { getLatestTask: (...args: unknown[]) => getLatestTaskMock(...args) },
}));

vi.mock('../../../stores/t0Store', () => {
  const state = { t0Watchlist: [] as string[], toggleT0: vi.fn(), ensureT0: vi.fn() };
  const useT0Store = Object.assign(
    (selector: (snapshot: typeof state) => unknown) => selector(state),
    { getState: () => state },
  );
  return {
    useT0Store,
    normalizeT0Code: (code: string) =>
      code.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, ''),
  };
});

vi.mock('../../../hooks/usePriceAlert', () => ({
  getStockPriceAlerts: vi.fn(() => []),
  removePriceAlert: vi.fn(),
}));

vi.mock('../../../utils/notificationUtils', () => ({
  sendNotification: vi.fn(),
}));

vi.mock('framer-motion', async () => {
  const React = await import('react');
  const cache = new Map<string, any>();
  const make = (tag: string) => (props: any) => React.createElement(tag, props);
  return {
    motion: new Proxy({}, {
      get: (_t, tag: string) => {
        if (!cache.has(tag)) cache.set(tag, make(tag));
        return cache.get(tag);
      },
    }),
    LayoutGroup: ({ children }: any) => React.createElement(React.Fragment, null, children),
    AnimatePresence: ({ children }: any) => React.createElement(React.Fragment, null, children),
  };
});

vi.mock('../../common', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../common')>();
  return {
    ...actual,
    ScrollArea: ({ children }: any) => <div>{children}</div>,
  };
});

vi.mock('../../dashboard', () => ({
  DashboardStateBlock: (props: any) => <div>{props.title}</div>,
}));

vi.mock('../StockBarItem', () => ({
  StockBarItemComponent: (props: any) => <div>item:{props.item.stockName}</div>,
}));

vi.mock('../../lockedStocks/TransactionLedgerModal', () => ({ TransactionLedgerModal: () => null }));

const TASK = {
  id: 1,
  status: 'completed',
  strategy_name: '麻雀战法',
  created_at: '2026-08-09T09:30:00',
  completed_at: '2026-08-09T09:31:00',
  final_stocks: [
    {
      code: '301091',
      name: '深城交',
      score: 86,
      stars: 4,
      reason: 'AI 城市治理订单放量，业绩扭亏为盈，趋势回踩支撑',
      short_term: '偏多',
      mid_term: '看多',
      long_term: '关注',
      risk: '短期涨幅较大，注意冲高回落风险',
      advice: '逢低分批',
      price: 31.2,
      change_pct: 2.1,
      sparrow: {
        signal: '确定性建仓',
        score: 82,
        trade_card: { buy_price_low: 30.5, buy_price_high: 31.0, take_profit_price: 33.5, stop_loss_price: 29.0 },
      },
    },
  ],
};

describe('StockBar 今日推荐卡片增强', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    quotesRef.value = new Map([['301091', { price: 31.2, changePct: 2.1, volumeRatio: 1.8, amount: 2.5e8 }]]);
    getLatestTaskMock.mockResolvedValue(TASK);
  });

  it('展示精选池卡片：推荐理由、短期观点、评分、现价与涨跌幅', async () => {
    render(<StockBar
      items={[{ id: 1, stockCode: '600519', stockName: '贵州茅台', sentimentScore: 60, operationAdvice: '观望', analysisCount: 1, lastAnalysisTime: new Date().toISOString() }]}
      isLoading={false}
      onItemClick={vi.fn()}
    />);

    // 今日推荐卡片（有推荐池时默认落到 today 选项卡）
    await waitFor(() => {
      expect(screen.getByText(/深城交/)).toBeInTheDocument();
    });
    expect(screen.getByText(/AI 城市治理订单放量/)).toBeInTheDocument(); // 推荐理由
    expect(screen.getByText(/短期 偏多/)).toBeInTheDocument();           // 短期观点
    expect(screen.getByText(/86分/)).toBeInTheDocument();                // 评分徽章
    expect(screen.getByText('31.20')).toBeInTheDocument();               // 现价
    expect(screen.getByText('+2.10%')).toBeInTheDocument();              // 涨跌幅
  });

  it('旧任务结果显式标注「非今日」，避免「今日推荐」误导', async () => {
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={[{ id: 1, stockCode: '600519', stockName: '贵州茅台', sentimentScore: 60, operationAdvice: '观望', analysisCount: 1, lastAnalysisTime: new Date().toISOString() }]}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );

    await waitFor(() => {
      expect(screen.getByText(/深城交/)).toBeInTheDocument();
    });
    expect(screen.getByText('非今日')).toBeInTheDocument();
  });

  it('今日完成的推荐不显示「非今日」标识', async () => {
    const now = new Date().toISOString();
    getLatestTaskMock.mockResolvedValue({ ...TASK, created_at: now, completed_at: now });
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={[{ id: 1, stockCode: '600519', stockName: '贵州茅台', sentimentScore: 60, operationAdvice: '观望', analysisCount: 1, lastAnalysisTime: now }]}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );

    await waitFor(() => {
      expect(screen.getByText(/深城交/)).toBeInTheDocument();
    });
    expect(screen.queryByText('非今日')).not.toBeInTheDocument();
  });
});
