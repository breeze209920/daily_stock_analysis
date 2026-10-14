import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { analysisApi, DuplicateTaskError } from '../../api/analysis';
import { agentApi } from '../../api/agent';
import { historyApi } from '../../api/history';
import { industryHeatmapApi } from '../../api/industryHeatmap';
import { industryForceGraphApi } from '../../api/industryForceGraph';
import { systemConfigApi } from '../../api/systemConfig';
import { UiLanguageProvider } from '../../contexts/UiLanguageContext';
import { useStockPoolStore } from '../../stores';
import { useUIStore } from '../../stores/uiStore';
import { requestNotificationPermission, sendNotification } from '../../utils/notificationUtils';
import type { RunFlowSnapshot } from '../../types/runFlow';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';
import { UI_LANGUAGE_STORAGE_KEY } from '../../utils/uiLanguage';
import HomePage from '../HomePage';

const navigateMock = vi.fn();

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => navigateMock,
  };
});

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

vi.mock('../../api/industryHeatmap', () => ({
  industryHeatmapApi: {
    get: vi.fn().mockResolvedValue({ success: true, data: null }),
  },
}));

vi.mock('../../api/industryForceGraph', () => ({
  industryForceGraphApi: {
    get: vi.fn().mockResolvedValue({ success: true, data: null }),
  },
}));

vi.mock('../../hooks/useTaskStream', () => ({
  useTaskStream: vi.fn(),
}));

