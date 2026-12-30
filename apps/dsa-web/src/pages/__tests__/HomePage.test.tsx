import { act, configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SWRConfig, mutate as globalMutate } from 'swr';
import { analysisApi, DuplicateTaskError } from '../../api/analysis';
import { agentApi } from '../../api/agent';
import { historyApi } from '../../api/history';
import { poolAnalysisApi } from '../../api/poolAnalysis';
import { industryHeatmapApi } from '../../api/industryHeatmap';
import { industryFlowApi } from '../../api/industryFlow';
import { systemConfigApi } from '../../api/systemConfig';
import { UiLanguageProvider } from '../../contexts/UiLanguageContext';
import { useStockPoolStore } from '../../stores';
import { __resetReportDetailCache } from '../../stores/stockPoolStore';
import { useUIStore } from '../../stores/uiStore';
import { requestNotificationPermission, sendNotification } from '../../utils/notificationUtils';
import type { RunFlowSnapshot } from '../../types/runFlow';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';
import { UI_LANGUAGE_STORAGE_KEY } from '../../utils/uiLanguage';
import HomePage from '../HomePage';

// 本文件是最重的集成用例（整页渲染 + 多面板异步取数）。全量并行时（本机 2 vCPU、
// 多 worker 抢 CPU）DOM 回填会被明显拉长，全局 10s 的 asyncUtilTimeout 偶发不够，
// 表现为 findBy* 在「元素最终会出现」的用例上超时。这里只对本文件放宽到 30s，
// 测试语义不变，也不影响其它文件对真实失败的快速反馈。
configure({ asyncUtilTimeout: 30000 });

const navigateMock = vi.fn();
const { getFourPriceRankMock } = vi.hoisted(() => ({ getFourPriceRankMock: vi.fn() }));
const { poolAnalysisGetMock } = vi.hoisted(() => ({ poolAnalysisGetMock: vi.fn() }));
const { realtimeQuoteMock } = vi.hoisted(() => ({ realtimeQuoteMock: vi.fn() }));

// 公共池报告：本文件只断言"命中→直接渲染 / 未命中→直接提交分析"
vi.mock('../../api/poolAnalysis', () => ({
  poolAnalysisApi: {
    get: (...args: unknown[]) => poolAnalysisGetMock(...args),
    stats: vi.fn().mockResolvedValue({ total: 0, fresh24h: 0 }),
    // 个股栏并入池报告（loadStockBar / refreshStockBar 会在同一次刷新里取池列表）
    list: vi.fn().mockResolvedValue({ total: 0, items: [] }),
  },
}));

// 「四价强弱榜」取数：本文件只断言"点行是浏览还是提交"，不依赖真实台账
vi.mock('../../api/jiayiScore', async () => {
  const actual = await vi.importActual<typeof import('../../api/jiayiScore')>('../../api/jiayiScore');
  return { ...actual, getFourPriceRank: (...args: unknown[]) => getFourPriceRankMock(...args) };
});

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => navigateMock,
  };
});

// 首页大屏的路由中枢会批量探测真实端点；整页集成测试必须断开，
// 否则 jsdom 里 axios 会发真实请求把用例拖挂（与大屏单测同一处理）。
vi.mock('../../components/home/useHubRouteStatus', () => ({
  useHubRouteStatus: () => ({
    statuses: {},
    latencyMs: {},
    summary: { total: 0, probed: 0, online: 0, degraded: 0, offline: 0, ratio: 0, hasResult: false },
    checkedAt: null,
    loading: false,
    refresh: vi.fn(),
    staticMode: false,
  }),
}));

vi.mock('../../api/history', () => ({
  historyApi: {
    getList: vi.fn(),
    getDetail: vi.fn(),
    getNews: vi.fn().mockResolvedValue({ total: 0, items: [] }),
    getMarkdown: vi.fn().mockResolvedValue('# report'),
    getDiagnostics: vi.fn(),
    getRecordFlow: vi.fn(),
    getStockBarList: vi.fn().mockResolvedValue({ total: 0, items: [] }),
    deleteByCode: vi.fn(),
  },
}));

vi.mock('../../api/analysis', async () => {
  const actual = await vi.importActual<typeof import('../../api/analysis')>('../../api/analysis');
  return {
    ...actual,
    analysisApi: {
      // 先铺开真实实现：本文件只覆盖需要断言的方法。
      // 若像以前那样「整对象只有 7 个 vi.fn()」，任何新增接口（如 nextDayHistory /
      // nextDayHistoryCsvUrl）都会在这里缺失，组件渲染或副作用里一调用就
      // `undefined is not a function`，整棵 HomePage 渲染崩溃 —— 曾导致 18 个用例集体失败。
      ...actual.analysisApi,
      analyzeAsync: vi.fn(),
      triggerMarketReview: vi.fn(),
      getStatus: vi.fn(),
      getTasks: vi.fn(),
      getTaskFlow: vi.fn(),
      cancelTask: vi.fn(),
      forceReleaseMarketReviewLock: vi.fn(),
      // 以下默认走真实实现会真的发网络请求（jsdom 下无意义），显式桩化，保持测试静默、确定。
      nextDayHistory: vi.fn().mockResolvedValue({
        days: 7,
        count: 0,
        items: [],
        stats: { verified: 0, grades: {} },
      }),
      nextDayHistoryCsvUrl: vi.fn().mockReturnValue('/api/v1/kronos/next-day-history.csv?days=7'),
      getTaskStreamUrl: vi.fn().mockReturnValue(''),
    },
  };
});

// stockIndexLoader 在 jsdom 下会 fetch 相对路径（/stocks.index.*.json）失败并重试，
// 每轮 1s+2s 退避 → 每个用例白等约 3s，重负载机器上直接顶到超时。
// 首页用例不依赖真实索引数据，这里桩掉；返回值保持与真实失败时一致
// （loaded:false + fallback:true），使 StockAutocomplete 仍走"降级输入框"分支，
// 行为与原来完全等价，只是省掉 3s 退避。
vi.mock('../../utils/stockIndexLoader', () => ({
  loadStockIndex: vi.fn().mockResolvedValue({ data: [], loaded: false, fallback: true }),
  loadUsStockIndex: vi.fn().mockResolvedValue([]),
}));

vi.mock('../../api/systemConfig', () => ({
  systemConfigApi: {
    getSetupStatus: vi.fn(),
    getWatchlist: vi.fn().mockResolvedValue([]),
  },
}));

vi.mock('../../api/agent', () => ({
  agentApi: {
    getSkills: vi.fn(),
  },
}));

vi.mock('../../api/preMarket', () => ({
  preMarketApi: {
    getLatest: vi.fn().mockResolvedValue({ success: true, data: null, message: '今日尚无开盘前分析' }),
    getHistory: vi.fn().mockResolvedValue({ success: true, data: [] }),
    runAnalysis: vi.fn().mockResolvedValue({ success: true, data: null }),
  },
}));

// Keep HomePage tests deterministic and silent. Weather is not the subject of
// this suite; both consumers already handle a null result.
vi.mock('../../api/weather', () => ({
  weatherApi: {
    getCurrentWeather: vi.fn().mockResolvedValue(null),
    getNextDayForecast: vi.fn().mockResolvedValue(null),
  },
}));

vi.mock('../../api/industryHeatmap', () => ({
  industryHeatmapApi: {
    get: vi.fn().mockResolvedValue({ success: true, data: null }),
  },
}));

vi.mock('../../api/industryFlow', () => ({
  industryFlowApi: {
    get: vi.fn().mockResolvedValue({ success: true, data: null }),
  },
}));

vi.mock('../../hooks/useTaskStream', () => ({
  useTaskStream: vi.fn(),
}));

vi.mock('../../hooks/useRealtimeQuote', () => ({
  useRealtimeQuote: (...args: unknown[]) => realtimeQuoteMock(...args),
  useRealtimeQuotesBatch: () => ({
    quotes: new Map(),
    isLoading: false,
    error: null,
    refresh: vi.fn(),
  }),
}));

vi.mock('../../api/marketForceMap', async () => {
  const actual = await vi.importActual<typeof import('../../api/marketForceMap')>('../../api/marketForceMap');
  return {
    ...actual,
    marketForceMapApi: {
      ...actual.marketForceMapApi,
      get: vi.fn().mockResolvedValue({
        success: true,
        data: {
          industries: [],
          stocks: {
            '600519': {
              name: '贵州茅台',
              changePct: -4.39,
              actualClose: 32.05,
            },
          },
        },
      }),
      getValuation: vi.fn().mockResolvedValue(null),
    },
  };
});

vi.mock('../../utils/notificationUtils', () => ({
  requestNotificationPermission: vi.fn(),
  sendNotification: vi.fn(),
}));

// 「多股盯盘」页签依赖图表与实时行情；首页用例只验证入口归属，桩成轻量占位。
vi.mock('../../components/sim/MultiStockMonitorPanel', () => ({
  MultiStockMonitorPanel: ({ accountId }: { accountId: number | null }) => (
    <div data-testid="multi-stock-monitor-panel">多股盯盘面板:{accountId ?? 'none'}</div>
  ),
}));

// 多股盯盘 / 跟随交易打开时才取模拟账户；jsdom 下不发真实请求。
vi.mock('../../api/sim', () => ({
  simApi: {
    getAccount: vi.fn().mockResolvedValue({ id: 7 }),
    listFollowPlans: vi.fn().mockResolvedValue({
      accountId: 7,
      generatedAt: '2026-10-12T22:00:00',
      tradeDate: '2026-10-12',
      dataSource: 'market_quant',
      budgetPerPlan: 0,
      budgetPct: 0,
      lotSize: 100,
      stopLossPct: 0,
      tolerancePct: 0,
      equity: {},
      plans: [],
      followed: [],
    }),
  },
}));

const historyItem = {
  id: 1,
  queryId: 'q-1',
  stockCode: '600519',
  stockName: '贵州茅台',
  sentimentScore: 82,
  operationAdvice: '买入',
  createdAt: '2026-03-18T08:00:00Z',
};

const historyReport = {
  meta: {
    id: 1,
    queryId: 'q-1',
    stockCode: '600519',
    stockName: '贵州茅台',
    reportType: 'detailed' as const,
    reportLanguage: 'zh' as const,
    createdAt: '2026-03-18T08:00:00Z',
  },
  summary: {
    analysisSummary: '趋势维持强势',
    operationAdvice: '继续观察买点',
    trendPrediction: '短线震荡偏强',
    sentimentScore: 78,
  },
};

const marketReviewHistoryItem = {
  id: 2,
  queryId: 'market-review-q-1',
  stockCode: 'MARKET',
  stockName: '大盘复盘',
  reportType: 'market_review' as const,
  createdAt: '2026-03-18T08:00:00Z',
};

const marketReviewHistoryReport = {
  meta: {
    id: 2,
    queryId: 'market-review-q-1',
    stockCode: 'MARKET',
    stockName: '大盘复盘',
    reportType: 'market_review' as const,
    reportLanguage: 'zh' as const,
    createdAt: '2026-03-18T08:00:00Z',
  },
  summary: {
    analysisSummary: '大盘复盘摘要',
    operationAdvice: '查看复盘',
    trendPrediction: '大盘复盘',
    sentimentScore: 50,
  },
};

const runFlowSnapshot: RunFlowSnapshot = {
  taskId: 'task-1',
  traceId: 'trace-1',
  stockCode: '600519',
  stockName: '贵州茅台',
  status: 'running',
  generatedAt: '2026-06-08T08:00:00Z',
  summary: {
    elapsedMs: 1200,
    failedAttempts: 0,
    fallbackCount: 0,
    dataSourceCount: 1,
    eventCount: 1,
  },
  lanes: [
    { id: 'entry', label: '入口', order: 1 },
    { id: 'analysis', label: '分析引擎', order: 2 },
  ],
  nodes: [
    {
      id: 'request',
      lane: 'entry',
      kind: 'entry',
      label: '用户请求',
      status: 'success',
    },
    {
      id: 'analysis',
      lane: 'analysis',
      kind: 'analysis',
      label: '分析流程',
      status: 'running',
    },
  ],
  edges: [
    {
      id: 'request-analysis',
      from: 'request',
      to: 'analysis',
      kind: 'control',
      status: 'running',
      label: '调度',
    },
  ],
  events: [
    {
      id: 'evt-1',
      timestamp: '2026-06-08T08:00:00Z',
      severity: 'info',
      type: 'task_started',
      nodeId: 'analysis',
      title: '任务开始',
    },
  ],
};

