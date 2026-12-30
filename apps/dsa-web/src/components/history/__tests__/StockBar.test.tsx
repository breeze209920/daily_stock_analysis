import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React, { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SWRConfig } from 'swr';
import { notification } from '../../common/Message';
import { StockBar } from '../StockBar';
import type { StockBarItem as StockBarItemType } from '../../../types/analysis';
import { valueAssessmentApi } from '../../../api/valueAssessment';
import { newsLinkApi } from '../../../api/newsLink';
import { screeningApi } from '../../../api/screening';
import { useStockPoolStore } from '../../../stores/stockPoolStore';

vi.mock('../../../api/valueAssessment', () => ({
  valueAssessmentApi: {
    getValueAssessments: vi.fn(),
    refreshValueAssessments: vi.fn(),
    getValueAssessmentHistory: vi.fn(),
  },
}));

vi.mock('../../../api/screening', () => ({
  screeningApi: { getLatestTask: vi.fn() },
}));

vi.mock('../../../api/newsLink', () => ({
  newsLinkApi: {
    getLinkedStocks: vi.fn(),
    getStockSignal: vi.fn(),
  },
}));

const { getEngineSignalsMock } = vi.hoisted(() => ({ getEngineSignalsMock: vi.fn() }));
vi.mock('../../../api/stocks', () => ({
  stocksApi: { getEngineSignals: getEngineSignalsMock },
}));

const { youziOverviewMock } = vi.hoisted(() => ({ youziOverviewMock: vi.fn() }));
vi.mock('../../../api/youzi', () => ({
  youziApi: { overview: youziOverviewMock },
}));

// 可见行预热只负责"把可见的卡喂给行情预取"，预取本身的节流/去重在 quotePrefetch 用例里守
const { prefetchQuotesMock } = vi.hoisted(() => ({ prefetchQuotesMock: vi.fn() }));
const { getStocksMock } = vi.hoisted(() => ({
  getStocksMock: vi.fn().mockResolvedValue({ items: {}, missing: [], meta: null }),
}));
vi.mock('../../../utils/quotePrefetch', () => ({ prefetchQuotes: prefetchQuotesMock }));
vi.mock('../../../api/jiayiScore', () => ({
  jiayiScoreApi: {
    getStocks: getStocksMock,
    getMeta: vi.fn().mockResolvedValue(null),
  },
}));

let mockQuotes: Map<string, unknown> = new Map();
let mockLockedStocks: unknown[] = [];
/** 只记在 portfolio 账户、未走「标记买入」的真实持仓（复现个股栏持仓空白的场景） */
let mockPortfolioHoldings: Array<{ code: string; name: string; avgCost: number; quantity: number; price: number }> = [];
const { technicalDataRef } = vi.hoisted(() => ({
  technicalDataRef: {
    value: {
      strategyByCode: new Map(),
      chipByCode: new Map(),
      indicatorsByCode: new Map(),
    },
  },
}));

vi.mock('../../../hooks', async () => {
  const actual = await vi.importActual<typeof import('../../../hooks')>('../../../hooks');
  return {
    ...actual,
    useRealtimeQuotesBatch: () => ({ quotes: mockQuotes, isLoading: false }),
    useStockBarTechnicalData: () => technicalDataRef.value,
  };
});

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: {
    getLockedStocks: vi.fn().mockImplementation(() =>
      Promise.resolve({ success: true, data: mockLockedStocks }),
    ),
  },
}));

// 统一持仓快照：与右侧「我的持仓」同源。byCode 合并 lockedStocks（标记买入）
// 与 mockPortfolioHoldings（新增持仓记入 portfolio 账户），供持仓 tab 对齐用例使用。
vi.mock('../../../hooks/useHoldingsOverview', () => ({
  useHoldingsOverview: () => {
    const norm = (raw: string) => String(raw || '').toUpperCase().replace(/^(SH|SZ|BJ)(?=\d)/, '');
    const byCode = new Map<string, unknown>();
    for (const s of mockLockedStocks as Array<Record<string, unknown>>) {
      const code = norm(String(s.code ?? ''));
      const q = mockQuotes.get(code) as { price?: number } | undefined;
      byCode.set(code, {
        code,
        name: s.name || code,
        avgCost: Number(s.buy_price) || 0,
        quantity: Number(s.volume) || 0,
        price: Number(q?.price) || Number(s.buy_price) || 0,
        source: 'real',
      });
    }
    for (const h of mockPortfolioHoldings) {
      const code = norm(h.code);
      byCode.set(code, { ...h, code, source: 'real' });
    }
    return { byCode, holdingCount: byCode.size };
  },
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

// 做T信号尾盘纪律（北京时间 14:40 后强制平仓）会让全天任意时段跑测试产生时间依赖，
// 固定为非尾盘时段，保证用例在任何运行时间稳定通过
vi.mock('../../../utils/t0Shared', async () => {
  const actual = await vi.importActual<typeof import('../../../utils/t0Shared')>('../../../utils/t0Shared');
  return { ...actual, isSettlementPhaseNow: () => false };
});

const baseItem = (id: number, code: string, name: string): StockBarItemType => ({
  id,
  stockCode: code,
  stockName: name,
  sentimentScore: 60,
  operationAdvice: '观望',
  analysisCount: 1,
  lastAnalysisTime: '2026-08-04T02:00:00Z',
});

const items: StockBarItemType[] = [
  baseItem(1, '600519', '贵州茅台'),
  baseItem(2, '000001', '平安银行'),
  baseItem(3, '300750', '宁德时代'),
  baseItem(4, '002594', '比亚迪'),
];

const mockedGetAssessments = vi.mocked(valueAssessmentApi.getValueAssessments);
const mockedGetLinkedStocks = vi.mocked(newsLinkApi.getLinkedStocks);

// 放在文件靠前执行：LC 排序断言依赖评分快照 mock 的纯净初始态
describe('StockBar LC 排序', () => {
  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    mockPortfolioHoldings = [];
    getStocksMock.mockResolvedValue({ items: {}, missing: [], meta: null });
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({ items: [], cached: false });
  });

  afterEach(() => {
    getStocksMock.mockResolvedValue({ items: {}, missing: [], meta: null });
  });

  it('严格按预测 OHLC 的预LC 降序排列，无预测的卡片沉底（实时 LC 不参与排名）', async () => {
    // 预LC =（预测收盘 - 预测最低）/ 预测最低：茅台 +20% > 宁德 +10% > 平安 +5%
    getStocksMock.mockResolvedValue({
      items: {
        '600519': { prediction: { low: 10, close: 12 } },
        '300750': { prediction: { low: 10, close: 11 } },
        '000001': { prediction: { low: 10, close: 10.5 } },
      },
      missing: [],
      meta: null,
    });
    // 比亚迪没有预测四价，但实时 LC 高达 +50% —— 仍必须沉底
    mockQuotes = new Map([
      ['002594', { stockCode: '002594', price: 15, low: 10, changePct: 5 }],
    ]);
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar items={items} isLoading={false} onItemClick={vi.fn()} />
      </SWRConfig>,
    );
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    await waitFor(
      () => {
        expect(getStocksMock).toHaveBeenCalled();
        const buttons = screen.getAllByRole('button', { name: /历史记录$/ });
        const names = buttons.map((b) => b.getAttribute('aria-label') || '');
        const idx = (code: string) => names.findIndex((n) => n.includes(code));
        expect(idx('600519')).toBeGreaterThanOrEqual(0);
        expect(idx('600519')).toBeLessThan(idx('300750'));
        expect(idx('300750')).toBeLessThan(idx('000001'));
        expect(idx('000001')).toBeLessThan(idx('002594'));
      },
      { timeout: 4000 },
    );
  });
});

describe('StockBar 预LC 排序边界与脏数据', () => {
  const renderBar = () =>
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar items={items} isLoading={false} onItemClick={vi.fn()} />
      </SWRConfig>,
    );

  /** 读当前渲染顺序（卡片 aria-label 里含股票代码） */
  const readOrderedLabels = async (): Promise<string[]> => {
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    let labels: string[] = [];
    await waitFor(
      () => {
        expect(getStocksMock).toHaveBeenCalled();
        labels = screen
          .getAllByRole('button', { name: /历史记录$/ })
          .map((b) => b.getAttribute('aria-label') || '');
        // 4 条卡片全部渲染：不重复、不遗漏
        expect(labels).toHaveLength(items.length);
        const codes = items.map((i) => i.stockCode);
        codes.forEach((code) => expect(labels.filter((l) => l.includes(code))).toHaveLength(1));
      },
      { timeout: 4000 },
    );
    return labels;
  };

  const indexOfCode = (labels: string[], code: string) =>
    labels.findIndex((label) => label.includes(code));

  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    mockPortfolioHoldings = [];
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({ items: [], cached: false });
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
  });

  it('脏数据（Infinity / 0 / 超上限 / 收<低 / NaN）一律沉底，与卡片展示 -- 口径一致', async () => {
    const dirtyCases: Array<{ low: unknown; close: unknown; label: string }> = [
      { low: 10, close: Infinity, label: 'close=Infinity' },
      { low: 0, close: 12, label: 'low=0' },
      { low: 1e10, close: 1.2e10, label: '超 MAX_PRICE' },
      { low: 12, close: 10, label: '收<低' },
      { low: Number.NaN, close: 12, label: 'low=NaN' },
    ];

    for (const dirty of dirtyCases) {
      getStocksMock.mockResolvedValue({
        items: {
          '600519': { prediction: { low: 10, close: 12 } },
          '300750': { prediction: { low: 10, close: 11 } },
          '000001': { prediction: { low: 10, close: 10.5 } },
          '002594': { prediction: { low: dirty.low, close: dirty.close } },
        },
        missing: [],
        meta: null,
      });

      const view = renderBar();
      const labels = await readOrderedLabels();

      // 有效预LC 降序：茅台 +20% > 宁德 +10% > 平安 +5%；脏数据必须垫底
      expect(indexOfCode(labels, '600519'), dirty.label).toBeLessThan(indexOfCode(labels, '300750'));
      expect(indexOfCode(labels, '300750'), dirty.label).toBeLessThan(indexOfCode(labels, '000001'));
      expect(indexOfCode(labels, '000001'), dirty.label).toBeLessThan(indexOfCode(labels, '002594'));
      view.unmount();
    }
  });

  it('预LC 完全相同的卡片按股票代码升序稳定排列，多次渲染不抖动', async () => {
    getStocksMock.mockResolvedValue({
      items: {
        '600519': { prediction: { low: 10, close: 11 } },
        '300750': { prediction: { low: 10, close: 11 } },
        '000001': { prediction: { low: 10, close: 11 } },
        '002594': { prediction: { low: 10, close: 11 } },
      },
      missing: [],
      meta: null,
    });

    const expected = ['000001', '002594', '300750', '600519'];
    renderBar();
    const labels = await readOrderedLabels();
    expected.slice(1).forEach((code, i) => {
      expect(indexOfCode(labels, expected[i])).toBeLessThan(indexOfCode(labels, code));
    });
  });

  it('字符串形式的预测价按数值参与排序，不出现字典序错排', async () => {
    getStocksMock.mockResolvedValue({
      items: {
        // 字符串 '9' 与 '12' 若按字典序会误判大小，这里必须是数值比较
        '600519': { prediction: { low: '10', close: '12' } },
        '300750': { prediction: { low: '9', close: '10' } },
        '000001': { prediction: { low: '10', close: '10.5' } },
        '002594': { prediction: { low: '100', close: '101' } },
      },
      missing: [],
      meta: null,
    });

    renderBar();
    const labels = await readOrderedLabels();
    // 预LC：比亚迪 +1% < 平安 +5% < 宁德 +11.11% < 茅台 +20%（数值比较，非字典序）
    expect(indexOfCode(labels, '600519')).toBeLessThan(indexOfCode(labels, '300750'));
    expect(indexOfCode(labels, '300750')).toBeLessThan(indexOfCode(labels, '000001'));
    expect(indexOfCode(labels, '000001')).toBeLessThan(indexOfCode(labels, '002594'));
  });
});