vi.mock('../../utils/notificationUtils', () => ({
  requestNotificationPermission: vi.fn(),
  sendNotification: vi.fn(),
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
    navigateMock.mockReset();
    window.localStorage.clear();
    useStockPoolStore.getState().resetDashboardState();
    useUIStore.getState().setNotificationsEnabled(false);
    useUIStore.getState().resetConsoleWatermark();
    vi.mocked(analysisApi.getTasks).mockResolvedValue({
      total: 0,
      pending: 0,
      processing: 0,
      tasks: [],
    });
    vi.mocked(agentApi.getSkills).mockResolvedValue({ skills: [], default_skill_id: '' });
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({ total: 0, items: [] });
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
    expect(await screen.findByText('趋势维持强势')).toBeInTheDocument();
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

  it('shows the empty report workspace when history is empty', async () => {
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

    expect(await screen.findByText('开始分析')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '开始分析', level: 3 })).toBeInTheDocument();
    expect(screen.getByText('输入股票代码进行分析，或从左侧选择历史报告查看。')).toBeInTheDocument();
    expect(screen.getByText('暂无个股记录')).toBeInTheDocument();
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

  it('shows market review history in the stock bar', async () => {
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

    expect(await screen.findByRole('button', { name: /MARKET/ })).toBeInTheDocument();
    const newerStockButton = await screen.findByRole('button', { name: /AAPL/ });
    const marketButton = await screen.findByRole('button', { name: /MARKET/ });
    // 当前个股栏设计：大盘复盘置顶，其次持仓股，再按实时涨跌幅
    expect(marketButton.compareDocumentPosition(newerStockButton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByText('大盘复盘历史')).not.toBeInTheDocument();
    expect(historyApi.getList).toHaveBeenCalledWith({
      stockCode: 'MARKET',
      reportType: 'market_review',
      page: 1,
      limit: 10,
    });

    fireEvent.click(await screen.findByRole('button', { name: /MARKET/ }));

    expect(await screen.findByText('大盘复盘摘要')).toBeInTheDocument();
  });

  it('removes the MARKET stock bar item after deleting market review history', async () => {
    let isMarketReviewDeleted = false;
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({
      total: 0,
      items: [],
    });
    vi.mocked(historyApi.getList).mockImplementation((params: { reportType?: string } = {}) => {
      if (params.reportType === 'market_review') {
        return Promise.resolve({
          total: isMarketReviewDeleted ? 0 : 1,
          page: 1,
          limit: 10,
          items: isMarketReviewDeleted ? [] : [marketReviewHistoryItem],
        });
      }
      return Promise.resolve({
        total: 0,
        page: 1,
        limit: 20,
        items: [],
      });
    });
    vi.mocked(historyApi.deleteByCode).mockImplementation(async () => {
      isMarketReviewDeleted = true;
      return { deleted: 1 };
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('button', { name: /MARKET/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '删除 大盘复盘 历史记录' }));

    await waitFor(() => {
      expect(screen.queryByRole('button', { name: /MARKET/ })).not.toBeInTheDocument();
    });
    expect(historyApi.deleteByCode).toHaveBeenCalledWith('MARKET');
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

  it('keeps report language unset when only the UI language is English', async () => {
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

    await screen.findByText('趋势维持强势');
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
    expect(marketReviewReport.querySelector('h2, h3')?.textContent).not.toBe('A股市场复盘');
    expect(screen.getByRole('heading', { name: '指数概览' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '风险提示' })).toBeInTheDocument();
    expect(screen.getAllByRole('table').length).toBeGreaterThanOrEqual(2);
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

    fireEvent.click(container.querySelector('.fixed.inset-0.z-40') as HTMLElement);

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
    expect(screen.getAllByRole('button', { name: /贵州茅台/ }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/2次/)).toBeInTheDocument();

    const historyCalls = vi.mocked(historyApi.getList).mock.calls.filter((call) => call[0]?.stockCode === '600519');
    expect(historyCalls).toHaveLength(3);
    expect(historyCalls[1][0]).toHaveProperty('startDate');
    expect(historyCalls[2][0]).not.toHaveProperty('startDate');
  }, 15_000);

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
    await screen.findByText('趋势维持强势');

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

  it('clears live market review output when switching to a history report', async () => {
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

    await screen.findByText('趋势维持强势');

    fireEvent.click(screen.getByRole('button', { name: '大盘复盘' }));

    await waitFor(() => {
      expect(screen.getByText('大盘复盘已完成')).toBeInTheDocument();
      expect(screen.getByText('市场复盘报告示例文本')).toBeInTheDocument();
    });

    const marketHistoryButton = await screen.findByRole('button', { name: /MARKET/ });
    fireEvent.click(marketHistoryButton);

    await waitFor(() => {
      expect(screen.queryByText('市场复盘报告示例文本')).not.toBeInTheDocument();
      expect(screen.queryByText('大盘复盘已完成')).not.toBeInTheDocument();
    });
    expect(await screen.findByText('大盘复盘摘要')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '市场情绪与赚钱效应' })).toBeInTheDocument();
    expect(vi.mocked(historyApi.getDetail)).toHaveBeenCalledWith(2);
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

  it('个股栏显隐开关：隐藏后展示恢复条，点击恢复', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    const hideBtn = await screen.findByRole('button', { name: '隐藏个股栏' });
    fireEvent.click(hideBtn);

    expect(await screen.findByText(/个股栏已隐藏/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '隐藏个股栏' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '显示个股栏' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /个股栏 · 点击恢复/ }));
    expect(await screen.findByRole('button', { name: '隐藏个股栏' })).toBeInTheDocument();
    expect(screen.queryByText(/个股栏已隐藏/)).not.toBeInTheDocument();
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

  it('T+0监控固定隐藏后，滚动到子页面顶部自动展开', async () => {
    // 2026-10-10：中控台默认模块由「开盘前研判」改为「T+0监控」，
    // 同一段"pinned-closed → 滚回顶部自动展开"的行为验证平移到 T+0 模块上
    // （t0Vis 默认即为 pinned-closed，且它是默认激活模块，无需先切 TAB）。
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
    expect(screen.getByTestId('module-collapse-t0')).toHaveAttribute('data-visible', 'true');
    expect(screen.queryByRole('button', { name: /T\+0 矩阵 · 点击恢复/ })).not.toBeInTheDocument();
  });

  it('开盘前研判（智能跟随）常驻页面滚动流，不随滚动收缩', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    // 默认模块已改为「T+0监控」，先切到「开盘前研判」再验证其滚动行为
    fireEvent.click(screen.getByRole('tab', { name: /开盘前研判/ }));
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
    // TAB 条吸顶盒 46px + 外层 sticky 盒上内边距（base 4px / md 6px）→ 恢复条吸顶偏移 50px / 52px。
    // 早先只写 46px 漏掉了内边距，恢复条吸顶时会压住 TAB 条 6px（2026-10-14 修复）。
    expect(bar.style.top).toBe('');
    expect(bar.className).toContain('top-[50px]');
    expect(bar.className).toContain('md:top-[52px]');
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
    await screen.findByText('趋势维持强势');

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
    await screen.findByText('趋势维持强势');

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
    await screen.findByText('趋势维持强势');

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

  it('中控台新增「行业势力图」TAB：切换后才渲染模块并取数（组件自带取数）', async () => {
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
    vi.mocked(industryForceGraphApi.get).mockResolvedValue({
      success: true,
      data: {
        tradeDate: '2026-10-08',
        generatedAt: '2026-10-08T09:00:00Z',
        minMembers: 3,
        levelScheme: '申万',
        source: 'akshare:sw_index_first_info',
        hierarchyUpdatedAt: '2026-10-08T08:00:00Z',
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
            childrenCount: 1,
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
                childrenCount: 0,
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

    // 未选中该 TAB 时不渲染、也不取数（模块是替换显示的）
    expect(screen.queryByTestId('industry-heatmap-panel')).not.toBeInTheDocument();
    expect(industryHeatmapApi.get).not.toHaveBeenCalled();
    expect(industryForceGraphApi.get).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('tab', { name: /行业势力图/ }));

    expect(await screen.findByTestId('industry-heatmap-panel')).toBeInTheDocument();
    // 面板默认是「势力图」视图（申万两级），热力图仍可切换
    expect(await screen.findByTestId('industry-force-canvas')).toBeInTheDocument();
    expect(industryForceGraphApi.get).toHaveBeenCalledWith(3);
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

    // 保留的 TAB 仍在
    for (const name of [/开盘前研判/, /行业势力图/, /选股成果/, /T\+0监控/, /T\+0预测/, /量化雷达/, /模拟-跟随交易/]) {
      expect(screen.getByRole('tab', { name })).toBeInTheDocument();
    }
  });

  it('定位 T+0 监控矩阵：先切到「T+0监控」TAB，再滚动定位（否则模块未渲染、定位会失效）', async () => {
    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );
    const scrollContainer = await screen.findByTestId('home-dashboard-scroll');
    const scrollToSpy = vi.fn();
    scrollContainer.scrollTo = scrollToSpy;

    // 默认已停在「T+0监控」（2026-10-10 起）；为复现"矩阵未渲染"的前提，
    // 先切到「开盘前研判」，再由 markT0Nav 触发切回 T+0 + 定位。
    expect(screen.getByRole('tab', { name: /T\+0监控/ })).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('tab', { name: /开盘前研判/ }));
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: /开盘前研判/ })).toHaveAttribute('aria-selected', 'true');
    });

    await act(async () => {
      useStockPoolStore.getState().markT0Nav();
    });

    // ① 先切 TAB
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: /T\+0监控/ })).toHaveAttribute('aria-selected', 'true');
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

    await screen.findByText('趋势维持强势');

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
    // 字号带 length: 类型提示，否则 Tailwind 会把 text-[var(...)] 当成颜色
    expect(screen.getAllByTestId('console-stock-watermark-item')[0].className).toContain(
      'lg:text-[length:var(--console-wm-size)]',
    );
    // 默认铺满整块中控台：绝对定位覆盖整个区域 + 复制多份
    expect(watermark.className).toContain('absolute');
    expect(watermark.className).toContain('inset-0');
    expect(watermark).toHaveAttribute('data-repeat', 'true');
    expect(screen.getAllByTestId('console-stock-watermark-item').length).toBeGreaterThan(1);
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
    await screen.findByText('趋势维持强势');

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
    await screen.findByText('趋势维持强势');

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
      meta: { ...historyReport.meta, stockName: undefined },
    });

    render(
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>,
    );

    await screen.findByText('趋势维持强势');

    const badge = screen.getByTestId('console-current-stock');
    expect(badge).toHaveTextContent('600519');
    expect(badge).not.toHaveAttribute('title');
    fireEvent.mouseOver(badge);
    expect(await screen.findByRole('tooltip')).toHaveTextContent('正在浏览：600519');
    expect(screen.getByTestId('console-stock-watermark')).toHaveTextContent('600519');
  });

});