/**
 * 打开「系统控制中心 → 任务面板」抽屉。
 *
 * 侧栏内联的「分析任务」面板已隐藏（见 HomePage 的 SHOW_SIDEBAR_TASK_PANEL），
 * 任务列表与授权入口改由该抽屉承载；天气模块默认收起，需先把主滚动区滚到顶部才会展开。
 */
async function openTaskDrawer(): Promise<void> {
  fireEvent.scroll(screen.getByTestId('home-dashboard-scroll'), { target: { scrollTop: 0 } });
  // 按钮名带运行中任务数徽标（如「任务面板 1」）故用正则；天气模块桌面/手机各渲染一份，取第一个。
  const buttons = await screen.findAllByRole('button', { name: /任务面板/ });
  fireEvent.click(buttons[0]);
}

describe('HomePage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // 用例里会按需 vi.useFakeTimers()；不还原的话会漏给后面所有用例，
    // 假时钟下 requestAnimationFrame 不再回调，滚动定位类断言会整片静默失败。
    vi.useRealTimers();
    navigateMock.mockReset();
    window.localStorage.clear();
    window.localStorage.setItem(UI_LANGUAGE_STORAGE_KEY, 'zh');
    useStockPoolStore.getState().resetDashboardState();
    __resetReportDetailCache();
    useUIStore.getState().setNotificationsEnabled(false);
    useUIStore.getState().resetConsoleWatermark();
    vi.mocked(analysisApi.getTasks).mockResolvedValue({
      total: 0,
      pending: 0,
      processing: 0,
      tasks: [],
    });
    vi.mocked(agentApi.getSkills).mockResolvedValue({ skills: [], default_skill_id: '' });
    realtimeQuoteMock.mockReturnValue({
      quote: null,
      isLoading: false,
      error: null,
      refresh: vi.fn(),
    });
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({ total: 0, items: [] });
    poolAnalysisGetMock.mockResolvedValue({
      available: false,
      code: '',
      message: '公共池还没有这只票的报告',
    });
    vi.mocked(historyApi.getDiagnostics).mockResolvedValue({
      status: 'unknown',
      statusLabel: '未知',
      reason: '旧报告或诊断证据不足，无法判断本次运行状态',
      components: {},
      copyText: 'data_status: unknown',
    });
    vi.mocked(historyApi.getRecordFlow).mockResolvedValue(runFlowSnapshot);
    vi.mocked(analysisApi.getTaskFlow).mockResolvedValue(runFlowSnapshot);
    vi.mocked(systemConfigApi.getSetupStatus).mockResolvedValue({
      isComplete: true,
      readyForSmoke: true,
      requiredMissingKeys: [],
      nextStepKey: null,
      checks: [],
    });
  });

  it('renders the dashboard workspace and auto-loads the first report', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      taskId: 'task-1',
      status: 'pending',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const dashboard = await screen.findByTestId('home-dashboard');
    expect(dashboard).toBeInTheDocument();
    expect(dashboard.className).toContain('h-full');
    expect(dashboard.className).toContain('flex-col');
    expect(dashboard.className).toContain('overflow-hidden');
    expect(dashboard.firstElementChild?.className).toContain('min-h-0');
    expect(dashboard.querySelector('.flex-1.flex.min-h-0.overflow-hidden')).toBeTruthy();
    expect(screen.getByTestId('home-dashboard-scroll')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport })).toBeInTheDocument();
    expect(
      screen.getByRole('button', {
        name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport,
      }),
    ).toBeInTheDocument();
    expect(historyApi.getMarkdown).not.toHaveBeenCalled();
  });

  it('loads markdown only after opening the full report drawer', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);
    vi.mocked(historyApi.getMarkdown).mockResolvedValue('# Full Markdown Report');

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const fullReportButton = await screen.findByRole('button', {
      name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport,
    });
    expect(historyApi.getMarkdown).not.toHaveBeenCalled();

    fireEvent.click(fullReportButton);

    await waitFor(() => {
      expect(historyApi.getMarkdown).toHaveBeenCalledWith(historyReport.meta.id);
    });
    expect(await screen.findByRole('heading', { name: 'Full Markdown Report' })).toBeInTheDocument();
  });

  it('history empty: the bottom 「开始分析」 placeholder is no longer rendered', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(screen.queryByText('开始分析')).not.toBeInTheDocument();
    expect(screen.queryByText('输入股票代码进行分析，或从左侧选择历史报告查看。')).not.toBeInTheDocument();
    expect(await screen.findByText('暂无个股记录')).toBeInTheDocument();
  });

  it('opens the run-flow drawer from an active task in TaskPanel', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.getTasks).mockResolvedValue({
      total: 1,
      pending: 0,
      processing: 1,
      tasks: [
        {
          taskId: 'task-1',
          traceId: 'trace-1',
          stockCode: '600519',
          stockName: '贵州茅台',
          status: 'processing',
          progress: 35,
          message: '分析中',
          reportType: 'detailed',
          createdAt: '2026-06-08T08:00:00Z',
        },
      ],
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await openTaskDrawer();
    fireEvent.click(await screen.findByRole('button', { name: '查看 贵州茅台 运行流' }));

    await waitFor(() => {
      expect(analysisApi.getTaskFlow).toHaveBeenCalledWith('task-1');
    });
    expect(await screen.findByTestId('run-flow-panel')).toBeInTheDocument();
    expect(screen.getByText('贵州茅台 运行流')).toBeInTheDocument();
  });

  it('opens the run-flow drawer from completed report diagnostics', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByText('运行状态'));
    fireEvent.click(screen.getByRole('button', { name: '查看历史记录 1 运行流' }));

    await waitFor(() => {
      expect(historyApi.getRecordFlow).toHaveBeenCalledWith(1);
    });
    expect(await screen.findByTestId('run-flow-panel')).toBeInTheDocument();
    expect(screen.getByText('贵州茅台 历史运行流')).toBeInTheDocument();
  });

  it('keeps market review history out of the stock bar', async () => {
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({
      total: 1,
      items: [{
        id: 11,
        stockCode: 'AAPL',
        stockName: 'Apple',
        reportType: 'detailed',
        sentimentScore: 72,
        operationAdvice: '观察',
        analysisCount: 2,
        lastAnalysisTime: '2026-03-19T08:00:00Z',
      }],
    });
    vi.mocked(historyApi.getList).mockImplementation((params: { reportType?: string } = {}) => {
      if (params.reportType === 'market_review') {
        return Promise.resolve({
          total: 1,
          page: 1,
          limit: 10,
          items: [marketReviewHistoryItem],
        });
      }
      return Promise.resolve({
        total: 1,
        page: 1,
        limit: 20,
        items: [marketReviewHistoryItem],
      });
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(marketReviewHistoryReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    // 个股栏只保留个股：大盘复盘不再以 MARKET 卡片出现（入口在页眉「大盘复盘」）。
    const stockCard = await screen.findByRole('button', { name: /AAPL/ });
    expect(stockCard).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /MARKET/ })).not.toBeInTheDocument();
    expect(screen.queryByText('大盘复盘历史')).not.toBeInTheDocument();
    // 历史数据仍按 MARKET 口径加载，供页眉复盘入口与摘要模块使用。
    expect(historyApi.getList).toHaveBeenCalledWith({
      stockCode: 'MARKET',
      reportType: 'market_review',
      page: 1,
      limit: 10,
    });
  });

  it('never renders a MARKET card in the stock bar even when market review history exists', async () => {
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({
      total: 0,
      items: [],
    });
    vi.mocked(historyApi.getList).mockImplementation((params: { reportType?: string } = {}) => {
      if (params.reportType === 'market_review') {
        return Promise.resolve({
          total: 1,
          page: 1,
          limit: 10,
          items: [marketReviewHistoryItem],
        });
      }
      return Promise.resolve({
        total: 0,
        page: 1,
        limit: 20,
        items: [],
      });
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    // 历史存在时，MARKET 已在个股栏数据源里被剔除：既不渲染卡片，也不提供删除入口。
    await waitFor(() => {
      expect(historyApi.getList).toHaveBeenCalledWith({
        stockCode: 'MARKET',
        reportType: 'market_review',
        page: 1,
        limit: 10,
      });
    });
    expect(screen.queryByRole('button', { name: /MARKET/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /删除 大盘复盘 历史记录/ })).not.toBeInTheDocument();
  });

  it('surfaces duplicate task warnings from dashboard submission', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.analyzeAsync).mockRejectedValue(
      new DuplicateTaskError('600519', 'task-1', '股票 600519 正在分析中'),
    );

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const input = await screen.findByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL');
    fireEvent.change(input, { target: { value: '600519' } });
    fireEvent.click(screen.getByRole('button', { name: '分析' }));

    await waitFor(() => {
      expect(screen.getByText(/股票 600519 正在分析中/)).toBeInTheDocument();
    });
    expect(screen.getByText(/股票 600519 正在分析中/).closest('[role="alert"]')).toBeInTheDocument();
  });

  it('top search opens an existing stock-bar item without starting a new analysis', async () => {
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({
      total: 1,
      items: [{
        id: 11,
        stockCode: 'AAPL',
        stockName: 'Apple',
        reportType: 'detailed',
        sentimentScore: 72,
        operationAdvice: '观察',
        analysisCount: 2,
        lastAnalysisTime: '2026-03-19T08:00:00Z',
      }],
    });
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue({
      ...historyReport,
      meta: {
        ...historyReport.meta,
        id: 11,
        stockCode: 'AAPL',
        stockName: 'Apple',
      },
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const input = await screen.findByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL');
    fireEvent.change(input, { target: { value: 'AAPL' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(historyApi.getDetail).toHaveBeenCalledWith(11));
    expect(analysisApi.analyzeAsync).not.toHaveBeenCalled();
  });

  it('top search starts deep analysis when the stock is not in the stock bar', async () => {
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({ total: 0, items: [] });
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      taskId: 'task-new-search',
      status: 'pending',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const input = await screen.findByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL');
    fireEvent.change(input, { target: { value: '601318' } });
    fireEvent.click(screen.getByRole('button', { name: '分析' }));

    await waitFor(() => {
      expect(analysisApi.analyzeAsync).toHaveBeenCalledWith(expect.objectContaining({
        stockCode: '601318',
        selectionSource: 'manual',
      }));
    });
  });

  it('top search opens an existing public-pool report without starting analysis', async () => {
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({ total: 0, items: [] });
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    poolAnalysisGetMock.mockResolvedValue({
      available: true,
      code: '688137',
      name: '亿田智能',
      generatedAt: '2026-10-22T10:00:00+08:00',
      stale: false,
      source: 'user',
      report: {
        ...historyReport,
        meta: {
          ...historyReport.meta,
          id: 0,
          stockCode: '688137',
          stockName: '亿田智能',
        },
      },
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const input = await screen.findByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL');
    fireEvent.change(input, { target: { value: '688137' } });
    fireEvent.click(screen.getByRole('button', { name: '分析' }));

    await waitFor(() => {
      expect(useStockPoolStore.getState().selectedReport?.meta.stockCode).toBe('688137');
    });
    expect(poolAnalysisGetMock).toHaveBeenCalledWith('688137');
    expect(analysisApi.analyzeAsync).not.toHaveBeenCalled();
  });

  it('dismisses the duplicate task banner when its close button is clicked', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL');

    act(() => {
      useStockPoolStore.setState({ duplicateError: '股票 600519 正在分析中，请等待完成' });
    });

    expect(screen.getByText(/股票 600519 正在分析中/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '关闭' }));

    expect(screen.queryByText(/股票 600519 正在分析中/)).not.toBeInTheDocument();
  });

  it('auto-dismisses the duplicate task banner after 5 seconds', async () => {
    vi.useFakeTimers();
    try {
      vi.mocked(historyApi.getList).mockResolvedValue({
        total: 0,
        page: 1,
        limit: 20,
        items: [],
      });

      render(
        <MemoryRouter>
          <HomePage />
        </MemoryRouter>,
      );

      await act(async () => {
        await Promise.resolve();
      });

      act(() => {
        useStockPoolStore.setState({ duplicateError: '股票 600519 正在分析中，请等待完成' });
      });

      expect(screen.getByText(/股票 600519 正在分析中/)).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(4999);
      });
      expect(screen.getByText(/股票 600519 正在分析中/)).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(screen.queryByText(/股票 600519 正在分析中/)).not.toBeInTheDocument();
    } finally {
      vi.runOnlyPendingTimers();
      vi.useRealTimers();
    }
  });

  it('restarts the auto-dismiss countdown when a duplicate task is triggered again', async () => {
    vi.useFakeTimers();
    try {
      vi.mocked(historyApi.getList).mockResolvedValue({
        total: 0,
        page: 1,
        limit: 20,
        items: [],
      });

      render(
        <MemoryRouter>
          <HomePage />
        </MemoryRouter>,
      );

      await act(async () => {
        await Promise.resolve();
      });

      act(() => {
        useStockPoolStore.setState({ duplicateError: '股票 600519 正在分析中，请等待完成' });
      });

      await act(async () => {
        await vi.advanceTimersByTimeAsync(4000);
      });
      expect(screen.getByText(/股票 600519 正在分析中/)).toBeInTheDocument();

      // Trigger the duplicate prompt again (the store clears then re-sets the message).
      act(() => {
        useStockPoolStore.setState({ duplicateError: null });
      });
      act(() => {
        useStockPoolStore.setState({ duplicateError: '股票 600519 正在分析中，请等待完成' });
      });

      // 4s after the restart: still within the fresh 5s window because the countdown reset.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(4000);
      });
      expect(screen.getByText(/股票 600519 正在分析中/)).toBeInTheDocument();

      // Crossing the fresh 5s threshold finally closes the banner.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000);
      });
      expect(screen.queryByText(/股票 600519 正在分析中/)).not.toBeInTheDocument();
    } finally {
      vi.runOnlyPendingTimers();
      vi.useRealTimers();
    }
  });

  it('submits market review from the home toolbar', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValue({
      status: 'accepted',
      sendNotification: true,
      message: '大盘复盘任务已提交',
      taskId: 'task-1',
    });
    vi.mocked(analysisApi.getStatus).mockResolvedValue({
      taskId: 'task-1',
      status: 'completed',
      marketReviewReport: '市场复盘报告示例文本',
    });
    vi.mocked(historyApi.getMarkdown).mockResolvedValue([
      '# 大盘复盘详情',
      '',
      '## 市场情绪与赚钱效应',
      '',
      '**赚钱效应** 改善',
    ].join('\n'));

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '大盘复盘' }));

    await waitFor(() => {
      expect(analysisApi.triggerMarketReview).toHaveBeenCalledWith({ sendNotification: true });
    });
    expect(await screen.findByText('大盘复盘已完成')).toBeInTheDocument();
    expect(await screen.findByText('市场复盘报告示例文本')).toBeInTheDocument();
    expect(analysisApi.getStatus).toHaveBeenCalledWith('task-1');
  });

  it('keeps report language unset while the UI language is English', async () => {
    // UI 语言只负责界面文案，不应隐式写入分析报告的 reportLanguage。
    window.localStorage.setItem(UI_LANGUAGE_STORAGE_KEY, 'en');
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      taskId: 'task-1',
      status: 'pending',
    });
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValue({
      status: 'accepted',
      sendNotification: true,
      message: 'Market review task submitted',
      taskId: 'market-task-1',
    });
    vi.mocked(analysisApi.getStatus).mockResolvedValue({
      taskId: 'market-task-1',
      status: 'completed',
      marketReviewReport: 'Market review report',
      marketReviewPayload: {
        kind: 'market_review',
        language: 'en',
        title: 'Market review',
        sections: [],
      },
    });

    render(
      <UiLanguageProvider>
        <MemoryRouter>
          <HomePage />
        </MemoryRouter>
      </UiLanguageProvider>,
    );

    fireEvent.change(await screen.findByPlaceholderText('Enter a stock code or name, e.g. 600519, Kweichow Moutai, AAPL'), {
      target: { value: 'AAPL' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Analyze' }));
    fireEvent.click(screen.getByRole('button', { name: 'Market review' }));

    await waitFor(() => {
      expect(analysisApi.analyzeAsync).toHaveBeenCalled();
      expect(analysisApi.triggerMarketReview).toHaveBeenCalledWith({ sendNotification: true });
    });
    expect(vi.mocked(analysisApi.analyzeAsync).mock.calls[0]?.[0]).not.toHaveProperty('reportLanguage');
  });

  it('uses the payload language for live market review controls', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValue({
      status: 'accepted',
      sendNotification: true,
      message: 'Market review task submitted',
      taskId: 'task-1',
    });
    vi.mocked(analysisApi.getStatus).mockResolvedValue({
      taskId: 'task-1',
      status: 'completed',
      marketReviewReport: '# US Market Recap\n\n## Summary\n\nUS market review body',
      marketReviewPayload: {
        kind: 'market_review',
        region: 'us',
        language: 'en',
        title: 'US Market Recap',
        sections: [
          {
            key: 'summary',
            title: 'Summary',
            markdown: 'US market review body',
          },
        ],
      },
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '大盘复盘' }));

    expect(await screen.findByRole('button', { name: 'Copy Markdown Source' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy Plain Text' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '复制 Markdown 源码' })).not.toBeInTheDocument();
  });

  it('scrolls the dashboard to market review feedback after toolbar clicks', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValue({
      status: 'accepted',
      sendNotification: true,
      message: '大盘复盘任务已提交',
      taskId: 'task-1',
    });
    vi.mocked(analysisApi.getStatus).mockResolvedValue({
      taskId: 'task-1',
      status: 'completed',
      marketReviewReport: '市场复盘报告示例文本',
    });
    vi.mocked(historyApi.getMarkdown).mockResolvedValue([
      '# 大盘复盘详情',
      '',
      '## 市场情绪与赚钱效应',
      '',
      '**赚钱效应** 改善',
    ].join('\n'));

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });
    const dashboardScroll = screen.getByTestId('home-dashboard-scroll');
    const scrollToMock = vi.fn(function scrollTo(this: HTMLElement, options?: ScrollToOptions) {
      if (typeof options?.top === 'number') {
        this.scrollTop = options.top;
      }
    });
    Object.defineProperty(dashboardScroll, 'scrollTo', {
      configurable: true,
      value: scrollToMock,
    });
    dashboardScroll.scrollTop = 480;

    fireEvent.click(screen.getByRole('button', { name: '大盘复盘' }));

    await waitFor(() => {
      expect(scrollToMock).toHaveBeenCalledWith({ top: 0, behavior: 'smooth' });
    });
    expect(dashboardScroll.scrollTop).toBe(0);
    expect(await screen.findByText('大盘复盘已完成')).toBeInTheDocument();
  });

  it('keeps market review results in the main dashboard scroll area', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValue({
      status: 'accepted',
      sendNotification: true,
      message: '大盘复盘任务已提交',
      taskId: 'task-1',
    });
    vi.mocked(analysisApi.getStatus).mockResolvedValue({
      taskId: 'task-1',
      status: 'completed',
      marketReviewReport: [
        '# A股市场复盘',
        '',
        '> 市场情绪修复',
        '',
        '## 指数概览',
        '',
        '| 指数 | 表现 |',
        '| --- | --- |',
        '| 上证指数 | 震荡走强 |',
        '',
        '## 风险提示',
        '',
        '- 资金回流核心资产',
      ].join('\n'),
      marketReviewPayload: {
        kind: 'market_review',
        region: 'cn',
        title: 'A股市场复盘',
        breadth: {
          upCount: 3200,
          downCount: 1700,
          limitUpCount: 60,
          limitDownCount: 8,
          totalAmount: 9800,
          turnoverUnit: '亿',
        },
        indices: [
          {
            code: '000001',
            name: '上证指数',
            current: 3150.2,
            changePct: 0.62,
            high: 3168.4,
            low: 3120.8,
          },
        ],
        sections: [
          {
            key: 'index_overview',
            title: '指数概览',
            markdown: '| 指数 | 表现 |\n| --- | --- |\n| 上证指数 | 震荡走强 |',
          },
          {
            key: 'risk',
            title: '风险提示',
            markdown: '- 资金回流核心资产',
          },
        ],
      },
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '大盘复盘' }));

    const dashboardScroll = screen.getByTestId('home-dashboard-scroll');
    const marketReviewReport = await screen.findByTestId('market-review-report');
    expect(dashboardScroll).toContainElement(marketReviewReport);
    expect(marketReviewReport.className).not.toContain('max-h-64');
    expect(marketReviewReport.className).not.toContain('overflow-y-auto');
    expect(screen.getByRole('heading', { name: '结构化大盘数据' })).toBeInTheDocument();
    expect(screen.getByText('3200')).toBeInTheDocument();
    expect(screen.getByText('3150.20')).toBeInTheDocument();

    // 原文不再折叠：结构化卡已覆盖的「指数概览」章节直接不渲染，
    // 其余章节常显，读屏无需展开即可读到全文。
    expect(marketReviewReport).not.toHaveAttribute('hidden');
    expect(screen.queryByTestId('market-review-full-source-toggle')).not.toBeInTheDocument();
    expect(marketReviewReport.querySelector('h2, h3')?.textContent).not.toBe('A股市场复盘');
    expect(screen.queryByRole('heading', { name: '指数概览' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '风险提示' })).toBeInTheDocument();
    expect(screen.getAllByRole('table').length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText('# A股市场复盘')).not.toBeInTheDocument();
    expect(screen.queryByText('开始分析')).not.toBeInTheDocument();
  });

  it('shows first-run setup gaps and links to settings', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(systemConfigApi.getSetupStatus).mockResolvedValue({
      isComplete: false,
      readyForSmoke: false,
      requiredMissingKeys: ['llm_primary', 'stock_list'],
      nextStepKey: 'llm_primary',
      checks: [
        {
          key: 'llm_primary',
          title: 'LLM 主渠道',
          category: 'ai_model',
          required: true,
          status: 'needs_action',
          message: '缺少主模型配置',
        },
        {
          key: 'stock_list',
          title: '自选股',
          category: 'base',
          required: true,
          status: 'needs_action',
          message: '缺少自选股',
        },
      ],
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByText('基础配置未完成')).toBeInTheDocument();
    expect(screen.getByText(/LLM 主渠道、自选股/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '去配置' }));
    expect(navigateMock).toHaveBeenCalledWith('/settings');
  });

  it('navigates to chat with report context when asking a follow-up question', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const followUpButton = await screen.findByRole('button', { name: '追问 AI' });
    fireEvent.click(followUpButton);

    expect(navigateMock).toHaveBeenCalledWith(
      '/chat?stock=600519&name=%E8%B4%B5%E5%B7%9E%E8%8C%85%E5%8F%B0&recordId=1',
    );
  });

  it('opens and closes the mobile history drawer without changing dashboard styles', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });

    const { container } = render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const trigger = await screen.findByRole('button', { name: '历史记录' });
    fireEvent.click(trigger);

    expect(container.querySelector('.page-drawer-overlay')).toBeTruthy();
    expect(container.querySelector('.dashboard-card')).toBeTruthy();

    fireEvent.click(container.querySelector('[data-testid="home-stock-sidebar-overlay"]') as HTMLElement);

    await waitFor(() => {
      expect(container.querySelector('.page-drawer-overlay')).toBeFalsy();
    });
  });

  it('keeps same-stock history range controls in empty result state and allows switching back', async () => {
    const staleReport = {
      ...historyReport,
      meta: {
        ...historyReport.meta,
        createdAt: '2020-01-01T08:00:00Z',
      },
    };

    vi.mocked(historyApi.getStockBarList).mockResolvedValue({
      total: 1,
      items: [
        {
          id: 1,
          stockCode: '600519',
          stockName: '贵州茅台',
          reportType: 'detailed',
          sentimentScore: 58,
          operationAdvice: '继续观察买点',
          analysisCount: 2,
          lastAnalysisTime: '2026-03-21T08:00:00Z',
        },
      ],
    });

    vi.mocked(historyApi.getList).mockImplementation((params: { stockCode?: string; startDate?: string } = {}) => {
      if (!Object.prototype.hasOwnProperty.call(params, 'stockCode')) {
        return Promise.resolve({
          total: 1,
          page: 1,
          limit: 20,
          items: [historyItem],
        });
      }

      return Promise.resolve({
        total: 0,
        page: 1,
        limit: 20,
        items: [],
      });
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(staleReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const historyTrendButton = await screen.findByRole('button', { name: '历史趋势' });
    fireEvent.click(historyTrendButton);

    const range30Button = await screen.findByRole('button', { name: '近30天' });
    fireEvent.click(range30Button);

    await waitFor(() => {
      expect(screen.getByText('暂无更多同股历史分析')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: '全部历史' })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: '全部历史' }));

    await waitFor(() => {
      expect(screen.queryByText('暂无更多同股历史分析')).not.toBeInTheDocument();
    });
    // 个股栏是 React.lazy 组件：历史抽屉先渲染，个股栏要等 chunk 解析完才出现，必须等它挂载。
    await waitFor(() => {
      expect(screen.getAllByRole('button', { name: /贵州茅台/ }).length).toBeGreaterThanOrEqual(1);
    });
    // 「2次」在顶部固定卡与列表里各有一份，取集合判断
    expect(screen.getAllByText(/2次/).length).toBeGreaterThanOrEqual(1);

    const historyCalls = vi.mocked(historyApi.getList).mock.calls.filter((call) => call[0]?.stockCode === '600519');
    expect(historyCalls).toHaveLength(3);
    expect(historyCalls[1][0]).toHaveProperty('startDate');
    expect(historyCalls[2][0]).not.toHaveProperty('startDate');
    // 该用例含多轮历史抽屉渲染 + lazy 个股栏挂载，是全文件最重的一个；
    // 全量并跑时会被同机其它 jsdom worker 拖慢，单独放宽超时（隔离跑远低于此）。
  }, 45_000);

  it('renders active task content in the task drawer instead of the sidebar', async () => {
    const activeTask = {
      taskId: 'task-1',
      stockCode: '600519',
      stockName: '贵州茅台',
      status: 'processing' as const,
      progress: 45,
      message: '正在抓取最新行情',
      reportType: 'detailed',
      createdAt: '2026-03-18T08:00:00Z',
    };
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.getTasks).mockResolvedValue({
      total: 1,
      pending: 0,
      processing: 1,
      tasks: [activeTask],
    });

    useStockPoolStore.setState({
      activeTasks: [activeTask],
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    // 侧栏不再内联渲染「分析任务」面板（把空间让给个股栏）
    expect(screen.queryByText('分析任务')).not.toBeInTheDocument();
    expect(screen.queryByText('正在抓取最新行情')).not.toBeInTheDocument();

    // 任务与授权信息改在「系统控制中心 → 任务面板」抽屉中查看
    await openTaskDrawer();
    expect(await screen.findByText('分析任务')).toBeInTheDocument();
    expect(screen.getByText('正在抓取最新行情')).toBeInTheDocument();
  });

  it('triggers reanalyze for the current report even if the search input has other text', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      taskId: 'task-re-1',
      status: 'pending',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    // Wait for the report to load
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    // Type something else in the search box
    const input = screen.getByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL');
    fireEvent.change(input, { target: { value: 'AAPL' } });

    // Click "Reanalyze"
    const reanalyzeButton = screen.getByRole('button', { name: '重新分析' });
    fireEvent.click(reanalyzeButton);

    // Verify that analyzeAsync is called with the report's stock code, not the search box text
    expect(analysisApi.analyzeAsync).toHaveBeenCalledWith(expect.objectContaining({
      stockCode: '600519',
      originalQuery: '600519',
      forceRefresh: true,
    }));
    expect(vi.mocked(analysisApi.analyzeAsync).mock.calls[0]?.[0]).not.toHaveProperty('reportLanguage');
  });

  it('点「四价强弱榜」的行：公共池有报告就直接渲染（不提交任务）；池里没有才提交', async () => {
    // SWR 缓存是全局的：先清掉，避免受前序用例缓存影响（本文件用例很多）
    await globalMutate(() => true, undefined, { revalidate: false });
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, items: [], page: 1, limit: 20 });
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({ total: 0, items: [] });
    // 公共池命中：别人的报告直接上屏
    poolAnalysisGetMock.mockResolvedValue({
      available: true,
      code: '003816',
      name: '中国广核',
      generatedAt: '2026-10-16T19:42:46',
      ageSeconds: 900,
      stale: false,
      source: 'warmup',
      report: historyReport,
    });
    getFourPriceRankMock.mockResolvedValue({
      targetDate: '2026-10-19',
      asOf: '2026-10-16T19:42:46',
      cohortSize: 5373,
      gainers: [
        {
          stockCode: '003816', stockName: '中国广核', anchorClose: 5.0, expectedClose: 5.2,
          expectedPct: 4.0, open: 5.0, high: 5.3, low: 4.9, close: 5.2, amplitudePct: 3.0,
          probUp: 70.0, engineTier: 'engine', targetDate: '2026-10-19',
          predictedAt: '2026-10-16T19:42:46',
        },
      ],
      losers: [],
      caliber: '每只票取最新一次写入',
    });

    // 独立 SWR provider：本文件用例很多，避免读到前序用例缓存的空榜单
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <MemoryRouter>
          <HomePage />
        </MemoryRouter>
      </SWRConfig>,
    );

    // 行是可点击的 <button>，可访问名来自行内文本（点击文本冒泡到按钮）
    const rowText = await screen.findByText('中国广核', {}, { timeout: 6000 }).catch(() => null);
    if (!rowText) {
      throw new Error(
        'RANK_PANEL_TEXT::' +
          (screen.queryByTestId('four-price-rank-panel')?.textContent || '(面板未渲染)').slice(0, 240),
      );
    }
    fireEvent.click(rowText);

    // 关键：公共池命中 → 直接渲染报告，**不提交任务、不显示"正在分析"**
    await waitFor(() => {
      expect(useStockPoolStore.getState().selectedReport?.meta.stockCode).toBe('600519');
    });
    expect(analysisApi.analyzeAsync).not.toHaveBeenCalled();
    expect(poolAnalysisGetMock).toHaveBeenCalledWith('003816');
  });

  it('个股栏里的池条目（id 为负）：点开走读池，绝不拿它去查本账户历史', async () => {
    await globalMutate(() => true, undefined, { revalidate: false });
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, items: [], page: 1, limit: 20 });
    // 本账户没有任何历史：个股栏这一条纯粹来自公共池
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({ total: 0, items: [] });
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({
      total: 1,
      items: [
        {
          id: -171,
          poolId: 171,
          stockCode: '301041',
          stockName: '金百泽',
          reportType: 'simple',
          sentimentScore: 55,
          operationAdvice: '观察',
          action: 'watch',
          actionLabel: '观察',
          analysisCount: 1,
          lastAnalysisTime: '2026-10-17T00:13:52',
          modelUsed: 'deepseek/deepseek-v4-flash',
          poolSource: 'backfill',
        },
      ],
    });
    poolAnalysisGetMock.mockResolvedValue({
      available: true,
      code: '301041',
      name: '金百泽',
      poolId: 171,
      generatedAt: '2026-10-17T00:13:52',
      ageSeconds: 60,
      stale: false,
      source: 'backfill',
      report: {
        ...historyReport,
        meta: { ...historyReport.meta, id: 0, stockCode: '301041', stockName: '金百泽' },
      },
    });

    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <MemoryRouter>
          <HomePage />
        </MemoryRouter>
      </SWRConfig>,
    );

    const rowText = await screen.findByText('金百泽', {}, { timeout: 6000 });
    expect(screen.getByTestId('stock-bar-pool-badge')).toBeTruthy();
    fireEvent.click(rowText);

    // 点池条目 = 读池（id 为负的条目不是本账户记录，`/history/{id}` 必然 404）
    await waitFor(() => expect(poolAnalysisGetMock).toHaveBeenCalledWith('301041'));
    expect(vi.mocked(historyApi.getDetail)).not.toHaveBeenCalledWith(-171);
    await waitFor(() =>
      expect(useStockPoolStore.getState().poolReport).toMatchObject({ poolId: 171 }),
    );
    expect(analysisApi.analyzeAsync).not.toHaveBeenCalled();
  });

  it('passes the selected strategy when submitting stock analysis', async () => {
    vi.mocked(agentApi.getSkills).mockResolvedValue({
      default_skill_id: 'bull_trend',
      skills: [
        { id: 'bull_trend', name: '默认多头趋势', description: '趋势分析' },
        { id: 'growth_quality', name: '成长质量', description: '成长股分析' },
      ],
    });
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({
      taskId: 'task-strategy-1',
      status: 'pending',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '策略' }));
    fireEvent.click(screen.getByRole('menuitemradio', { name: /成长质量/ }));

    const input = screen.getByPlaceholderText('输入股票代码或名称，如 600519、贵州茅台、AAPL');
    fireEvent.change(input, { target: { value: '600519' } });
    fireEvent.click(screen.getByRole('button', { name: '分析' }));

    await waitFor(() => {
      expect(analysisApi.analyzeAsync).toHaveBeenCalledWith(expect.objectContaining({
        stockCode: '600519',
        skills: ['growth_quality'],
      }));
    });
  });

  it('supports keyboard navigation in the strategy menu', async () => {
    vi.mocked(agentApi.getSkills).mockResolvedValue({
      default_skill_id: 'bull_trend',
      skills: [
        { id: 'bull_trend', name: '默认多头趋势', description: '趋势分析' },
        { id: 'growth_quality', name: '成长质量', description: '成长股分析' },
      ],
    });
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 0,
      page: 1,
      limit: 20,
      items: [],
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const trigger = await screen.findByRole('button', { name: '策略' });
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });

    const defaultOption = await screen.findByRole('menuitemradio', { name: /默认策略/ });
    await waitFor(() => {
      expect(defaultOption).toHaveFocus();
    });

    const menu = screen.getByRole('menu');
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitemradio', { name: /默认多头趋势/ })).toHaveFocus();

    fireEvent.keyDown(menu, { key: 'End' });
    expect(screen.getByRole('menuitemradio', { name: /成长质量/ })).toHaveFocus();

    fireEvent.keyDown(menu, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    });
    expect(trigger).toHaveFocus();
  });

  it('renders market review history reports with a dedicated markdown view', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [marketReviewHistoryItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(marketReviewHistoryReport);
    vi.mocked(historyApi.getMarkdown).mockResolvedValue([
      '# 大盘复盘详情',
      '',
      '## 市场情绪与赚钱效应',
      '',
      '**赚钱效应** 改善',
      '',
      '## 行业/主题轮动',
      '',
      '| 方向 | 状态 |',
      '| --- | --- |',
      '| 半导体 | 轮动增强 |',
    ].join('\n'));

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByText('大盘复盘摘要');
    expect(screen.queryByRole('heading', { name: '大盘复盘详情' })).not.toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: '市场情绪与赚钱效应' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '行业/主题轮动' })).toBeInTheDocument();
    expect(screen.getByText('赚钱效应')).toBeInTheDocument();
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '重新分析' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '追问 AI' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '重新复盘' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '历史趋势' })).toBeInTheDocument();
    expect(historyApi.getMarkdown).toHaveBeenCalledWith(marketReviewHistoryReport.meta.id);

    expect(analysisApi.analyzeAsync).not.toHaveBeenCalled();
    expect(navigateMock).not.toHaveBeenCalled();
  });

  it('点击「当前查看」置顶卡：离开大盘复盘页签回到个股中控台，且不重新拉取报告', async () => {
    vi.mocked(historyApi.getList).mockImplementation((params: { reportType?: string } = {}) => {
      if (params.reportType === 'market_review') {
        return Promise.resolve({
          total: 1,
          page: 1,
          limit: 10,
          items: [marketReviewHistoryItem],
        });
      }
      return Promise.resolve({
        total: 1,
        page: 1,
        limit: 20,
        items: [historyItem],
      });
    });
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({
      total: 1,
      items: [
        {
          id: 1,
          stockCode: '600519',
          stockName: '贵州茅台',
          sentimentScore: 82,
          operationAdvice: '买入',
          analysisCount: 1,
          lastAnalysisTime: '2026-03-18T08:00:00Z',
          reportType: 'detailed',
        },
      ],
    });
    vi.mocked(historyApi.getDetail).mockImplementation((recordId: number) => {
      if (recordId === 2) {
        return Promise.resolve(marketReviewHistoryReport);
      }
      return Promise.resolve(historyReport);
    });
    vi.mocked(historyApi.getMarkdown).mockResolvedValue([
      '# 大盘复盘详情',
      '',
      '## 市场情绪与赚钱效应',
      '',
      '**赚钱效应** 改善',
      '',
      '## 行业/主题轮动',
      '',
      '| 方向 | 状态 |',
      '| --- | --- |',
      '| 半导体 | 轮动增强 |',
    ].join('\n'));
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValue({
      status: 'accepted',
      sendNotification: true,
      message: '大盘复盘任务已提交',
      taskId: 'task-1',
    });
    vi.mocked(analysisApi.getStatus).mockResolvedValue({
      taskId: 'task-1',
      status: 'completed',
      marketReviewReport: '市场复盘报告示例文本',
    });
    vi.mocked(historyApi.getMarkdown).mockResolvedValue([
      '# 大盘复盘详情',
      '',
      '## 市场情绪与赚钱效应',
      '',
      '**赚钱效应** 改善',
    ].join('\n'));

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    fireEvent.click(screen.getByRole('button', { name: '大盘复盘' }));

    await waitFor(() => {
      expect(screen.getByText('大盘复盘已完成')).toBeInTheDocument();
      expect(screen.getByText('市场复盘报告示例文本')).toBeInTheDocument();
    });

    // 大盘复盘完成会触发个股栏刷新，此刻列表处于加载态且页签暂未渲染，需等待回填。
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    // 当前选中的个股会固定显示在个股栏顶部置顶卡（「当前查看」）。
    const pinnedSlot = await screen.findByTestId('stock-bar-pinned-slot');
    const detailCallsBefore = vi.mocked(historyApi.getDetail).mock.calls.length;
    fireEvent.click(within(pinnedSlot).getByText('贵州茅台'));

    // 点击置顶卡 = 一键回到中控台：大盘复盘页签卸载，已加载的个股报告重新可见；
    // 不重新请求报告详情（与"重新点一次搜索/个股栏"相比省掉一次加载与闪烁）。
    await waitFor(() => {
      expect(screen.queryByText('市场复盘报告示例文本')).not.toBeInTheDocument();
    });
    expect(await screen.findByTestId('console-current-stock')).toHaveTextContent('贵州茅台');
    expect(vi.mocked(historyApi.getDetail).mock.calls.length).toBe(detailCallsBefore);
  });
  it('enables native notifications when the browser grants permission', async () => {
    vi.mocked(requestNotificationPermission).mockResolvedValue(true);
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '开启推送通知' }));

    await waitFor(() => expect(useUIStore.getState().notificationsEnabled).toBe(true));
    expect(useStockPoolStore.getState().notify).toBe(true);
    expect(requestNotificationPermission).toHaveBeenCalled();
    expect(sendNotification).toHaveBeenCalledWith('推送已开启', expect.stringContaining('提醒'));
  });

  it('keeps notifications disabled when permission is denied', async () => {
    vi.mocked(requestNotificationPermission).mockResolvedValue(false);
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '开启推送通知' }));

    await waitFor(() => expect(requestNotificationPermission).toHaveBeenCalled());
    expect(useUIStore.getState().notificationsEnabled).toBe(false);
    expect(useStockPoolStore.getState().notify).toBe(false);
    expect(sendNotification).not.toHaveBeenCalled();
  });

  it('disables notifications without requesting permission again', async () => {
    useUIStore.getState().setNotificationsEnabled(true);
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '关闭推送通知' }));

    await waitFor(() => expect(useUIStore.getState().notificationsEnabled).toBe(false));
    expect(useStockPoolStore.getState().notify).toBe(false);
    expect(requestNotificationPermission).not.toHaveBeenCalled();
  });

  it('opens and closes the mobile history drawer', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '历史记录' }));
    expect(document.body.style.overflow).toBe('hidden');
    expect(document.querySelector('.page-drawer-overlay')).not.toBeNull();

    const overlay = document.querySelector('.page-drawer-overlay');
    fireEvent.click(overlay as Element);
    await waitFor(() => expect(document.body.style.overflow).toBe(''));
    expect(document.querySelector('.page-drawer-overlay')).toBeNull();
  });

  it('surfaces a failed market review through the error alert', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValue({
      status: 'accepted',
      sendNotification: true,
      message: '大盘复盘任务已提交',
      taskId: 'task-1',
    });
    vi.mocked(analysisApi.getStatus).mockResolvedValue({
      taskId: 'task-1',
      status: 'failed',
      error: 'model exploded',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '大盘复盘' }));
    expect(await screen.findByText('model exploded')).toBeInTheDocument();
    expect(analysisApi.getStatus).toHaveBeenCalledWith('task-1');
  });

  it('unlocks a stuck market review lock with the force-release button', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });
    vi.mocked(analysisApi.triggerMarketReview).mockRejectedValue({ response: { status: 409 } });
    vi.mocked(analysisApi.forceReleaseMarketReviewLock).mockResolvedValue({
      status: 'released',
      wasLocked: true,
      message: '锁已成功释放',
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '大盘复盘' }));
    expect(await screen.findByText('大盘复盘正在执行中')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '强制解锁' }));
    await waitFor(() => expect(analysisApi.forceReleaseMarketReviewLock).toHaveBeenCalled());
    expect(await screen.findByText('锁已解除')).toBeInTheDocument();
    expect(screen.queryByText('大盘复盘正在执行中')).not.toBeInTheDocument();
  });

  it('cancels an active task from the task panel', async () => {
    const activeTask = {
      taskId: 'task-1',
      stockCode: '600519',
      stockName: '贵州茅台',
      status: 'processing' as const,
      progress: 45,
      message: '正在抓取最新行情',
      reportType: 'detailed',
      createdAt: '2026-03-18T08:00:00Z',
    };
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });
    vi.mocked(analysisApi.getTasks).mockResolvedValue({
      total: 1,
      pending: 0,
      processing: 1,
      tasks: [activeTask],
    });
    vi.mocked(analysisApi.cancelTask).mockResolvedValue({ taskId: 'task-1', status: 'cancelled', message: '已取消' });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await openTaskDrawer();
    fireEvent.click(await screen.findByRole('button', { name: '终止任务' }));
    await waitFor(() => expect(analysisApi.cancelTask).toHaveBeenCalledWith('task-1'));
  });

  it('shows and clears the error when cancelling a task fails', async () => {
    vi.useFakeTimers();
    try {
      const activeTask = {
        taskId: 'task-1',
        stockCode: '600519',
        stockName: '贵州茅台',
        status: 'processing' as const,
        progress: 10,
        message: '进行中',
        reportType: 'detailed',
        createdAt: '2026-03-18T08:00:00Z',
      };
      vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });
      vi.mocked(analysisApi.getTasks).mockResolvedValue({
        total: 1,
        pending: 0,
        processing: 1,
        tasks: [activeTask],
      });
      vi.mocked(analysisApi.cancelTask).mockRejectedValue(new Error('cancel rejected'));

      render(
        <MemoryRouter>
          <HomePage />
        </MemoryRouter>,
      );

      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      // 任务入口已移到抽屉：先让天气模块展开，再点开「任务面板」。
      await act(async () => {
        fireEvent.scroll(screen.getByTestId('home-dashboard-scroll'), { target: { scrollTop: 0 } });
      });
      fireEvent.click(screen.getAllByRole('button', { name: /任务面板/ })[0]);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      fireEvent.click(screen.getByRole('button', { name: '终止任务' }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(analysisApi.cancelTask).toHaveBeenCalledWith('task-1');
      expect(screen.getByText('cancel rejected')).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000);
      });
      expect(screen.queryByText('cancel rejected')).not.toBeInTheDocument();
    } finally {
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });

  it('个股栏常驻显示：页眉不再提供显隐开关', async () => {
    window.localStorage.removeItem('dsa_stock_bar_visible_v3');
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('home-stock-sidebar')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '隐藏个股栏' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '显示个股栏' })).not.toBeInTheDocument();
    expect(screen.queryByText(/个股栏已隐藏/)).not.toBeInTheDocument();
  });

  it('旧的隐藏状态残留不再生效：个股栏不提供恢复条', async () => {
    window.localStorage.setItem('dsa_stock_bar_visible_v3', 'false');
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('home-stock-sidebar')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /个股栏 · 点击恢复/ })).not.toBeInTheDocument();
  });

  it('开盘前研判固定隐藏后可通过恢复条一键找回', async () => {
    window.localStorage.setItem('dsa_pre_market_vis_mode', 'pinned-closed');
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    // 收起时面板保持挂载（CSS 折叠），置顶恢复条出现
    expect(await screen.findByRole('button', { name: /开盘前研判 · 点击恢复/ })).toBeInTheDocument();
    expect(screen.getByTestId('module-collapse-pre-market')).toHaveAttribute('data-visible', 'false');

    fireEvent.click(screen.getByRole('button', { name: /开盘前研判 · 点击恢复/ }));
    // 恢复后回到智能跟随并展开，恢复条消失
    expect(screen.getByTestId('module-collapse-pre-market')).toHaveAttribute('data-visible', 'true');
    expect(screen.queryByRole('button', { name: /开盘前研判 · 点击恢复/ })).not.toBeInTheDocument();
  });

  it('T+0盯盘固定隐藏后，滚动到子页面顶部自动展开', async () => {
    // 2026-10-16：默认 TAB 改为「四价强弱榜」，T+0 矩阵默认不再渲染（模块受 TAB 门控）。
    // "pinned-closed → 滚回顶部自动展开"是显隐 Hook 的行为，与当前停在哪个 TAB 无关：
    // 先验证恢复条出现、滚到顶部后自行消失（无需点击），最后切到 T+0 TAB 确认模块已展开。
    window.localStorage.setItem('dsa_t0_vis_mode', 'pinned-closed');
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const dashboard = screen.getByTestId('home-dashboard-scroll');
    expect(await screen.findByRole('button', { name: /T\+0 矩阵 · 点击恢复/ })).toBeInTheDocument();
    expect(screen.getByTestId('module-collapse-t0')).toHaveAttribute('data-visible', 'false');

    // 停留在内容区（非顶部）：保持收起
    fireEvent.scroll(dashboard, { target: { scrollTop: 800 } });
    expect(screen.getByTestId('module-collapse-t0')).toHaveAttribute('data-visible', 'false');

    // 滚动回子页面顶部：自动展开，恢复条消失，无需点击
    fireEvent.scroll(dashboard, { target: { scrollTop: 0 } });
    expect(screen.queryByRole('button', { name: /T\+0 矩阵 · 点击恢复/ })).not.toBeInTheDocument();

    // 切到「T+0盯盘」TAB：模块按已自动展开的显隐状态渲染（TAB 门控不吞掉这次展开）
    fireEvent.click(screen.getByRole('tab', { name: /T\+0盯盘/ }));
    await waitFor(() => {
      expect(screen.getByTestId('module-collapse-t0')).toHaveAttribute('data-visible', 'true');
    });
  });

  it('开盘前研判（智能跟随）常驻页面滚动流，不随滚动收缩', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    // 「开盘前研判」已退出 TAB 条，改由系统控制中心（中枢下方独立操作行）里的入口进入，
    // 该行只渲染一份，不随天气模块显隐，因此这里用唯一性断言守住「不重复渲染」。
    fireEvent.click(screen.getByTestId('system-control-pre-market-entry'));
    const dashboard = screen.getByTestId('home-dashboard-scroll');
    expect(await screen.findByTestId('pre-market-panel')).toBeInTheDocument();

    // 常驻滚动流：任意滚动都不会收缩模块，确保能完整浏览模块内容
    fireEvent.scroll(dashboard, { target: { scrollTop: 600 } });
    expect(screen.getByTestId('module-collapse-pre-market')).toHaveAttribute('data-visible', 'true');
    expect(screen.getByTestId('pre-market-panel')).toBeInTheDocument();
  });

  it('天气预测不因滚动折叠：TAB 条上方高度恒定，避免吸顶条跳变与锚定振荡', async () => {
    // 2026-10-08 真机复现：天气一旦"滚过阈值就折叠"，吸顶 TAB 条会从"未吸顶"被顶成"吸顶"
    // （反向滚动再弹回），而滚动锚定会把 scrollTop 的补偿值喂回阈值判断形成自激振荡
    // （实测 scrollTop 在 112↔177 来回、天气高度 110↔176 反复动画）。
    // 所以天气只保留 useSmartVisibility 的显隐语义，不再做随滚动的折叠。
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const dashboard = screen.getByTestId('home-dashboard-scroll');
    const weather = await screen.findByTestId('module-collapse-weather');

    // 滚动到顶部：收起态的天气模块自动展开
    fireEvent.scroll(dashboard, { target: { scrollTop: 0 } });
    expect(weather).toHaveAttribute('data-visible', 'true');

    // 向下滚动：保持展开（不折叠），TAB 条上方的布局高度不随滚动变化
    fireEvent.scroll(dashboard, { target: { scrollTop: 400 } });
    expect(weather).toHaveAttribute('data-visible', 'true');

    fireEvent.scroll(dashboard, { target: { scrollTop: 0 } });
    expect(weather).toHaveAttribute('data-visible', 'true');
  });

  it('天气预测锁定显示时无视滚动，不随滚动隐藏', async () => {
    window.localStorage.setItem('dsa_weather_vis_mode', 'pinned-open');
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const dashboard = screen.getByTestId('home-dashboard-scroll');
    const weather = await screen.findByTestId('module-collapse-weather');

    fireEvent.scroll(dashboard, { target: { scrollTop: 400 } });
    expect(weather).toHaveAttribute('data-visible', 'true');
  });

  it('默认页签 aria-controls 指向真实 tabpanel 面板', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const tab = await screen.findByRole('tab', { name: /四价强弱榜/ });
    const panelId = tab.getAttribute('aria-controls');
    expect(panelId).toBe('console-tabpanel-four-price-rank');
    const panel = document.getElementById(panelId as string);
    expect(panel).not.toBeNull();
    expect(panel).toHaveAttribute('role', 'tabpanel');
    expect(panel).toHaveAttribute('aria-labelledby', 'console-tabpanel-tab-four-price-rank');
  });

  it('点「任务预警」概览卡直接打开任务抽屉，而不是落到不存在的 tasks 模块', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByTestId('console-tab-bar');
    fireEvent.click(screen.getByTestId('home-overview-card-tasks'));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    // 页签条不应进入无选中状态
    expect(document.querySelectorAll('[data-testid="console-tab-bar"] [aria-selected="true"]').length).toBe(1);
  });

  it('从概览卡进入隐藏模块时显示上下文标签，并可一键返回默认页签', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByTestId('console-tab-bar');
    fireEvent.click(screen.getByTestId('home-overview-card-review'));
    const chip = await screen.findByTestId('console-tab-context');
    expect(chip).toHaveTextContent('当前：大盘复盘');

    fireEvent.click(screen.getByTestId('console-tab-context-back'));
    await waitFor(() => {
      expect(screen.queryByTestId('console-tab-context')).not.toBeInTheDocument();
    });
    expect(screen.getByRole('tab', { name: /四价强弱榜/ })).toHaveAttribute('aria-selected', 'true');
  });

  it('中控台 TAB 卡片条吸顶固定，便于长页面随时切换模块', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const wrapper = (await screen.findByTestId('console-tab-bar')).parentElement as HTMLElement;
    expect(wrapper.className).toContain('sticky');
    expect(wrapper.className).toContain('top-0');
    // 不透明底色 + 模糊：避免下方卡片从半透明 TAB 卡背后透出
    expect(wrapper.className).toContain('bg-background/95');
    expect(wrapper.className).toContain('backdrop-blur-sm');
  });

  it('TAB 条是主滚动区的直接子元素（包含块须覆盖整段内容，否则短内容 TAB 下不吸顶）', async () => {
    // 2026-10-08 真机复现：TAB 条与各 TAB 模块同处一个 div 时，该 div 的高度取决于当前
    // TAB 模块内容——切到「庄名单」等短内容 TAB 时整个 div 仅约 560px，一滚过就把 TAB 条
    // 推出 sticky 包含块、看着像"吸顶失效"。修法是把 TAB 条提为主滚动区的直接子元素。
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const wrapper = (await screen.findByTestId('console-tab-bar')).parentElement as HTMLElement;
    expect(wrapper.parentElement).toBe(screen.getByTestId('home-dashboard-scroll'));
  });

  it('快速恢复条吸顶位置避让 TAB 条，两条不互相遮挡', async () => {
    window.localStorage.setItem('dsa_pre_market_vis_mode', 'pinned-closed');
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const recoverButton = await screen.findByRole('button', { name: /开盘前研判 · 点击恢复/ });
    const bar = recoverButton.closest('div.sticky') as HTMLElement;
    // 吸顶偏移不再写死 50px/52px 魔法数字：HomeConsoleToolbar 用 ResizeObserver 测量 TAB 条真实高度
    // 写入 style.top。jsdom 无布局（测得 0）→ 走 48px 兜底；真实浏览器会同步为实测高度，
    // 因此 44px 热区 / 字号变化撑高 TAB 条时恢复条也不会再与 TAB 条重叠。
    expect(bar.style.top).toBe('48px');
    expect(bar.className).not.toContain('top-[50px]');
    expect(bar.className).not.toContain('md:top-[52px]');
  });

  it('快速恢复条在 TAB 条之后、模块内容之前（放页面最后就只会在滚到底时才看得见）', async () => {
    window.localStorage.setItem('dsa_pre_market_vis_mode', 'pinned-closed');
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const recoverButton = await screen.findByRole('button', { name: /开盘前研判 · 点击恢复/ });
    const bar = recoverButton.closest('div.sticky') as HTMLElement;
    const tabBarWrapper = (await screen.findByTestId('console-tab-bar')).parentElement as HTMLElement;
    const overview = await screen.findByTestId('home-overview-cards');
    const scroll = screen.getByTestId('home-dashboard-scroll');

    // 与 TAB 条同处主滚动区（sticky 的包含块要覆盖整段内容）
    expect(bar.parentElement).toBe(scroll);
    expect(tabBarWrapper.parentElement).toBe(scroll);
    // DOM 顺序：概览条 → TAB 条 → 恢复条。
    // 概览条（预测速览 / 自选池 / 今日信号 / 任务预警）已并入大屏顶部区，
    // 排在 TAB 条之前，不再作为 TAB 条下方的一整行内容。
    expect(overview.compareDocumentPosition(tabBarWrapper) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(tabBarWrapper.compareDocumentPosition(bar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('用户点击个股导航后，滚动定位至控制台页眉并消费滚动请求', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const scrollContainer = screen.getByTestId('home-dashboard-scroll');
    const scrollToSpy = vi.fn();
    scrollContainer.scrollTo = scrollToSpy;

    await act(async () => {
      useStockPoolStore.getState().markConsoleNav();
    });

    await waitFor(() => {
      expect(scrollToSpy).toHaveBeenCalled();
    });
    const options = scrollToSpy.mock.calls[0][0] as ScrollToOptions;
    expect(options.behavior).toBe('smooth');
    // 滚动请求被消费，避免重复滚动
    expect(useStockPoolStore.getState().consoleNavSeq).toBe(0);
  });

  // 模拟盘 / 量化雷达 / T+0 矩阵这些模块的大表格是异步长高的：只在导航瞬间滚一次，
  // 之后被上面长高的内容顶下去，就会表现成"点了个股，中控台跑到下面去了"。
  const stubConsoleScrollGeometry = () => {
    const scrollContainer = screen.getByTestId('home-dashboard-scroll');
    const consoleSection = screen.getByTestId('console-section');
    const rect = (top: number, height: number) => ({
      top, bottom: top + height, height, left: 0, right: 800, width: 800, x: 0, y: top, toJSON: () => ({}),
    }) as DOMRect;
    Object.defineProperty(scrollContainer, 'getBoundingClientRect', { configurable: true, value: () => rect(0, 600) });

    const state = { scrollTop: 0, consoleAbsoluteTop: 2000 };
    Object.defineProperty(scrollContainer, 'scrollTop', {
      configurable: true,
      get: () => state.scrollTop,
      set: (value: number) => { state.scrollTop = value; },
    });
    // 视口内位置 = 文档内位置 − 已滚动量（跟真实布局一致，否则会把 scrollTop 重复计入）
    Object.defineProperty(consoleSection, 'getBoundingClientRect', {
      configurable: true,
      value: () => rect(state.consoleAbsoluteTop - state.scrollTop, 400),
    });

    const scrollToSpy = vi.fn((options: ScrollToOptions) => {
      if (typeof options.top === 'number') state.scrollTop = options.top;
    });
    scrollContainer.scrollTo = scrollToSpy as unknown as typeof scrollContainer.scrollTo;
    return { state, scrollToSpy };
  };

  it('进入中控台后上方模块继续长高：窗口内自动纠偏，控制台不会被顶到下面去', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 1, page: 1, limit: 20, items: [historyItem] });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const { state, scrollToSpy } = stubConsoleScrollGeometry();

    await act(async () => {
      useStockPoolStore.getState().markConsoleNav();
    });

    await waitFor(() => expect(scrollToSpy).toHaveBeenCalled());
    const firstOptions = scrollToSpy.mock.calls[0][0] as ScrollToOptions;
    expect(firstOptions.behavior).toBe('smooth');

    // 上方模块又长高 400px（表格铺开）→ 控制台被顶下去，纠偏应把它拉回顶部
    state.consoleAbsoluteTop = 2400;
    await waitFor(
      () => {
        const autoCall = scrollToSpy.mock.calls.find(
          (call) => (call[0] as ScrollToOptions).behavior === 'auto',
        );
        expect(autoCall).toBeTruthy();
        expect((autoCall?.[0] as ScrollToOptions).top).toBeCloseTo(2400 - 8, 0);
      },
      { timeout: 2500 },
    );
  });

  it('纠偏期间用户自己一动就停手（不与用户抢滚动位置）', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 1, page: 1, limit: 20, items: [historyItem] });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const { state, scrollToSpy } = stubConsoleScrollGeometry();

    await act(async () => {
      useStockPoolStore.getState().markConsoleNav();
    });
    await waitFor(() => expect(scrollToSpy).toHaveBeenCalled());
    const callsAfterFirst = scrollToSpy.mock.calls.length;

    act(() => {
      window.dispatchEvent(new Event('wheel'));
    });
    state.consoleAbsoluteTop = 3000; // 内容继续长高，但用户已经在自己滚了

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 800));
    });

    expect(
      scrollToSpy.mock.calls.filter((call) => (call[0] as ScrollToOptions).behavior === 'auto'),
    ).toHaveLength(0);
    expect(scrollToSpy.mock.calls.length).toBe(callsAfterFirst);
  });

  it('后台自动加载报告时不触发控制台滚动定位', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const scrollContainer = screen.getByTestId('home-dashboard-scroll');
    const scrollToSpy = vi.fn();
    scrollContainer.scrollTo = scrollToSpy;

    // 等待若干轮 effect/rAF，确认无用户导航请求时不发生滚动
    await new Promise((resolve) => window.setTimeout(resolve, 80));
    expect(scrollToSpy).not.toHaveBeenCalled();
    expect(useStockPoolStore.getState().consoleNavSeq).toBe(0);
  });

  it('切换中控台 TAB：替换显示模块，并滚回 TAB 条那一行（不按模块内部锚点定位）', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const scrollContainer = screen.getByTestId('home-dashboard-scroll');
    const anchor = screen.getByTestId('console-tabbar-top');
    // jsdom 的 getBoundingClientRect 恒为 0，这里给定可区分的矩形，验证滚动的确是「TAB 条那一行」的偏移
    const rect = (top: number) =>
      ({ top, left: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: top, toJSON: () => ({}) }) as DOMRect;
    scrollContainer.getBoundingClientRect = () => rect(100);
    anchor.getBoundingClientRect = () => rect(460);
    scrollContainer.scrollTop = 120;

    const scrollToSpy = vi.fn();
    scrollContainer.scrollTo = scrollToSpy;

    fireEvent.click(screen.getByRole('tab', { name: /选股成果/ }));

    // 460 - 100 + 120 = 480：滚到 TAB 条那一行
    await waitFor(() => {
      expect(scrollToSpy).toHaveBeenCalledWith({ top: 480, behavior: 'smooth' });
    });
    // 模块是替换显示的：点过的 TAB 变为选中态
    expect(screen.getByRole('tab', { name: /选股成果/ })).toHaveAttribute('aria-selected', 'true');
  });

  it('中控台「行业势力图」TAB：切换后嵌入独立势力图模块', async () => {
    vi.mocked(industryHeatmapApi.get).mockResolvedValue({
      success: true,
      data: {
        tradeDate: '2026-10-08',
        generatedAt: '2026-10-08T09:00:00Z',
        minMembers: 3,
        universeSize: 5112,
        matchedCount: 4788,
        unmatchedCount: 324,
        industryTotal: 83,
        totalAmountYi: 18200.5,
        stats: {
          industryCount: 1,
          upIndustries: 1,
          downIndustries: 0,
          flatIndustries: 0,
          avgChangePct: 1.25,
          medianChangePct: 1.25,
        },
        industries: [
          {
            name: '货币金融服务',
            changePct: 1.25,
            memberCount: 42,
            upCount: 30,
            downCount: 10,
            flatCount: 2,
            amountYi: 512.3,
            leader: null,
            laggard: null,
          },
        ],
      },
    });
    vi.mocked(industryFlowApi.get).mockResolvedValue({
      success: true,
      data: {
        tradeDate: '2026-10-08',
        generatedAt: '2026-10-08T09:00:00Z',
        period: '1d',
        periodDays: 1,
        minMembers: 3,
        levelScheme: '申万',
        source: 'akshare:sw_index_first_info',
        method: 'amount_x_change_pct',
        methodNote: '资金动能 = 成交额 × 涨跌幅（推导值，非逐笔主力资金）',
        market: { netFlowYi: 1, inflowYi: 2, outflowYi: 1, totalAmountYi: 18200.5, avgChangePct: 0.2 },
        flows: [],
        flowCoverage: 0,
        shownInflowYi: 0,
        universeSize: 5112,
        matchedCount: 42,
        unmatchedCount: 12,
        totalAmountYi: 18200.5,
        stats: {
          industryCount: 1,
          subIndustryCount: 1,
          upIndustries: 1,
          downIndustries: 0,
          flatIndustries: 0,
          avgChangePct: 1.25,
          medianChangePct: 1.25,
        },
        industries: [
          {
            code: '801780.SI',
            name: '银行',
            changePct: 1.25,
            amountYi: 512.3,
            memberCount: 42,
            memberTotal: 42,
            upCount: 30,
            downCount: 10,
            flatCount: 2,
            leader: null,
            laggard: null,
            netFlowYi: 6.4,
            flowStrength: 1,
            netFlowRatio: 0.0125,
            breadth: 0.75,
            children: [
              {
                code: '801782.SI',
                name: '国有大型银行',
                changePct: 1.1,
                amountYi: 300,
                memberCount: 6,
                memberTotal: 6,
                upCount: 5,
                downCount: 1,
                flatCount: 0,
                leader: null,
                laggard: null,
                netFlowYi: 3.3,
                flowStrength: 0.5,
                netFlowRatio: 0.011,
                breadth: 0.83,
                children: [],
              },
            ],
          },
        ],
      },
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByTestId('console-tab-bar');

    // 未选中该 TAB 时不渲染独立模块。
    expect(screen.queryByTestId('industry-force-map-frame')).not.toBeInTheDocument();
    expect(industryFlowApi.get).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('tab', { name: /行业势力图/ }));

    expect(await screen.findByTestId('industry-force-map-frame')).toBeInTheDocument();
    expect(industryFlowApi.get).not.toHaveBeenCalled();
  });

  it('中控台 TAB 条不再显示与「开盘前研判」重复的 板块方向 / 庄名单 / 大盘复盘 按钮', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByTestId('console-tab-bar');

    // 已下线的重复 TAB：不得再出现（内容已在「开盘前研判」内）
    expect(screen.queryByRole('tab', { name: /^板块方向$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: /^庄名单$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: /^大盘复盘$/ })).not.toBeInTheDocument();

    // 2026-10-16：「开盘前研判」退出 TAB 条；2026-10-27 系统控制中心整体移出天气区
    expect(screen.queryByRole('tab', { name: /开盘前研判/ })).not.toBeInTheDocument();
    const entry = screen.getAllByTestId('system-control-pre-market-entry')[0];
    expect(entry).toBeInTheDocument();
    // 入口挂在中枢下方的独立操作行，且排在「运行配置」之前
    expect(screen.getByTestId('home-system-control-strip').contains(entry)).toBe(true);
    expect(screen.getByTestId('module-collapse-weather').contains(entry)).toBe(false);
    const runConfig = screen.getAllByRole('button', { name: '运行配置' })[0];
    expect(entry.compareDocumentPosition(runConfig) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    // 大盘复盘同样收进系统控制中心操作组：与「开盘前研判」同排、排在「运行配置」之前，
    // 不再作为独立报告块挂在 TAB 面板下方。
    const reviewEntry = screen.getAllByTestId('system-control-market-review-entry')[0];
    expect(reviewEntry).toBeInTheDocument();
    expect(screen.getByTestId('home-system-control-strip').contains(reviewEntry)).toBe(true);
    expect(
      reviewEntry.compareDocumentPosition(runConfig) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // 保留的 TAB 仍在
    for (const name of [/行业势力图/, /选股成果/, /T\+0盯盘/, /量化雷达/]) {
      expect(screen.getByRole('tab', { name })).toBeInTheDocument();
    }
  });

  it('定位 T+0 盯盘矩阵：先切到「T+0盯盘」TAB，再滚动定位（否则模块未渲染、定位会失效）', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    const scrollContainer = await screen.findByTestId('home-dashboard-scroll');
    const scrollToSpy = vi.fn();
    scrollContainer.scrollTo = scrollToSpy;

    // 默认已停在「四价强弱榜」（2026-10-16 起）；为复现"矩阵未渲染"的前提，
    // 先经天气行的常驻入口切到「开盘前研判」，再由 markT0Nav 触发切回 T+0 + 定位。
    expect(screen.getByRole('tab', { name: /四价强弱榜/ })).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getAllByTestId('system-control-pre-market-entry')[0]);
    await waitFor(() => {
      expect(screen.getByTestId('module-collapse-pre-market')).toHaveAttribute('data-visible', 'true');
    });

    await act(async () => {
      useStockPoolStore.getState().markT0Nav();
    });

    // ① 先切 TAB
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: /T\+0盯盘/ })).toHaveAttribute('aria-selected', 'true');
    });
    // ② 再定位（锚点在模块渲染后才存在，这正是旧实现静默失效的地方）
    await waitFor(() => {
      expect(scrollToSpy).toHaveBeenCalled();
    });
  });

  it('中控台顶部标识正在浏览的个股，并渲染同名浅水印', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const badge = screen.getByTestId('console-current-stock');
    expect(badge).toHaveTextContent('正在浏览');
    expect(badge).toHaveTextContent('贵州茅台');
    expect(badge).toHaveTextContent('600519');
    // title 已迁移为 Tooltip 组件：改为悬停后断言主题化气泡
    expect(badge).not.toHaveAttribute('title');
    fireEvent.mouseOver(badge);
    expect(await screen.findByRole('tooltip')).toHaveTextContent('正在浏览：贵州茅台 600519');

    const watermark = screen.getByTestId('console-stock-watermark');
    expect(watermark).toHaveTextContent('贵州茅台 600519');
    // 默认带「甲乙分析」文字前缀（可在设置里自定义或关闭）
    expect(screen.getAllByTestId('console-stock-watermark-item')[0].textContent).toBe('甲乙分析 贵州茅台 600519');
    // 水印只做视觉标识：不进无障碍树、不拦截交互
    expect(watermark).toHaveAttribute('aria-hidden', 'true');
    expect(watermark.className).toContain('pointer-events-none');
    expect(watermark.className).toContain('select-none');
    // 顶层浮层：盖在中控台内容之上（z-40），父级 isolate 把层级锁在中控台内部
    expect(watermark.className).toContain('z-40');
    expect(watermark.className).not.toContain('-z-10');
    expect(watermark.parentElement?.className).toContain('isolate');
    // 桌面端、窄屏与移动端都要显示（不能是 hidden lg:flex 那种只在桌面端可见）
    expect(watermark.classList.contains('hidden')).toBe(false);
    expect(watermark.classList.contains('flex')).toBe(true);
    // 字号带 length: 类型提示，否则 Tailwind 会把文本颜色变量类误判为颜色
    expect(screen.getAllByTestId('console-stock-watermark-item')[0].className).toContain(
      'lg:text-[length:var(--console-wm-size)]',
    );
    // 默认铺满整块中控台：绝对定位覆盖整个区域 + 复制多份
    expect(watermark.className).toContain('absolute');
    expect(watermark.className).toContain('inset-0');
    expect(watermark).toHaveAttribute('data-repeat', 'true');
    expect(screen.getAllByTestId('console-stock-watermark-item').length).toBeGreaterThan(1);
  });

  it('多股盯盘与跟随交易都内嵌为 TAB 页签，不再跳转大模块页面', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const tabs = await screen.findAllByRole('tab');
    // 窄屏会把文案换成 emoji + 缩写（如「👁盯盘」），完整名称由 aria-label 承载
    const labels = tabs.map((tab) => tab.getAttribute('aria-label') ?? '');
    expect(labels).toContain('多股盯盘');
    expect(labels).toContain('跟随交易');
    expect(labels).not.toContain('多股同屏盯盘');
    expect(labels).not.toContain('T+0预测');
    expect(labels).not.toContain('模拟-跟随交易');
    // 「多股同屏」不再作为 TAB 条右侧按钮出现；「跟随交易」也不再是右侧常驻入口
    expect(screen.queryByRole('button', { name: '多股同屏' })).toBeNull();

    // 点开页签后在中控台内嵌多股 Kronos 盯盘面板，而不是跳转 /sim
    fireEvent.click(screen.getByRole('tab', { name: '多股盯盘' }));
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: '多股盯盘' })).toHaveAttribute(
        'aria-selected',
        'true',
      );
    });
    expect(await screen.findByTestId('multi-stock-monitor-panel')).toBeTruthy();
    expect(navigateMock).not.toHaveBeenCalledWith('/sim?tab=monitor');

    // 「跟随交易」直接在当前 TAB 条内嵌展示，样式与四价强弱榜一致
    fireEvent.click(screen.getByRole('tab', { name: '跟随交易' }));
    expect(await screen.findByTestId('console-follow-panel')).toBeTruthy();
    expect(navigateMock).not.toHaveBeenCalledWith('/sim?tab=follow');
  });

  it('中控台标题优先显示实时行情，不被报告快照价覆盖', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue({
      ...historyReport,
      meta: {
        ...historyReport.meta,
        currentPrice: 31.66,
        changePct: -5.55,
      },
    });
    realtimeQuoteMock.mockReturnValue({
      quote: {
        stockCode: '600519',
        price: 32.05,
        changePct: -4.39,
        isTrading: true,
        updatedAt: '2026-10-20T13:22:29+08:00',
      },
      isLoading: false,
      error: null,
      refresh: vi.fn(),
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });
    expect(realtimeQuoteMock).toHaveBeenCalledWith('600519', expect.objectContaining({ focus: true }));
    expect(await screen.findByTestId('market-force-current-price')).toHaveTextContent('32.05');
    expect(screen.getByTestId('market-force-current-change')).toHaveTextContent('-4.39%');
  });

  it('中控台水印跟随设置：可关闭、可只在中间显示一处', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    useUIStore.getState().setConsoleWatermark({ repeat: false });
    const first = render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const single = screen.getByTestId('console-stock-watermark');
    expect(single).toHaveAttribute('data-repeat', 'false');
    expect(screen.getAllByTestId('console-stock-watermark-item')).toHaveLength(1);

    // 设置里关掉水印后，顶部「正在浏览」标识仍在，但水印层不再渲染
    act(() => {
      useUIStore.getState().setConsoleWatermark({ enabled: false });
    });
    expect(screen.queryByTestId('console-stock-watermark')).not.toBeInTheDocument();
    expect(screen.getByTestId('console-current-stock')).toBeInTheDocument();

    first.unmount();
    useUIStore.getState().resetConsoleWatermark();
  });

  it('中控台水印的文字前缀可自定义、可单独关闭', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    useUIStore.getState().setConsoleWatermark({ prefix: '自选股' });
    const view = render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    expect(screen.getAllByTestId('console-stock-watermark-item')[0].textContent).toBe('自选股 贵州茅台 600519');

    // 关掉前缀后只剩个股名，文案本身仍保留在设置里
    act(() => {
      useUIStore.getState().setConsoleWatermark({ prefixEnabled: false });
    });
    expect(screen.getAllByTestId('console-stock-watermark-item')[0].textContent).toBe('贵州茅台 600519');
    expect(useUIStore.getState().consoleWatermark.prefix).toBe('自选股');

    view.unmount();
    useUIStore.getState().resetConsoleWatermark();
  });

  it('中控台水印的密度 / 不规则分布 / 大小错落即时生效且不丢条目', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    useUIStore.getState().setConsoleWatermark({
      density: 3,
      gapX: 60,
      gapY: 60,
      irregular: true,
      sizeJitter: true,
    });
    const view = render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const layer = screen.getByTestId('console-stock-watermark');
    expect(layer).toHaveAttribute('data-density', '3');
    expect(layer).toHaveAttribute('data-irregular', 'true');
    expect(layer).toHaveAttribute('data-size-jitter', 'true');
    expect(layer.style.gap).toBe('60px 60px');

    // 3 列 × 4 行 = 12 份，数量与密度严格对应，既不重复也不遗漏
    const items = screen.getAllByTestId('console-stock-watermark-item');
    expect(items).toHaveLength(12);
    // 每份宽度按 3 列均分并扣掉间距占位
    expect(items[0].style.flexBasis).toContain('33.33');
    // grid 布局下不能再给单项设 maxWidth，否则长名称（前缀 + 个股名 + 代号）会被裁掉尾部
    expect(items[0].style.maxWidth).toBe('');
    // 不规则 + 大小错落：确定性散列让每份的位移/缩放各不相同
    const transforms = items.map((item) => item.style.transform);
    expect(new Set(transforms).size).toBeGreaterThan(1);
    expect(transforms.every((value) => value.includes('rotate'))).toBe(true);
    expect(transforms.some((value) => value.includes('scale'))).toBe(true);

    // 关掉两个效果后回到规则网格，仍保留 12 份
    act(() => {
      useUIStore.getState().setConsoleWatermark({ irregular: false, sizeJitter: false });
    });
    expect(screen.getAllByTestId('console-stock-watermark-item')).toHaveLength(12);
    expect(
      screen.getAllByTestId('console-stock-watermark-item').every((item) => item.style.transform === ''),
    ).toBe(true);

    view.unmount();
    useUIStore.getState().resetConsoleWatermark();
  });

  it('极限参数组合下水印仍完整渲染，且样式不含 NaN / undefined', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    useUIStore.getState().setConsoleWatermark({
      density: 5,
      gapX: 0,
      gapY: 0,
      irregular: true,
      sizeJitter: true,
      opacity: 0,
      rotate: 360,
      offsetX: 50,
      offsetY: -50,
    });
    const view = render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const layer = screen.getByTestId('console-stock-watermark');
    expect(layer.style.opacity).toBe('0');
    expect(layer.style.transform).toBe('rotate(360deg) translate(50%, -50%)');
    expect(layer.style.gap).toBe('0px 0px');

    // 密度上限 5 列 × 4 行 = 20 份，全部渲染且样式合法
    const items = screen.getAllByTestId('console-stock-watermark-item');
    expect(items).toHaveLength(20);
    items.forEach((item) => {
      expect(item.style.transform).not.toContain('NaN');
      expect(item.style.transform).not.toContain('undefined');
      expect(item.style.flexBasis).not.toContain('NaN');
    });

    // 确定性散列：再次触发渲染后每个位置的 transform 保持一致，不会闪跳
    const before = items.map((item) => item.style.transform);
    act(() => {
      useUIStore.getState().setConsoleWatermark({ size: 97 });
    });
    const after = screen
      .getAllByTestId('console-stock-watermark-item')
      .map((item) => item.style.transform);
    expect(after).toEqual(before);

    view.unmount();
    useUIStore.getState().resetConsoleWatermark();
  });

  it('大盘复盘报告中不显示个股「正在浏览」标识与水印', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [marketReviewHistoryItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(marketReviewHistoryReport);
    vi.mocked(historyApi.getMarkdown).mockResolvedValue([
      '# 大盘复盘详情',
      '',
      '## 市场情绪与赚钱效应',
      '',
      '**赚钱效应** 改善',
    ].join('\n'));

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByText('大盘复盘摘要');

    expect(screen.queryByTestId('console-current-stock')).not.toBeInTheDocument();
    expect(screen.queryByTestId('console-stock-watermark')).not.toBeInTheDocument();
  });

  it('缺少个股名称时退化为仅显示代码', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue({
      ...historyReport,
      meta: { ...historyReport.meta, stockName: '' },
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });

    const badge = screen.getByTestId('console-current-stock');
    expect(badge).toHaveTextContent('600519');
    expect(badge).not.toHaveAttribute('title');
    fireEvent.mouseOver(badge);
    expect(await screen.findByRole('tooltip')).toHaveTextContent('正在浏览：600519');
    expect(screen.getByTestId('console-stock-watermark')).toHaveTextContent('600519');
  });

  // ── 跳到中控台「秒开」：乐观态 + 预取缓存 ──────────────────────────────
  it('没有报告的个股点开即进「浏览态」中控台：行情/凯利/引擎信号立刻可用，不等任务跑完', async () => {
    window.localStorage.setItem(UI_LANGUAGE_STORAGE_KEY, 'zh');
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({} as never);

    render(
      <MemoryRouter>
        <UiLanguageProvider>
          <HomePage />
        </UiLanguageProvider>
      </MemoryRouter>,
    );
    await screen.findByTestId('home-dashboard');
    // 初始没有任何报告：底部「开始分析」占位卡已移除，中控台不自带空态提示
    expect(screen.queryByText('开始分析')).not.toBeInTheDocument();

    // 提交一只还没分析过的股票（等同搜索 / 选股入口点击）
    await act(async () => {
      await useStockPoolStore.getState().submitAnalysis({ stockCode: '600000', stockName: '浦发银行' });
    });

    // 控制台立刻切到该股并进入浏览态（不再只挂一张「正在分析」占位卡干等）
    const browseWorkspace = await screen.findByTestId('console-browse-workspace');
    expect(within(browseWorkspace).getByText('正在分析')).toBeInTheDocument();
    expect(within(browseWorkspace).getByTestId('console-browse-stock-name')).toHaveTextContent('浦发银行');
    expect(within(browseWorkspace).getByTestId('console-browse-stock-code')).toHaveTextContent('600000');
    expect(screen.queryByText('开始分析')).not.toBeInTheDocument();
  });

  it('大盘复盘在屏时打开个股：中控台切回个股（大盘不再顶掉，也不需要「关掉复盘」才能切）', async () => {
    window.localStorage.setItem(UI_LANGUAGE_STORAGE_KEY, 'zh');
    vi.mocked(historyApi.getList).mockResolvedValue({ total: 0, page: 1, limit: 20, items: [] });
    vi.mocked(analysisApi.triggerMarketReview).mockResolvedValue({
      status: 'accepted',
      sendNotification: true,
      message: '大盘复盘任务已提交',
      taskId: 'task-1',
    });
    vi.mocked(analysisApi.getStatus).mockResolvedValue({
      taskId: 'task-1',
      status: 'completed',
      marketReviewReport: '市场复盘报告示例文本',
      marketReviewPayload: {
        kind: 'market_review',
        region: 'cn',
        title: 'A股市场复盘',
        breadth: {
          upCount: 3200,
          downCount: 1700,
          limitUpCount: 60,
          limitDownCount: 8,
          totalAmount: 9800,
          turnoverUnit: '亿',
        },
        indices: [
          {
            code: '000001',
            name: '上证指数',
            current: 3150.2,
            changePct: 0.62,
            high: 3168.4,
            low: 3120.8,
          },
        ],
        sections: [
          {
            key: 'index_overview',
            title: '指数概览',
            markdown: '| 指数 | 表现 |\n| --- | --- |\n| 上证指数 | 震荡走强 |',
          },
        ],
      },
    } as never);
    vi.mocked(analysisApi.analyzeAsync).mockResolvedValue({} as never);

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    await screen.findByTestId('home-dashboard');

    // 先让大盘复盘上屏（tab 被复盘接管）
    fireEvent.click(await screen.findByRole('button', { name: '大盘复盘' }));
    expect(await screen.findByTestId('market-review-panel')).toBeInTheDocument();

    // 再打开一只还没有报告的个股：中控台必须切到这只票，而不是继续显示复盘
    await act(async () => {
      await useStockPoolStore.getState().submitAnalysis({ stockCode: '600000', stockName: '浦发银行' });
    });

    const browseWorkspace = await screen.findByTestId('console-browse-workspace');
    expect(within(browseWorkspace).getByTestId('console-browse-stock-code')).toHaveTextContent('600000');
    expect(screen.queryByTestId('market-review-panel')).not.toBeInTheDocument();
  });

  it('有报告的个股：预取缓存命中后点开即出报告（不再等一次详情请求）', async () => {
    vi.mocked(historyApi.getList).mockResolvedValue({
      total: 1,
      page: 1,
      limit: 20,
      items: [historyItem],
    });
    vi.mocked(historyApi.getDetail).mockResolvedValue(historyReport);

    render(
      <MemoryRouter>
        <UiLanguageProvider>
          <HomePage />
        </UiLanguageProvider>
      </MemoryRouter>,
    );
    await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport });
    const requestsAfterInitialLoad = vi.mocked(historyApi.getDetail).mock.calls.length;

    // 再次点开同一只（例如从个股栏点回来）：命中缓存，不再发详情请求
    await act(async () => {
      await useStockPoolStore.getState().selectHistoryItem(historyItem.id);
    });

    expect(vi.mocked(historyApi.getDetail).mock.calls.length).toBe(requestsAfterInitialLoad);
    expect(await screen.findByRole('button', { name: getReportText(normalizeReportLanguage(historyReport.meta.reportLanguage)).fullReport })).toBeInTheDocument();
  });

});