describe('StockBar 排序方式与切换稳定性', () => {
  const sortItems: StockBarItemType[] = [
    { ...baseItem(1, '600519', '贵州茅台'), lastAnalysisTime: '2026-08-04T02:00:00Z' },
    { ...baseItem(2, '000001', '平安银行'), lastAnalysisTime: '2026-08-01T02:00:00Z' },
    { ...baseItem(3, '300750', '宁德时代'), lastAnalysisTime: '2026-08-03T02:00:00Z' },
    { ...baseItem(4, '002594', '比亚迪'), lastAnalysisTime: '2026-08-02T02:00:00Z' },
  ];

  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    mockPortfolioHoldings = [];
    getStocksMock.mockResolvedValue({
      items: {
        '600519': { prediction: { low: 10, close: 12 } },
        '300750': { prediction: { low: 10, close: 11 } },
        '000001': { prediction: { low: 10, close: 10.5 } },
      },
      missing: [],
      meta: null,
    });
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({
      items: [
        { stock_code: '000001', available: true, score: 85, action_label: '强买' },
        { stock_code: '300750', available: true, score: 55, action_label: '中性' },
        { stock_code: '600519', available: true, score: 32, action_label: '看空' },
      ],
      cached: false,
    });
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
  });

  const renderSortBar = () =>
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar items={sortItems} isLoading={false} onItemClick={vi.fn()} />
      </SWRConfig>,
    );

  const readCodes = () =>
    screen
      .getAllByRole('button', { name: /历史记录$/ })
      .map((button) => button.getAttribute('aria-label') || '')
      .map((label) => ['600519', '000001', '300750', '002594'].find((code) => label.includes(code)) || '');

  const openMenu = () => fireEvent.click(screen.getByRole('button', { name: /排序.*/ }));

  it('排序下拉常驻可见，包含 6 种排序方式且默认「预LC」', async () => {
    renderSortBar();
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));

    expect(screen.getByRole('button', { name: /排序.*预LC/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /排序.*预LC/ }));

    const menu = await screen.findByRole('menu', { name: '个股排序方式' });
    expect(within(menu).getAllByRole('menuitemradio')).toHaveLength(6);
    const lcItem = within(menu).getByRole('menuitemradio', { name: /按预测 OHLC 的预LC/ });
    expect(lcItem.getAttribute('aria-checked')).toBe('true');
  });

  it('连续切换 12 次排序方式：顺序稳定、无重复、无丢失、不跳页签', async () => {
    renderSortBar();
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));

    const expected: Record<'lc' | 'code' | 'recent' | 'engine', string[]> = {
      lc: ['600519', '300750', '000001', '002594'],
      code: ['000001', '002594', '300750', '600519'],
      recent: ['600519', '300750', '002594', '000001'],
      engine: ['000001', '300750', '600519', '002594'],
    };
    const labels: Record<'lc' | 'code' | 'recent' | 'engine', string> = {
      lc: '按预测 OHLC 的预LC（预测最低→预测收盘）涨幅降序；无预测四价的卡片沉底',
      code: '按股票代码升序',
      recent: '按最近分析/报告生成时间降序（同一时间按股票代码升序，顺序稳定不抖动）',
      engine: '按引擎评分降序',
    };

    const order: Array<'lc' | 'code' | 'recent' | 'engine'> = ['lc', 'code', 'recent', 'engine'];
    for (let round = 0; round < 3; round += 1) {
      for (const key of order) {
        openMenu();
        fireEvent.click(await screen.findByRole('menuitemradio', { name: labels[key] }));

        await waitFor(() => {
          expect(readCodes()).toEqual(expected[key]);
        }, { timeout: 4000 });
        // 全量卡片都在，且没有重复/丢失
        expect(readCodes()).toHaveLength(sortItems.length);
        expect(new Set(readCodes()).size).toBe(sortItems.length);
        // 切换排序不应把用户拽走：仍停留在「全部」页签
        const allTab = screen.getByRole('tab', { name: /全部/ });
        expect(allTab.getAttribute('aria-selected')).toBe('true');
      }
    }

    // 12 次切换后回到「预LC」，顺序与首次完全一致（确定性排序，不抖动）
    openMenu();
    fireEvent.click(await screen.findByRole('menuitemradio', { name: labels.lc }));
    await waitFor(() => {
      expect(readCodes()).toEqual(expected.lc);
    }, { timeout: 4000 });
    // 连续 12 次排序切换，全量并跑时易被同机其它 jsdom worker 拖慢；
    // 隔离跑远低于此阈值，这里单独放宽避免并发误判。
  }, 45_000);
});

describe('StockBar 分段式价值展示（卡片无评级标签）', () => {
  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    mockPortfolioHoldings = [];
    technicalDataRef.value = {
      strategyByCode: new Map(),
      chipByCode: new Map(),
      indicatorsByCode: new Map(),
    };
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
    mockedGetAssessments.mockReset();
    getStocksMock.mockResolvedValue({ items: {}, missing: [], meta: null });
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({ items: [], cached: false });
    youziOverviewMock.mockReset();
    youziOverviewMock.mockResolvedValue({
      success: true,
      updateDate: '',
      updateTime: '',
      dataRange: '',
      totalLhbStocks: 0,
      activeYouziCount: 0,
      counts: { all: 0, hotMoney: 0, marketForce: 0, veteran: 0, privateFund: 0, consensus: 0, divergence: 0 },
      items: { all: [], hotMoney: [], marketForce: [], veteran: [], privateFund: [], consensus: [], divergence: [] },
      groups: [],
      simuInvestors: [],
    });
    mockedGetAssessments.mockResolvedValue({
      items: [
        {
          code: '600519',
          name: '贵州茅台',
          rating: 'high',
          rating_label: '高价值',
          decision: 'buy',
          decision_label: '值得入手',
          score: 78,
          stale: false,
          hold_signal: '多头排列，可继续持有',
          sell_signal: '跌破止损价再离场',
          assessed_at: '2026-08-04T03:10:00+08:00',
        },
        {
          code: '000001',
          name: '平安银行',
          rating: 'medium',
          rating_label: '中等价值',
          decision: 'hold',
          decision_label: '不建议入手',
          score: 55,
          stale: false,
          hold_signal: '支撑上方可持有',
          sell_signal: '跌破支撑即离场',
          assessed_at: '2026-08-04T03:10:00+08:00',
        },
        {
          code: '300750',
          name: '宁德时代',
          rating: 'low',
          rating_label: '低价值',
          decision: 'avoid',
          decision_label: '完全远离',
          score: 32,
          stale: false,
          hold_signal: '跌破止损位不宜持有',
          sell_signal: '破位建议离场',
          assessed_at: '2026-08-04T03:10:00+08:00',
        },
      ],
      last_updated_at: '2026-08-04T03:10:00+08:00',
      session: 'close',
    });
    mockedGetLinkedStocks.mockReset();
    mockedGetLinkedStocks.mockResolvedValue({
      success: true,
      data: {
        stocks: [
          {
            code: '600519',
            name: '贵州茅台',
            impact: 60,
            news_count: 2,
            fused_score: 56.4,
            stance: '偏多关注',
            explanation: '融合评估：资讯面偏多（权重 70%）+ 外围姿态偏多（权重 30%）',
            top_news: [{ title: '贵州茅台业绩预增超预期', source: '财联社', sentiment: 'positive' }],
            factors: [{ category: 'industry', category_label: '行业动态', keyword: '白酒' }],
          },
          {
            code: '000001',
            name: '平安银行',
            impact: -42,
            news_count: 3,
            fused_score: -38.5,
            stance: '偏空警惕',
            explanation: '融合评估：资讯面偏空（权重 70%）+ 外围姿态偏空（权重 30%）',
            top_news: [{ title: '平安银行处罚立案', source: '财联社', sentiment: 'negative' }],
            factors: [{ category: 'policy', category_label: '政策变动', keyword: '处罚' }],
          },
        ],
        meta: { lookback_hours: 24, event_count: 128, global_posture: 'risk_on', global_score: 1.2 },
      },
    });
  });

  const renderBar = () =>
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={items}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );

  it('控制区按「评估 → 视图（页签）→ 筛选（含排序方式）」顺序排布，且页签收成 5 列 2 行', async () => {
    renderBar();

    const tabs = await screen.findByTestId('stock-bar-tabs');
    // 10 个页签：5 列 × 2 行（原先 4 列要占 3 行，是侧栏最大的纵向开销）
    expect(tabs.className).toContain('grid-cols-5');
    expect(tabs.querySelectorAll('[role="tab"]')).toHaveLength(10);

    // 排序方式并入筛选卡：常驻可见的下拉选择器，默认「预LC」
    const sortGroup = screen.getByRole('group', { name: '个股排序方式' });
    expect(screen.getByRole('button', { name: /排序.*预LC|预LC.*排序/ })).toBeInTheDocument();

    // 视图卡（页签）→ 筛选卡（含排序）→ 列表
    const liveRow = screen.getByText('预测盯盘');
    const following = Node.DOCUMENT_POSITION_FOLLOWING;
    expect(tabs.compareDocumentPosition(sortGroup) & following).toBeTruthy();
    expect(liveRow.compareDocumentPosition(sortGroup) & following).toBeTruthy();

    // 智能评估状态条仍在视图卡之前（状态 → 视图 → 筛选 → 列表）
    const assessButton = screen.getByRole('button', { name: '启动全方位个股智能评估' });
    expect(assessButton.compareDocumentPosition(tabs) & following).toBeTruthy();
  });

  it('今日推荐选项卡展示最新精选池并默认置顶', async () => {
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({
      _id: 't1',
      status: 'completed',
      model_type: 'auto',
      completed_at: '2026-08-08T02:30:00Z',
      final_stocks: [
        { code: '300502', name: '新易盛', score: 88, stars: 4, reason: '光模块龙头，业绩超预期', short_term: '看多', mid_term: '看多', long_term: '看多', risk: 'r', advice: 'a', price: 421.87, change_pct: 2.1 },
        { code: '603338', name: '浙江鼎力', score: 86, stars: 4, reason: '工程机械景气回升', short_term: '看多', mid_term: '看多', long_term: '看多', risk: 'r', advice: 'a', price: 56.66, change_pct: -0.5 },
      ],
    } as never);

    renderBar();
    // 默认回落顺序：今日推荐优先 → 精选池直接展示
    await waitFor(() => {
      expect(screen.getByText(/今日精选（2 只）/)).toBeInTheDocument();
    });
    expect(screen.getByRole('tab', { name: /今日推荐/ })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('新易盛')).toBeInTheDocument();
    expect(screen.getByText('浙江鼎力')).toBeInTheDocument();
    expect(screen.getByText('421.87')).toBeInTheDocument();
  });

  it('今日推荐精选池展示股票信息、短期观点与推荐理由', async () => {
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({
      _id: 't3',
      status: 'completed',
      model_type: 'auto',
      completed_at: '2026-08-08T02:30:00Z',
      direction: 'sparrow',
      strategy: 'sparrow_playbook',
      strategy_name: '麻雀战法',
      market_regime: { regime: 'weak', label: '震荡偏弱', position: '轻仓操作', take_profit_pct: 2.0 },
      final_stocks: [
        {
          code: '600000', name: '测试股', score: 95, stars: 5, reason: '买入区间 10.99~11.11；止盈 11.31（+2.0%）；止损 11.05（破成本离场）。多头排列', short_term: '次日冲高+2%~3%止盈', mid_term: '小利即走', long_term: '复利制胜', risk: 'r', advice: 'a', price: 11.05, change_pct: 1.5,
          sparrow: {
            signal: 'buy', score: 55, regime: '震荡偏弱',
            trade_card: { buy_price_low: 10.99, buy_price_high: 11.11, take_profit_price: 11.31, take_profit_pct: 2.0, stop_loss_price: 11.05 },
            vetoes: [],
          },
        },
      ],
    } as never);

    renderBar();
    await waitFor(() => {
      expect(screen.getByText(/今日精选（1 只）/)).toBeInTheDocument();
    });
    // 精选池卡片：评分徽章 + 现价 + 涨跌幅 + 短期观点 + 推荐理由
    expect(screen.getByText('测试股')).toBeInTheDocument();
    expect(screen.getByText(/95分/)).toBeInTheDocument();
    expect(screen.getByText('11.05')).toBeInTheDocument();
    expect(screen.getByText('+1.50%')).toBeInTheDocument();
    expect(screen.getByText(/短期 次日冲高\+2%~3%止盈/)).toBeInTheDocument();
    expect(screen.getByText(/买入区间 10.99~11.11；止盈 11.31/)).toBeInTheDocument();
  });

  it('今日推荐点击：未跟踪标的提交深度分析，已跟踪打开报告', async () => {
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({
      _id: 't2',
      status: 'completed',
      model_type: 'auto',
      completed_at: '2026-08-08T02:30:00Z',
      final_stocks: [
        { code: '300502', name: '新易盛', score: 88, stars: 4, reason: '光模块龙头', short_term: '看多', mid_term: '看多', long_term: '看多', risk: 'r', advice: 'a', price: 421.87, change_pct: 2.1 },
        { code: '600519', name: '贵州茅台', score: 80, stars: 4, reason: '白酒龙头', short_term: '看多', mid_term: '看多', long_term: '看多', risk: 'r', advice: 'a', price: 1800, change_pct: 1.0 },
      ],
    } as never);
    const onAddStock = vi.fn();
    const onItemClick = vi.fn();
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={items}
          isLoading={false}
          onItemClick={onItemClick}
          onAddStock={onAddStock}
        />
      </SWRConfig>,
    );
    await waitFor(() => {
      expect(screen.getByText(/今日精选（2 只）/)).toBeInTheDocument();
    });

    // 未跟踪：提交深度分析（带名称）
    fireEvent.click(screen.getByText('新易盛'));
    await waitFor(() => {
      expect(onAddStock).toHaveBeenCalledWith('300502', '新易盛', 'manual');
    });

    // 已跟踪（贵州茅台在个股栏）：打开历史报告
    fireEvent.click(screen.getByText('贵州茅台'));
    await waitFor(() => {
      expect(onItemClick).toHaveBeenCalled();
    });
  });

  it('renders value tabs with counts and defaults to the high-value tab', async () => {
    renderBar();
    await waitFor(() => expect(mockedGetAssessments).toHaveBeenCalled());
    // 选项卡：持仓 / 高价值 / 中等价值 / 低价值 / 待评估
    expect(await screen.findByRole('tab', { name: /高价值/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /中等价值/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /低价值/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /待评估/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /💼 持仓/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /资讯信号/ })).toBeInTheDocument();
    // 默认激活「高价值」：分段标题带各档数量
    expect(await screen.findByText(/值得入手 \(1\)/)).toBeInTheDocument();
  });

  it('大佬动向页展示游资席位与牛散私募持有线索', async () => {
    youziOverviewMock.mockResolvedValue({
      success: true,
      updateDate: '2026-09-18',
      updateTime: '2026-09-18 18:00:15',
      dataRange: '5个交易日',
      totalLhbStocks: 280,
      activeYouziCount: 2,
      counts: { all: 1, hotMoney: 1, marketForce: 0, veteran: 1, privateFund: 1, consensus: 1, divergence: 0 },
      items: {
        all: [{
          code: '600519',
          name: '贵州茅台',
          youzis: ['赵老哥', '牛散葛卫东'],
          youziCount: 2,
          latestDate: '2026-09-18',
          firstDate: '2026-09-16',
          changeRate: 4.2,
          holdings: [{
            investor: '牛散葛卫东',
            period: '2026-06-30',
            style: '低价长线',
            change: '增',
            sharesTenThousand: 100.5,
            name: '贵州茅台',
          }],
          categories: ['hot_money', 'veteran', 'private_fund'],
          system: {
            available: true,
            direction: '偏多',
            score: 72,
            probability: 68,
            valueScore: 76,
            action: '关注',
            reason: '资金与系统形成共识',
          },
          score: 82,
          direction: '偏多',
          capitalDirection: '资金偏多',
          consensus: true,
          divergence: false,
          reason: '游资/席位共同参与 2 家 · 牛散/私募披露 1 条',
          tags: ['赵老哥', '牛散葛卫东'],
        }],
        hotMoney: [],
        marketForce: [],
        veteran: [],
        privateFund: [],
        consensus: [],
        divergence: [],
      },
      groups: [],
      simuInvestors: [],
    } as never);

    renderBar();
    const tab = await screen.findByRole('tab', { name: /大佬动向/ });
    await waitFor(() => expect(within(tab).getByText('1')).toBeInTheDocument());
    fireEvent.click(tab);

    expect(await screen.findByText('大佬持仓与入场线索')).toBeVisible();
    expect(screen.getByText(/数据 2026-09-18 18:00:15/)).toBeVisible();
    expect(screen.getAllByText('贵州茅台').length).toBeGreaterThan(0);
    expect(screen.getAllByText('牛散葛卫东').length).toBeGreaterThan(0);
    expect(screen.getAllByText('增持').length).toBeGreaterThan(0);
  });

  it('无预测四价时顶部买入时机与卡片回落到实时行情口径', async () => {
    technicalDataRef.value = {
      strategyByCode: new Map(),
      chipByCode: new Map(),
      indicatorsByCode: new Map([
        ['600519', { macdDIF: 1.2, macdDEA: 0.8, rsi: 55, kdjK: 32, kdjD: 24, kdjJ: 48 }],
      ]),
    };
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519',
        price: 100,
        prevClose: 98,
        changePct: 2.04,
        volumeRatio: 1.2,
        high: 101,
        low: 98.2,
        open: 99,
        isTrading: true,
        marketPhase: 'intraday',
      }],
    ]);

    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={[{
            ...baseItem(1, '600519', '贵州茅台'),
            action: 'hold',
            lastAnalysisTime: new Date().toISOString(),
          }]}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );

    expect(await screen.findByText(/1 入场机会/)).toBeInTheDocument();
  });

  it('预测盯盘统计与卡片徽标按预测四价判定，无实时行情也成立', async () => {
    getStocksMock.mockResolvedValue({
      items: {
        '600519': {
          prediction: {
            open: 99,
            high: 101,
            low: 98.2,
            close: 100,
            prevClose: 98,
            changePct: 2.04,
            confidence: 0.9,
            source: 'engine',
            degraded: false,
          },
        },
      },
      missing: [],
      meta: null,
    });
    // 刻意不给实时行情：买入时机 / 做T机会只能来自下一交易日预测四价
    mockQuotes = new Map();

    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={[{
            ...baseItem(1, '600519', '贵州茅台'),
            action: 'hold',
            lastAnalysisTime: new Date().toISOString(),
          }]}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );

    // 顶部统计
    expect(await screen.findByText(/1 入场机会/)).toBeInTheDocument();
    // 预测振幅 (101-98.2)/98 ≈ 2.86% ≥ 1%，给出做T空间
    expect(screen.getByText(/1 做T信号/)).toBeInTheDocument();
    // 卡片徽标与顶部统计同源：同为预测口径的入场结论
    const card = await screen.findByRole('button', { name: /^贵州茅台 600519 历史记录$/ });
    expect(within(card).getByText(/入场/)).toBeInTheDocument();
  });

  it('资讯信号选项卡展示全球资讯关联信号与融合姿态', async () => {
    renderBar();
    fireEvent.click(screen.getByRole('tab', { name: /资讯信号/ }));
    expect(await screen.findByText(/全球资讯 → 个股影响信号/)).toBeInTheDocument();
    // 资讯面 × 外围姿态融合：偏多关注 / 偏空警惕
    expect(await screen.findByText(/偏多关注/)).toBeInTheDocument();
    expect(screen.getByText(/偏空警惕/)).toBeInTheDocument();
    expect(screen.getAllByText(/贵州茅台/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/平安银行/).length).toBeGreaterThan(0);
    expect(screen.getByText(/外围偏多/)).toBeInTheDocument();
    expect(screen.getByText(/128 条资讯/)).toBeInTheDocument();
    // 关键影响因素标签
    expect(screen.getByText('白酒')).toBeInTheDocument();
  });

  it('资讯信号个股点击直达个股控制台详情', async () => {
    const onOpenStockConsole = vi.fn();
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={items}
          isLoading={false}
          onItemClick={vi.fn()}
          onOpenStockConsole={onOpenStockConsole}
        />
      </SWRConfig>,
    );
    fireEvent.click(screen.getByRole('tab', { name: /资讯信号/ }));
    await screen.findByText(/全球资讯 → 个股影响信号/);
    const newsPanel = screen.getByRole('tabpanel', { name: /资讯信号/ });
    const card = within(newsPanel).getByRole('button', { name: /贵州茅台/ });
    fireEvent.click(card);
    await waitFor(() => expect(onOpenStockConsole).toHaveBeenCalledWith('600519'));
  });

  it('groups stocks into their value tabs', async () => {
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(screen.getByRole('button', { name: /^贵州茅台 600519 历史记录$/ })).toBeInTheDocument();
    // 切到「低价值」：宁德时代归入该档
    fireEvent.click(screen.getByRole('tab', { name: /低价值/ }));
    expect(await screen.findByText(/完全远离 \(1\)/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^宁德时代 300750 历史记录$/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^贵州茅台 600519 历史记录$/ })).not.toBeInTheDocument();
    // 切到「中等价值」：平安银行归入该档
    fireEvent.click(screen.getByRole('tab', { name: /中等价值/ }));
    expect(await screen.findByText(/不建议入手 \(1\)/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^平安银行 000001 历史记录$/ })).toBeInTheDocument();
  });

  it('shows last update time and keeps cards free of rating badges', async () => {
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(screen.getByText(/更新 \d{2}:\d{2}/)).toBeInTheDocument();
    expect(screen.getByText(/收盘后/)).toBeInTheDocument();
    // 评级文字只出现在选项卡与当前档位标题，卡片上不再单独贴评级标签
    expect(screen.getAllByText(/高价值/)).toHaveLength(2);
    expect(screen.getAllByText(/中等价值/)).toHaveLength(1);
    expect(screen.getAllByText(/低价值/)).toHaveLength(1);
  });

  it('keeps unassessed stocks visible in the pending tab', async () => {
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    // 比亚迪未评估 → 切到「待评估」选项卡查看
    fireEvent.click(screen.getByRole('tab', { name: /待评估/ }));
    expect(await screen.findByText(/待评估标的/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^比亚迪 002594 历史记录$/ })).toBeInTheDocument();
  });

  it('持仓与价值选项卡分离：持仓状态不再影响价值评级视图', async () => {
    mockLockedStocks = [{
      id: 1, code: '600519', name: '贵州茅台',
      buy_price: 100, lock_price: 100, volume: 100,
      status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
      total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
    }];
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 150, open: 149, high: 152, low: 148,
        prevClose: 149, changePct: 0.67, volumeRatio: 1.2,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    // 价值选项卡中不出现「持仓盯盘」总览（持仓不再置顶混排）
    expect(screen.queryByText(/💼 持仓盯盘/)).not.toBeInTheDocument();
    // 切到「持仓」选项卡：出现持仓总览与持仓个股卡片
    fireEvent.click(within(screen.getByTestId('stock-bar-tabs')).getByRole('tab', { name: /持仓/ }));
    expect(await screen.findByText(/💼 持仓盯盘/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^贵州茅台 600519 历史记录$/ })).toBeInTheDocument();
  });

  it('空档位展示空态文案而非静默跳走（交互可预期）', async () => {
    // 低价值档为空：仅 600519(high) / 000001(medium) / 002594(pending)
    mockedGetAssessments.mockResolvedValue({
      items: [
        {
          code: '600519', name: '贵州茅台', rating: 'high', rating_label: '高价值',
          decision: 'buy', decision_label: '值得入手', score: 78, stale: false,
        },
        {
          code: '000001', name: '平安银行', rating: 'medium', rating_label: '中等价值',
          decision: 'hold', decision_label: '不建议入手', score: 55, stale: false,
        },
      ],
      last_updated_at: '2026-08-04T03:10:00+08:00',
      session: 'close',
    });
    // 仅两只股票（高价值 + 中等价值），低价值档为空；
    // 使用独立 items（SWR key 与其它用例不同），避免全局缓存复用旧 mock
    render(
      <StockBar
        items={[baseItem(1, '600519', '贵州茅台'), baseItem(2, '000001', '平安银行')]}
        isLoading={false}
        onItemClick={vi.fn()}
      />,
    );
    await screen.findByText(/值得入手 \(1\)/);
    // 点击空档位「低价值」：展示空态文案
    fireEvent.click(screen.getByRole('tab', { name: /低价值/ }));
    expect(await screen.findByText(/暂无低价值个股/)).toBeInTheDocument();
    // 点击空档位「持仓」：展示空态文案
    fireEvent.click(within(screen.getByTestId('stock-bar-tabs')).getByRole('tab', { name: /持仓/ }));
    expect(await screen.findByText(/暂无持仓个股/)).toBeInTheDocument();
  });

  it('持仓选项卡提示未加入个股栏的额外持仓', async () => {
    mockLockedStocks = [
      {
        id: 1, code: '600519', name: '贵州茅台',
        buy_price: 100, lock_price: 100, volume: 100,
        status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
        total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
      },
      {
        id: 2, code: '601318', name: '中国平安',
        buy_price: 50, lock_price: 50, volume: 200,
        status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
        total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
      },
    ];
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 150, prevClose: 149, changePct: 0.67, volumeRatio: 1.2,
        isTrading: false, marketPhase: 'postmarket', tradeDate: '2026-08-05',
      }],
      ['601318', {
        stockCode: '601318', price: 60, prevClose: 59, changePct: 1.69, volumeRatio: 1.1,
        isTrading: false, marketPhase: 'postmarket', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    fireEvent.click(within(screen.getByTestId('stock-bar-tabs')).getByRole('tab', { name: /持仓/ }));
    expect(await screen.findByText(/另有 1 只持仓未加入个股栏/)).toBeInTheDocument();
  });

  it('持仓 tab 与「我的持仓」同源：仅记入 portfolio（无标记买入）的票也出现在持仓 tab', async () => {
    // 复现截图场景：青岛食品/英杰电气只通过「新增持仓」记入 portfolio 账户，
    // lockedStocks 无记录 → 旧实现个股栏持仓 tab 恒显示「暂无持仓个股」。
    mockLockedStocks = [];
    mockPortfolioHoldings = [
      { code: '600519', name: '贵州茅台', avgCost: 100, quantity: 600, price: 150 },
    ];
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 150, prevClose: 149, changePct: 0.67, volumeRatio: 1.2,
        isTrading: false, marketPhase: 'postmarket', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    // 切到「持仓」：不应再是空态文案
    fireEvent.click(within(screen.getByTestId('stock-bar-tabs')).getByRole('tab', { name: /持仓/ }));
    expect(await screen.findByText(/💼 持仓盯盘/)).toBeInTheDocument();
    expect(screen.queryByText(/暂无持仓个股/)).not.toBeInTheDocument();
    // 持仓总览里出现这只 portfolio 持仓（名称或代码）
    expect(screen.getAllByText(/贵州茅台/).length).toBeGreaterThan(0);
    // 卡片列表也出现（该票已在个股栏 items 里）
    expect(screen.getByRole('button', { name: /^贵州茅台 600519 历史记录$/ })).toBeInTheDocument();
  });

  it('「持仓」按钮角标与底部持仓盯盘只数一致：未加入个股栏的 portfolio 持仓也计入', async () => {
    // 复现截图：青岛食品/英杰电气只记在 portfolio、不在个股栏列表里。
    // 旧角标取 categoryFilteredHoldingBarItems（受 sortedItems 载体限制）=0 → 角标消失；
    // 新角标取 holdingItems（统一快照）→ 与底部「持仓盯盘 2 只」对齐。
    mockLockedStocks = [];
    mockPortfolioHoldings = [
      { code: '002847', name: '盐津铺子', avgCost: 100, quantity: 300, price: 95 },
      { code: '300820', name: '英杰电气', avgCost: 50, quantity: 200, price: 52 },
    ];
    mockQuotes = new Map([
      ['002847', { stockCode: '002847', price: 95, prevClose: 96, changePct: -1.04, volumeRatio: 1.1, isTrading: false, marketPhase: 'postmarket', tradeDate: '2026-08-05' }],
      ['300820', { stockCode: '300820', price: 52, prevClose: 51, changePct: 1.96, volumeRatio: 1.2, isTrading: false, marketPhase: 'postmarket', tradeDate: '2026-08-05' }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    const holdingsTab = within(screen.getByTestId('stock-bar-tabs')).getByRole('tab', { name: /持仓/ });
    // 数量角标是图标容器内唯一的 text-white 圆形 div（条件渲染 count > 0）
    const badge = holdingsTab.querySelector('.text-white');
    expect(badge).not.toBeNull();
    expect(badge?.textContent).toBe('2');
  });

  it('持仓 tab 空态仍准确：两边都没有持仓时才提示暂无持仓个股', async () => {
    mockLockedStocks = [];
    mockPortfolioHoldings = [];
    mockQuotes = new Map();
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    fireEvent.click(within(screen.getByTestId('stock-bar-tabs')).getByRole('tab', { name: /持仓/ }));
    expect(await screen.findByText(/暂无持仓个股/)).toBeInTheDocument();
  });

  it('选项卡使用 tablist/tab 语义并标注当前选中项', async () => {
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    const tablist = screen.getByRole('tablist', { name: /个股栏视图切换/ });
    const highTab = within(tablist).getByRole('tab', { name: /高价值/ });
    expect(highTab).toHaveAttribute('aria-selected', 'true');
    const holdingsTab = within(tablist).getByRole('tab', { name: /持仓/ });
    expect(holdingsTab).toHaveAttribute('aria-selected', 'false');
  });

  it('添加股票：未跟踪时提交深度分析任务', async () => {
    const onAddStock = vi.fn();
    render(
      <StockBar
        items={items}
        isLoading={false}
        onItemClick={vi.fn()}
        onAddStock={onAddStock}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: '添加' }));
    const input = screen.getByPlaceholderText(/输入代码/);
    fireEvent.change(input, { target: { value: '601318' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(onAddStock).toHaveBeenCalled());
    expect(onAddStock).toHaveBeenCalledWith('601318', undefined, 'manual');
  });

  it('添加股票：已在个股栏时提示且不重复提交', async () => {
    const onAddStock = vi.fn();
    render(
      <StockBar
        items={items}
        isLoading={false}
        onItemClick={vi.fn()}
        onAddStock={onAddStock}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: '添加' }));
    const input = screen.getByPlaceholderText(/输入代码/);
    fireEvent.change(input, { target: { value: '600519' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(await screen.findByText('已在个股栏')).toBeInTheDocument();
    expect(onAddStock).not.toHaveBeenCalled();
  });

  it('开市状态展示交易日与开盘信息（实时评估时效性）', async () => {
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 1500, open: 1490, high: 1520, low: 1480,
        prevClose: 1495, changePct: 0.33, volumeRatio: 1.2,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(await screen.findByText('开市中')).toBeInTheDocument();
    expect(screen.getByText('08-05')).toBeInTheDocument();
    expect(screen.getByText(/开盘 1490\.00/)).toBeInTheDocument();
  });

  it('非开市状态弱化展示休市信息', async () => {
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 1500, prevClose: 1495, changePct: 0.33,
        isTrading: false, marketPhase: 'postmarket', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(await screen.findByText('已收盘')).toBeInTheDocument();
    // 已收盘时不展示「开盘」信息
    expect(screen.queryByText(/开盘/)).not.toBeInTheDocument();
  });

  it('开市且满足做T条件时展示做T信号徽标', async () => {
    // 价格显著低于日内均价（下偏超过 5 格）→ 低吸信号
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 9.0, open: 10.0, high: 10.0, low: 9.0,
        prevClose: 10.0, changePct: -10, volumeRatio: 2.0,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(await screen.findByText(/做T低吸/)).toBeInTheDocument();
  });

  it('锁定个股展示止损位并在破位时给出离场信号', async () => {
    mockLockedStocks = [{
      id: 1, code: '600519', name: '贵州茅台',
      buy_price: 100, lock_price: 100, volume: 100,
      status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
      total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
    }];
    // 当日最低 91 已击穿止损位 95（买入价 -5%，与「触及止损」摘要同一阈值）
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 95, open: 96, high: 97, low: 91,
        prevClose: 100, changePct: -5, volumeRatio: 1.1,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    expect(await screen.findByText(/止损 95\.00/)).toBeInTheDocument();
    expect(screen.getByText(/⚠ 离场/)).toBeInTheDocument();
    // 卡片建议与 antd 离场通知可能同时命中，容忍多匹配
    expect((await screen.findAllByText(/减仓 50%/)).length).toBeGreaterThan(0);
    // 顶部「触及止损」摘要与卡面同一阈值：-5% 下同样计为 1 条
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    expect(await screen.findByText(/⚠ 1 触及止损/)).toBeInTheDocument();
  });

  it('开市做T信号展示买/卖/损提示价', async () => {
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 9.0, open: 10.0, high: 10.0, low: 9.0,
        prevClose: 10.0, changePct: -10, volumeRatio: 2.0,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    // 做T提示行存在（买/卖/损 前缀之一）
    expect(await screen.findByText('买')).toBeInTheDocument();
  });

  it('逼近止损位（距 2% 内）时展示黄色预警与距离', async () => {
    mockLockedStocks = [{
      id: 1, code: '600519', name: '贵州茅台',
      buy_price: 100, lock_price: 100, volume: 100,
      status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
      total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
    }];
    // 当前价 96.05，止损位 95 → 距 1.1%；当日最低 95.2 未击穿 -5% 止损线
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 96.05, open: 96, high: 97, low: 95.2,
        prevClose: 100, changePct: -4, volumeRatio: 1.1,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    expect(await screen.findByText(/距 1\.1%/)).toBeInTheDocument();
    expect(screen.queryByText(/⚠ 已破止损/)).not.toBeInTheDocument();
  });

  it('置顶状态由全局 store 持久化，组件重建后仍生效', async () => {
    act(() => { useStockPoolStore.setState({ pinnedStocks: [] }); });
    try {
      act(() => { useStockPoolStore.getState().togglePinStock('600519'); });
      expect(useStockPoolStore.getState().pinnedStocks).toContain('600519');
      expect(JSON.parse(localStorage.getItem('dsa_pinned_stocks') ?? '[]')).toContain('600519');

      renderBar();
      // 置顶只作用于一只票 → 文档里「取消置顶」按钮唯一
      await waitFor(() => {
        expect(screen.getByRole('button', { name: '取消置顶' })).toBeInTheDocument();
      });
    } finally {
      act(() => { useStockPoolStore.setState({ pinnedStocks: [] }); });
    }
  });

  it('置顶比较按归一化代码进行（SH 前缀写法不会导致置顶状态丢失）', async () => {
    // store 里可能是带交易所前缀的历史写法，卡片用的是归一化后的代码
    act(() => { useStockPoolStore.setState({ pinnedStocks: ['SH600519'] }); });
    try {
      renderBar();
      await waitFor(() => {
        expect(screen.getByRole('button', { name: '取消置顶' })).toBeInTheDocument();
      });
    } finally {
      act(() => { useStockPoolStore.setState({ pinnedStocks: [] }); });
    }
  });

  it('添加未跟踪股票时给出提交反馈提示', async () => {
    render(
      <StockBar
        items={items}
        isLoading={false}
        onItemClick={vi.fn()}
        onAddStock={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: '添加' }));
    const input = screen.getByPlaceholderText(/输入代码/);
    fireEvent.change(input, { target: { value: '601318' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(screen.getAllByText('已提交深度分析').length).toBeGreaterThan(0));
  });

  it('不再渲染重复的直达中控台搜索框', () => {
    render(
      <StockBar
        items={items}
        isLoading={false}
        onItemClick={vi.fn()}
        onAddStock={vi.fn()}
      />,
    );

    expect(screen.queryByPlaceholderText('搜索个股，直达中控台')).not.toBeInTheDocument();
    expect(screen.queryByText(/选中即进入该股中控台/)).not.toBeInTheDocument();
  });

  it('代码写法不同也能命中行情（00700.HK ↔ HK00700）', async () => {
    mockQuotes = new Map([
      ['HK00700', {
        stockCode: 'HK00700', price: 365.2, changePct: 1.2, volumeRatio: 1.1,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={[baseItem(9, '00700.HK', '腾讯控股')]}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    expect((await screen.findAllByText('365.20')).length).toBeGreaterThan(0);
  });

  it('个股栏不再展示大盘复盘卡（含当前查看吸顶卡）', async () => {
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={[...items, baseItem(9, 'MARKET', '大盘复盘')]}
          isLoading={false}
          selectedRecordId={9}
          selectedStockCode="MARKET"
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );
    // 默认落在「高价值」页签（评估快照含 600519 high）
    await screen.findByRole('tab', { name: /高价值/ });
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: /高价值/ })).toHaveAttribute('aria-selected', 'true');
    });
    expect(screen.queryByText('大盘复盘')).not.toBeInTheDocument();

    // 「全部」与「资讯信号」都不再置顶大盘复盘卡
    fireEvent.click(screen.getByRole('tab', { name: /全部/ }));
    await waitFor(() => {
      expect(screen.queryByText('大盘复盘')).not.toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('tab', { name: /资讯信号/ }));
    await waitFor(() => {
      expect(screen.queryByText('大盘复盘')).not.toBeInTheDocument();
    });
  });

  it('从任意入口进入且不在当前档位页时：不改页签、不滚动，只把卡片抽到顶部', async () => {
    const scrollSpy = vi.fn();
    const original = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = scrollSpy;
    try {
      render(
        <SWRConfig value={{ provider: () => new Map() }}>
          <StockBar
            items={items}
            isLoading={false}
            onItemClick={vi.fn()}
            selectedStockCode="300750"
          />
        </SWRConfig>,
      );
      // 默认停在高价值页（仅 600519）；目标 300750 属低价值档。
      // 现在**不再**为了"让卡可见"自动切页签（用户 2026-10-16：个股栏不要滚动/不要动列表），
      // 卡片由顶部固定卡呈现，页签保持用户原样。
      const tablist = await screen.findByRole('tablist', { name: /个股栏视图切换/ });
      await waitFor(() => {
        expect(within(tablist).getByRole('tab', { name: /高价值/ })).toHaveAttribute('aria-selected', 'true');
      });
      const slot = await screen.findByTestId('stock-bar-pinned-slot');
      expect(within(slot).getByText('宁德时代')).toBeInTheDocument();
      // 个股栏不自滚
      expect(scrollSpy).not.toHaveBeenCalled();
    } finally {
      if (original) HTMLElement.prototype.scrollIntoView = original;
      else delete (HTMLElement.prototype as unknown as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });
});

describe('StockBar 引擎评分排序', () => {
  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    mockPortfolioHoldings = [];
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({ items: [], cached: false });
  });

  // 引擎信号接口带 SWR 全局缓存去重：每用例给独立缓存，确保 fetcher 必被调用
  const renderBar = () =>
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={items}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );

  it('切换「引擎」排序后全部页按评分降序展示', async () => {
    // 引擎评分：平安银行 85 > 宁德时代 55 > 贵州茅台 32，比亚迪无信号（沉底）
    getEngineSignalsMock.mockResolvedValue({
      items: [
        { stock_code: '600519', available: true, score: 32, action_label: '看空' },
        { stock_code: '000001', available: true, score: 85, action_label: '强买' },
        { stock_code: '300750', available: true, score: 55, action_label: '中性' },
      ],
      cached: false,
    });
    renderBar();
    // 进入「全部」页，再切换引擎排序（tab 面板经 AnimatePresence 延迟挂载，需异步等待）
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    fireEvent.click(screen.getByRole('button', { name: /排序.*预LC/ }));
    fireEvent.click(await screen.findByRole('menuitemradio', { name: /按引擎评分降序/ }));
    expect(await screen.findByText(/⚙ 智能引擎评分视图/)).toBeInTheDocument();
    // 轮询等待：SWR 异步触发引擎信号接口 → 旧面板退场 → 引擎数据到达后排序生效。
    // 期望顺序：平安银行(85) → 宁德时代(55) → 贵州茅台(32) → 比亚迪(无信号沉底)
    await waitFor(
      () => {
        expect(getEngineSignalsMock).toHaveBeenCalled();
        expect(screen.queryByText(/待评估标的/)).not.toBeInTheDocument();
        const buttons = screen.getAllByRole('button', { name: /历史记录$/ });
        const names = buttons.map((b) => b.getAttribute('aria-label') || '');
        const idx = (code: string) => names.findIndex((n) => n.includes(code));
        expect(idx('000001')).toBeGreaterThanOrEqual(0);
        expect(idx('000001')).toBeLessThan(idx('300750'));
        expect(idx('300750')).toBeLessThan(idx('600519'));
        expect(idx('600519')).toBeLessThan(idx('002594'));
      },
      { timeout: 4000 },
    );
  });

  it('默认价值排序不展示引擎评分视图', async () => {
    getEngineSignalsMock.mockResolvedValue({
      items: [{ stock_code: '600519', available: true, score: 85, action_label: '强买' }],
      cached: false,
    });
    renderBar();
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    expect(await screen.findByText(/高价值 \(1\)/)).toBeInTheDocument();
    expect(screen.queryByText(/⚙ 引擎评分视图/)).not.toBeInTheDocument();
  });
});

describe('StockBar 预警浮窗直达个股控制台', () => {
  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    mockPortfolioHoldings = [];
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
    mockedGetAssessments.mockReset();
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({ items: [], cached: false });
    mockedGetAssessments.mockResolvedValue({ items: [], last_updated_at: null, session: 'close' });
  });

  it('「最佳击球点」预警浮窗点击直达个股控制台详情', async () => {
    // 清掉此前测试遗留的 antd 通知（15s 未消失，避免文本多匹配）
    notification.destroy();
    const onOpenStockConsole = vi.fn();
    // 构造与真实预警一致的入场场景：AI建议买入(40) + 无技术数据(15) + 强势上涨量比1.7(20) + 筹码暂缺(5) = 80 → prime_entry
    const entryItems: StockBarItemType[] = items.map((i) =>
      i.stockCode === '600519' ? { ...i, action: 'buy' as const, lastAnalysisTime: new Date().toISOString() } : i,
    );
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 34.75, open: 33.5, high: 35.0, low: 33.4,
        prevClose: 33.51, changePct: 3.7, volumeRatio: 1.7,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={entryItems}
          isLoading={false}
          onItemClick={vi.fn()}
          onOpenStockConsole={onOpenStockConsole}
        />
      </SWRConfig>,
    );

    // 同类提醒按 groupKey 聚合为一张卡片：标题为分组名「🚀 入场机会」+ 数量
    expect(await screen.findByText('🚀 入场机会')).toBeInTheDocument();
    expect(screen.getByText(/^1\s*只$/)).toBeInTheDocument();

    // 点击分组卡片内的个股条目 → 触发 onOpenStockConsole(code)
    fireEvent.click(screen.getByRole('button', { name: '直达「贵州茅台 (600519)」控制台详情' }));
    await waitFor(() => expect(onOpenStockConsole).toHaveBeenCalledWith('600519'));
  });
});

/**
 * 「当前查看」箭头 + 自动定位：
 * 需求要的是**入口无关**的一致性——个股栏点击、T+0 矩阵、今日推荐、通知直达……
 * 都只把 selectedReport 换掉，箭头与滚动必须落在同一张卡上。
 */
describe('StockBar 当前查看箭头与自动定位', () => {
  const originalScrollIntoView = HTMLElement.prototype.scrollIntoView;

  const spyScrollIntoView = () => {
    const spy = vi.fn();
    HTMLElement.prototype.scrollIntoView = spy;
    return spy;
  };

  const restoreScrollIntoView = () => {
    if (originalScrollIntoView) HTMLElement.prototype.scrollIntoView = originalScrollIntoView;
    else delete (HTMLElement.prototype as unknown as { scrollIntoView?: unknown }).scrollIntoView;
  };

  const activeCard = () => document.querySelector('[data-stock-bar-active="true"]') as HTMLElement | null;

  /** 个股栏顶部固定卡（「当前查看」，在滚动区之外） */
  const pinnedSlot = () => screen.queryByTestId('stock-bar-pinned-slot');

  const renderBar = (props: Partial<React.ComponentProps<typeof StockBar>> = {}) =>
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar items={items} isLoading={false} onItemClick={vi.fn()} {...props} />
      </SWRConfig>,
    );

  /**
   * 记录个股栏滚动视口上的每一次 scrollTop 写入。
   *
   * 用来守「个股栏不自滚」这条不变量（2026-10-16 用户要求：个股栏不要滚动，只把卡片吸顶）——
   * 组件里任何"自动把当前卡滚进视野"的代码都会在这里留下写入。
   */
  const stubScrollWrites = () => {
    const host = document.querySelector('[data-testid="home-stock-bar-scroll"]') as HTMLElement;
    const writes: number[] = [];
    let current = 0;
    Object.defineProperty(host, 'scrollTop', {
      configurable: true,
      get: () => current,
      set: (value: number) => {
        current = value;
        writes.push(value);
      },
    });
    return { host, getScrollTopWrites: () => writes };
  };

  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    mockPortfolioHoldings = [];
    // 「当前查看 + 最近查看」队列是全局 store，用例之间必须清空，避免串扰
    useStockPoolStore.setState({ consoleHistory: [], dismissedConsoleCode: null });
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({ items: [], cached: false });
    mockedGetAssessments.mockReset();
    mockedGetAssessments.mockResolvedValue({
      items: [
        { code: '600519', name: '贵州茅台', rating: 'high', rating_label: '高价值', decision: 'buy', decision_label: '值得入手', score: 78, stale: false, assessed_at: '2026-08-04T03:10:00+08:00' },
        { code: '300750', name: '宁德时代', rating: 'low', rating_label: '低价值', decision: 'avoid', decision_label: '完全远离', score: 32, stale: false, assessed_at: '2026-08-04T03:10:00+08:00' },
      ],
      last_updated_at: '2026-08-04T03:10:00+08:00',
      session: 'close',
    } as never);
    mockedGetLinkedStocks.mockReset();
    mockedGetLinkedStocks.mockResolvedValue({ success: true, data: { stocks: [] } } as never);
    prefetchQuotesMock.mockReset();
  });

  it('已有缓存卡片时刷新不会把整栏替换成 loading', () => {
    renderBar({ isLoading: true });

    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
  });

  afterEach(() => restoreScrollIntoView());

  it('入口一（从个股栏点击）：同样吸顶为「当前查看」完整卡——新规则不再区分入口来源', async () => {
    const scrollSpy = spyScrollIntoView();
    const Harness: React.FC = () => {
      const [code, setCode] = useState<string | undefined>(undefined);
      return (
        <StockBar
          items={items}
          isLoading={false}
          selectedStockCode={code}
          onItemClick={(recordId) => setCode(items.find((it) => it.id === recordId)?.stockCode)}
        />
      );
    };

    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <Harness />
      </SWRConfig>,
    );

    // 还没查看任何个股：不渲染箭头
    await screen.findByRole('tablist', { name: /个股栏视图切换/ });
    expect(screen.queryByTestId('stock-bar-active-arrow')).not.toBeInTheDocument();

    fireEvent.click(await screen.findByText('贵州茅台'));

    await waitFor(() => {
      const slot = pinnedSlot();
      expect(slot).not.toBeNull();
      expect(within(slot as HTMLElement).getByText('贵州茅台')).toBeInTheDocument();
      expect(within(slot as HTMLElement).getByTestId('stock-bar-active-arrow')).toBeInTheDocument();
    });
    // 吸顶后同一只票不再留在列表里（只出现一份），且个股栏不自滚
    const viewport = document.querySelector('[data-testid="home-stock-bar-scroll"]') as HTMLElement;
    expect(within(viewport).queryByText('贵州茅台')).not.toBeInTheDocument();
    expect(scrollSpy).not.toHaveBeenCalled();
  });

  it('入口二（从其他入口带股票代码进入）：抽到顶部固定卡，页签与滚动都不动', async () => {
    const scrollSpy = spyScrollIntoView();
    renderBar({ selectedStockCode: '300750' });

    await waitFor(() => {
      const card = activeCard();
      expect(within(card as HTMLElement).getByText('宁德时代')).toBeInTheDocument();
      expect(within(card as HTMLElement).getByTestId('stock-bar-active-arrow')).toBeInTheDocument();
    });
    // 从别处进来的：抽到顶部固定卡
    const slot = pinnedSlot() as HTMLElement;
    expect(within(slot).getByText('宁德时代')).toBeInTheDocument();
    // 抽走的那一份不再留在列表里（同一只票不出现两份）
    const viewport = document.querySelector('[data-testid="home-stock-bar-scroll"]') as HTMLElement;
    expect(within(viewport).queryByText('宁德时代')).not.toBeInTheDocument();
    // 页签与滚动一律不动（用户 2026-10-16：个股栏不要滚动）
    expect(scrollSpy).not.toHaveBeenCalled();
  });

  it('先看「从别处进来」的票、再在本栏点另一张：置顶卡切到新票，上一只收进「最近查看」', async () => {
    const Harness: React.FC = () => {
      const [code, setCode] = useState<string | undefined>('300750');
      return (
        <StockBar
          items={items}
          isLoading={false}
          selectedStockCode={code}
          onItemClick={(recordId) => setCode(items.find((it) => it.id === recordId)?.stockCode)}
        />
      );
    };
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <Harness />
      </SWRConfig>,
    );

    await waitFor(() => expect(pinnedSlot()).not.toBeNull());
    expect(within(pinnedSlot() as HTMLElement).getByText('宁德时代')).toBeInTheDocument();

    // 先切到「全部」，再在本栏点一张卡（这条路径 = 从个股栏进入）
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    const viewport = document.querySelector('[data-testid="home-stock-bar-scroll"]') as HTMLElement;
    const target = await waitFor(() => {
      const wrapper = viewport.querySelector('[data-stock-bar-code="002594"]') as HTMLElement | null;
      const el = wrapper?.querySelector('.home-history-item') as HTMLElement | null;
      expect(el).toBeTruthy();
      return el as HTMLElement;
    });
    fireEvent.click(target);

    await waitFor(() => {
      const slot = pinnedSlot();
      expect(slot).not.toBeNull();
      expect(within(slot as HTMLElement).getByText('比亚迪')).toBeInTheDocument();
    });
    // 新规则：置顶卡常驻并切到新查看的票；上一只收进「最近查看」紧凑行
    const recent = await screen.findByTestId('stock-bar-recent-list');
    expect(within(recent).getByText('宁德时代')).toBeInTheDocument();
    // 当前查看的比亚迪不在列表里重复出现，但新的置顶卡带着箭头
    expect(within(viewport).queryByText('比亚迪')).not.toBeInTheDocument();
    expect(within(pinnedSlot() as HTMLElement).getByTestId('stock-bar-active-arrow')).toBeInTheDocument();
  });

  it('入口二变体（只带选中记录 id）：同样定位到对应卡片', async () => {
    renderBar({ selectedRecordId: 3 });

    await waitFor(() => {
      const card = activeCard();
      expect(card).toBeTruthy();
      expect(within(card as HTMLElement).getByText('宁德时代')).toBeInTheDocument();
      expect(within(card as HTMLElement).getByTestId('stock-bar-active-arrow')).toBeInTheDocument();
    });
  });

  it('箭头唯一且随当前查看移动，不会残留在上一张卡片上', async () => {
    const { rerender } = renderBar({ selectedStockCode: '600519' });
    await waitFor(() => {
      expect(within(activeCard() as HTMLElement).getByText('贵州茅台')).toBeInTheDocument();
    });

    rerender(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar items={items} isLoading={false} onItemClick={vi.fn()} selectedStockCode="002594" />
      </SWRConfig>,
    );

    await waitFor(() => {
      expect(within(activeCard() as HTMLElement).getByText('比亚迪')).toBeInTheDocument();
    });
    expect(screen.getAllByTestId('stock-bar-active-arrow')).toHaveLength(1);
  });

  it('未选中、或标的并不在个股栏时：不渲染箭头、不触发滚动', async () => {
    const scrollSpy = spyScrollIntoView();
    const { rerender } = renderBar();
    await screen.findByRole('tablist', { name: /个股栏视图切换/ });
    expect(screen.queryByTestId('stock-bar-active-arrow')).not.toBeInTheDocument();

    rerender(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar items={items} isLoading={false} onItemClick={vi.fn()} selectedStockCode="999999" />
      </SWRConfig>,
    );

    await waitFor(() => expect(screen.queryByTestId('stock-bar-active-arrow')).not.toBeInTheDocument());
    expect(scrollSpy).not.toHaveBeenCalled();
    expect(activeCard()).toBeNull();
  });

  it('乐观态（报告还没回来）：顶部固定卡立刻换成点开的那只票，且不会同时标两张', async () => {
    // 旧报告是 600519（id 1），刚点开的是 300750（id 3）：加载窗口里只应标刚点的那张
    renderBar({
      selectedStockCode: '600519',
      selectedRecordId: 1,
      pendingRecordId: 3,
      pendingStockCode: '300750',
    });

    await waitFor(() => {
      expect(within(pinnedSlot() as HTMLElement).getByText('宁德时代')).toBeInTheDocument();
    });

    await waitFor(() => {
      const marked = Array.from(document.querySelectorAll('[data-stock-bar-active="true"]'));
      expect(marked.length).toBeGreaterThan(0);
      marked.forEach((el) => expect(el.getAttribute('data-stock-bar-code')).toBe('300750'));
    });

    // 旧报告那张不再带标记（否则会出现两张吸顶卡）
    expect(
      Array.from(document.querySelectorAll('[data-stock-bar-code="600519"]')).some(
        (el) => el.getAttribute('data-stock-bar-active') === 'true',
      ),
    ).toBe(false);
  });

  it('换查看标的 / 重复渲染：个股栏**不产生任何滚动写入**（只听用户的手）', async () => {
    const scrollSpy = spyScrollIntoView();
    const { rerender } = renderBar();
    await screen.findByText('贵州茅台');
    const { getScrollTopWrites } = stubScrollWrites();

    rerender(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar items={items} isLoading={false} onItemClick={vi.fn()} selectedStockCode="600519" />
      </SWRConfig>,
    );
    await waitFor(() => expect(activeCard()).toBeTruthy());

    for (let i = 0; i < 3; i += 1) {
      rerender(
        <SWRConfig value={{ provider: () => new Map() }}>
          <StockBar items={items} isLoading={false} onItemClick={vi.fn()} selectedStockCode="600519" />
        </SWRConfig>,
      );
    }
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 60));
    });

    expect(getScrollTopWrites()).toHaveLength(0);
    expect(scrollSpy).not.toHaveBeenCalled();
  });

  it('箭头带出现动画类（淡入 + 方向呼吸）', async () => {
    renderBar({ selectedStockCode: '600519' });

    const arrow = await screen.findByTestId('stock-bar-active-arrow');
    expect(arrow.className).toContain('stock-bar-active-arrow');
  });

  it('顶部固定卡：在滚动区之外（用户滚列表时它不动），并带着「当前查看」箭头', async () => {
    renderBar({ selectedStockCode: '600519' });

    const slot = await waitFor(() => {
      const el = pinnedSlot();
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });

    // 里头是真的那张可交互卡片（同一只票）
    expect(within(slot).getByText('贵州茅台')).toBeInTheDocument();
    expect(within(slot).getAllByRole('button').length).toBeGreaterThan(0);

    // 关键不变量：它不在 ScrollArea 视口里 → 用户滚列表时固定卡不动
    const viewport = document.querySelector('[data-testid="home-stock-bar-scroll"]') as HTMLElement;
    expect(viewport).toHaveAttribute('data-scroll-root', 'scroll-area');
    expect(screen.queryByTestId('home-stock-bar-back-to-top')).not.toBeInTheDocument();
    expect(viewport.contains(slot)).toBe(false);
    // 被抽到顶部的这一份就是"当前查看"的唯一一份：箭头在这里，列表里不再有它
    expect(within(slot).getByTestId('stock-bar-active-arrow')).toBeInTheDocument();
    expect(within(viewport).queryByText('贵州茅台')).not.toBeInTheDocument();
    expect(document.querySelectorAll('[data-stock-bar-pinned-slot="true"]')).toHaveLength(1);
  });

  it('列表里的卡片一律不吸顶（吸顶只发生在顶部固定卡上）：滚列表时不会有卡粘在中间', async () => {
    renderBar({ selectedStockCode: '600519' });
    await waitFor(() => expect(activeCard()).not.toBeNull());

    // 切到「全部」：其余票在同一面板里，逐张核对
    fireEvent.click(screen.getByRole('tab', { name: /全部/ }));
    await waitFor(() =>
      expect(
        Array.from(document.querySelectorAll('[data-stock-bar-code]')).map((el) =>
          el.getAttribute('data-stock-bar-code'),
        ),
      ).toContain('000001'),
    );

    const viewport = document.querySelector('[data-testid="home-stock-bar-scroll"]') as HTMLElement;
    const cards = Array.from(viewport.querySelectorAll('[data-stock-bar-code]'));
    expect(cards.length).toBeGreaterThan(0);
    cards.forEach((el) => {
      expect(el.className).not.toContain('sticky');
      expect(el.className).toContain('relative');
    });
    // 被抽到顶部的那只票不在列表里（列表与固定卡不重复）
    expect(within(viewport).queryByText('贵州茅台')).not.toBeInTheDocument();
  });

  it('可见行预热：进入视口的卡片会被喂给行情预取（同一次 flush 合并成一批）', async () => {
    const OriginalIO = (globalThis as { IntersectionObserver?: unknown }).IntersectionObserver;
    class FakeIntersectionObserver {
      static instances: FakeIntersectionObserver[] = [];
      static observed = new Set<Element>();
      private readonly callback: IntersectionObserverCallback;
      constructor(callback: IntersectionObserverCallback) {
        this.callback = callback;
        FakeIntersectionObserver.instances.push(this);
      }
      observe(el: Element) {
        FakeIntersectionObserver.observed.add(el);
      }
      unobserve(el: Element) {
        FakeIntersectionObserver.observed.delete(el);
      }
      disconnect() {}
      takeRecords() {
        return [];
      }
      root = null;
      rootMargin = '';
      thresholds = [0.01];
      /** 测试用：把所有已观察的卡片当作"已进入视口"回调一次 */
      emit() {
        this.callback(
          Array.from(FakeIntersectionObserver.observed).map(
            (target) => ({ target, isIntersecting: true }) as unknown as IntersectionObserverEntry,
          ),
          this as unknown as IntersectionObserver,
        );
      }
    }
    (globalThis as unknown as { IntersectionObserver: unknown }).IntersectionObserver =
      FakeIntersectionObserver;

    try {
      // 置顶区数据先就位，避免首帧"列表里短暂保留当前票"被可见行观察器记录
      useStockPoolStore.setState({ consoleHistory: [{ code: '600519', name: '贵州茅台' }] });
      renderBar({ selectedStockCode: '600519' });
      // 命中可能有多份（顶部固定卡 + 列表里那张）→ 用 findAllBy
      await screen.findAllByText('贵州茅台');
      await waitFor(() => expect(FakeIntersectionObserver.observed.size).toBeGreaterThan(0));

      // 被观察的卡片都带代码（观察挂在个股栏的滚动视口上；顶部固定卡不在视口里，不参与预热）
      const codes = Array.from(FakeIntersectionObserver.observed).map((el) =>
        el.getAttribute('data-stock-bar-code'),
      );
      // 顶部固定卡不在滚动视口里 → 不参与可见行预热（只有列表里那几张会被观察）
      const slot = pinnedSlot();
      Array.from(FakeIntersectionObserver.observed).forEach((el) => {
        expect(slot?.contains(el) ?? false).toBe(false);
      });
      codes.forEach((code) => expect(code).toBeTruthy());
      // 被抽到顶部固定卡的那只票不在滚动视口里 → 不参与可见行预热（它本来就在眼前）
      expect(codes).not.toContain('600519');
      expect(codes.length).toBeGreaterThan(0);

      // 触发可见回调 → 一帧内合并成一次批量预热（不是每张卡一条请求）
      const io = FakeIntersectionObserver.instances[0];
      expect(io).toBeTruthy();
      act(() => io.emit());

      await waitFor(() => expect(prefetchQuotesMock).toHaveBeenCalledTimes(1));
      expect(prefetchQuotesMock.mock.calls[0][0]).toEqual(expect.arrayContaining(codes));
    } finally {
      (globalThis as unknown as { IntersectionObserver: unknown }).IntersectionObserver = OriginalIO;
    }
  });

  it('置顶卡点击：走 onReturnConsole 回中控台，不重新拉取报告，且卡片继续常驻', async () => {
    const onReturnConsole = vi.fn();
    const onItemClick = vi.fn();
    renderBar({ selectedStockCode: '600519', selectedRecordId: 1, onReturnConsole, onItemClick });

    const slot = await waitFor(() => {
      const el = pinnedSlot();
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    fireEvent.click(within(slot).getByText('贵州茅台'));

    expect(onReturnConsole).toHaveBeenCalledTimes(1);
    expect(onItemClick).not.toHaveBeenCalled();
    expect(pinnedSlot()).not.toBeNull();
  });

  it('最近查看：第 1 只完整卡、第 2~5 只只显示标题行；点标题走 onSelectRecentStock，点 X 移出', async () => {
    const onSelectRecentStock = vi.fn();
    act(() => {
      useStockPoolStore.setState({
        consoleHistory: [
          { code: '600519', name: '贵州茅台' },
          { code: '300750', name: '宁德时代' },
          { code: '000001', name: '平安银行' },
          { code: '002594', name: '比亚迪' },
          { code: '600036', name: '招商银行' },
        ],
      });
    });
    renderBar({ selectedStockCode: '600519', onSelectRecentStock });

    await waitFor(() => expect(within(pinnedSlot() as HTMLElement).getByText('贵州茅台')).toBeInTheDocument());
    const recent = screen.getByTestId('stock-bar-recent-list');
    // 4 条紧凑行（共 5 只，当前那只用完整卡）
    expect(within(recent).getByText('宁德时代')).toBeInTheDocument();
    expect(within(recent).getByText('平安银行')).toBeInTheDocument();
    expect(within(recent).getByText('比亚迪')).toBeInTheDocument();
    expect(within(recent).getByText('招商银行')).toBeInTheDocument();
    expect(recent.querySelectorAll('[data-testid^="stock-bar-recent-open-"]')).toHaveLength(4);

    fireEvent.click(screen.getByTestId('stock-bar-recent-open-300750'));
    expect(onSelectRecentStock).toHaveBeenCalledWith('300750', '宁德时代');

    fireEvent.click(screen.getByTestId('stock-bar-recent-dismiss-002594'));
    await waitFor(() => {
      expect(screen.queryByTestId('stock-bar-recent-002594')).not.toBeInTheDocument();
    });
    // 关闭只影响最近查看队列，不影响当前查看的置顶卡
    expect(within(pinnedSlot() as HTMLElement).getByText('贵州茅台')).toBeInTheDocument();
    expect(useStockPoolStore.getState().consoleHistory.map((entry) => entry.code)).not.toContain('002594');
  });

  it('最近查看上限 5 只：第 6 只自动挤掉最旧的一条；界面最多 4 条紧凑行', async () => {
    act(() => {
      const { recordConsoleHistory } = useStockPoolStore.getState();
      recordConsoleHistory({ code: '600519', name: '贵州茅台' });
      recordConsoleHistory({ code: '300750', name: '宁德时代' });
      recordConsoleHistory({ code: '000001', name: '平安银行' });
      recordConsoleHistory({ code: '002594', name: '比亚迪' });
      recordConsoleHistory({ code: '600036', name: '招商银行' });
      recordConsoleHistory({ code: '601318', name: '中国平安' });
    });

    const codes = useStockPoolStore.getState().consoleHistory.map((entry) => entry.code);
    expect(codes).toEqual(['601318', '600036', '002594', '000001', '300750']);

    // 当前查看 600519 已被挤出队列：只剩最近 5 只里除当前外的紧凑行（这里当前不在队列，最多 4 条）
    // 重新把队列首项当作当前查看渲染：4 条紧凑行 + 1 张完整卡
    act(() => {
      useStockPoolStore.setState({
        consoleHistory: [
          { code: '600519', name: '贵州茅台' },
          { code: '300750', name: '宁德时代' },
          { code: '000001', name: '平安银行' },
          { code: '002594', name: '比亚迪' },
          { code: '600036', name: '招商银行' },
        ],
      });
    });
    renderBar({ selectedStockCode: '600519' });
    const recent = await screen.findByTestId('stock-bar-recent-list');
    expect(recent.querySelectorAll('[data-testid^="stock-bar-recent-open-"]')).toHaveLength(4);
    expect(within(pinnedSlot() as HTMLElement).getByText('贵州茅台')).toBeInTheDocument();
  });

  it('点击 X 关闭「当前查看」：置顶卡消失且不会被兜底补录立刻加回；重新打开该股后恢复显示', async () => {
    renderBar({ selectedStockCode: '600519', selectedRecordId: 1 });
    await waitFor(() => expect(within(pinnedSlot() as HTMLElement).getByText('贵州茅台')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('stock-bar-pinned-dismiss'));

    await waitFor(() => expect(pinnedSlot()).toBeNull());
    expect(useStockPoolStore.getState().consoleHistory).toHaveLength(0);
    const viewport = document.querySelector('[data-testid="home-stock-bar-scroll"]') as HTMLElement;
    expect(within(viewport).getByText('贵州茅台')).toBeInTheDocument();
    expect(screen.getByTestId('stock-bar-active-arrow')).toBeInTheDocument();

    // 等待若干帧：兜底补录不应把刚关闭的当前查看加回来
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 40));
    });
    expect(useStockPoolStore.getState().consoleHistory).toHaveLength(0);

    // 用户重新打开该股（走 openConsoleForStock）→ 置顶卡恢复
    act(() => {
      useStockPoolStore.getState().openConsoleForStock({ code: '600519', name: '贵州茅台' });
    });
    await waitFor(() => expect(screen.getByTestId('stock-bar-pinned-dismiss')).toBeInTheDocument());
  });
});
