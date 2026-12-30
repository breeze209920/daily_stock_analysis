import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentScreeningPanel } from '../AgentScreeningPanel';

/* ------------------------------------------------------------------ */
/* Hoisted mocks                                                       */
/* ------------------------------------------------------------------ */
const {
  screeningApiMock,
  weatherApiMock,
  trackedApiMock,
  swrMock,
  mutateMock,
  analysisApiMock,
  fetchEventSourceMock,
  refreshPlatformSessionMock,
} = vi.hoisted(() => {
  const screeningApiMock = {
    getPrompts: vi.fn(),
    createPrompt: vi.fn(),
    updatePrompt: vi.fn(),
    deletePrompt: vi.fn(),
    reorderPrompts: vi.fn(),
    execute: vi.fn(),
    getTaskStatus: vi.fn(),
    getLatestTask: vi.fn(),
    listTasks: vi.fn(),
    getStats: vi.fn(),
    deleteTask: vi.fn(),
    controlTask: vi.fn(),
    evaluateTask: vi.fn(),
  };
  const weatherApiMock = { getCurrentWeather: vi.fn() };
  const trackedApiMock = {
    getTrackedPredictions: vi.fn(),
    addTrackedPrediction: vi.fn(),
    deleteTrackedPrediction: vi.fn(),
  };
  const swrMock = vi.fn();
  const mutateMock = vi.fn();
  const analysisApiMock = { analyzeAsync: vi.fn() };
  const fetchEventSourceMock = vi.fn((_url: string, _options: any) => Promise.resolve());
  const refreshPlatformSessionMock = vi.fn(async () => true);
  return {
    screeningApiMock,
    weatherApiMock,
    trackedApiMock,
    swrMock,
    mutateMock,
    analysisApiMock,
    fetchEventSourceMock,
    refreshPlatformSessionMock,
  };
});

vi.mock('../../api/screening', () => ({
  screeningApi: screeningApiMock,
  screeningDirectionLabel: (d?: string | null) =>
    d === 'yaogu' ? '妖股' : d === 'steady' ? '稳步上涨' : d === 't0' ? 'T+0' : '自定义',
}));

vi.mock('../../api/weather', () => ({ weatherApi: weatherApiMock }));

vi.mock('../../api/trackedPredictions', () => ({ trackedPredictionsApi: trackedApiMock }));

const { notificationMock } = vi.hoisted(() => ({
  notificationMock: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() },
}));

vi.mock('../../components/common/Message', () => ({
  notification: notificationMock,
  message: notificationMock,
  AppMessage: notificationMock,
  MessageContainer: () => null,
}));

vi.mock('../../api/analysis', () => ({ analysisApi: analysisApiMock }));

vi.mock('@microsoft/fetch-event-source', () => ({
  fetchEventSource: fetchEventSourceMock,
}));

vi.mock('../../api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return { ...actual, refreshPlatformSession: refreshPlatformSessionMock };
});

vi.mock('swr', () => ({
  __esModule: true,
  default: swrMock,
  mutate: mutateMock,
}));

vi.mock('../../components/dashboard/TrackedPredictionsPanel', () => ({
  TrackedPredictionsPanel: () => <div data-testid="tracked-predictions-panel" />,
}));

vi.mock('../../components/charts/StockKLineDrawer', () => ({
  StockKLineDrawer: (props: any) =>
    props.isOpen ? (
      <div data-testid="kline-drawer">
        {props.stockCode}|{props.stockName}
      </div>
    ) : null,
}));

vi.mock('../../hooks', () => ({
  useMarketColor: () => ({
    getMarketColor: (v: number | null | undefined) =>
      v == null ? 'text-secondary-text' : v > 0 ? 'text-red-500' : 'text-emerald-500',
    getMarketSign: (v: number | null | undefined) => (v != null && v > 0 ? '+' : ''),
  }),
}));

vi.mock('framer-motion', async () => {
  const ReactActual = await import('react');
  const cache = new Map<string, any>();
  const make = (tag: string) => (props: any) => {
    const { initial, animate, exit, transition, layout, layoutId, whileHover, ...rest } = props;
    return ReactActual.createElement(tag, rest);
  };
  return {
    motion: new Proxy(
      {},
      {
        get: (_t, tag: string) => {
          if (!cache.has(tag)) cache.set(tag, make(tag));
          return cache.get(tag);
        },
      },
    ),
    AnimatePresence: ({ children }: any) => ReactActual.createElement(ReactActual.Fragment, null, children),
  };
});

/* ------------------------------------------------------------------ */
/* Fixtures                                                            */
/* ------------------------------------------------------------------ */
const PROMPTS: any[] = [
  { _id: 'p1', name: '妖股首板', category: 'custom', content: '筛选连板高度≥2的妖股', is_active: true, is_system: false, sort_order: 0 },
  { _id: 'p2', name: '系统稳健默认', category: 'system', content: '稳步上涨策略默认参数', is_active: false, is_system: true, sort_order: 1 },
];

const COMPLETED_TASK: any = {
  _id: 'task1',
  status: 'completed',
  message: '全部步骤执行完成',
  prompt_count: 2,
  model_type: 'auto',
  price_min: 10,
  price_max: 50,
  custom_instructions: '妖股方向。只保留连板高度≥3且流通市值<80亿的标的',
  direction: 'yaogu',
  weather: { status: 'sunny', description: '晴转多云，情绪回暖' },
  market_snapshot: { up_count: 3200, down_count: 900 },
  steps: [
    { prompt_id: 'p1', prompt_name: '妖股首板', duration_seconds: 3.25, response: 'ok', error: null },
    { prompt_id: 'p2', prompt_name: '系统稳健默认', duration_seconds: 1.5, response: 'ok', error: '该步骤部分指标缺失' },
  ],
  final_stocks: [
    { code: '600519', name: '贵州茅台', score: 92, stars: 5, reason: '业绩稳健增长', short_term: '看多', mid_term: '看多', long_term: '看多', risk: '估值偏高', advice: '逢低布局', price: 1688.5, change_pct: 2.35 },
    { code: '300750', name: '宁德时代', score: 55, stars: 0, reason: '景气度回升', short_term: '', mid_term: '', long_term: '', risk: '', advice: '', price: 210.5, change_pct: -1.2 },
  ],
};

const EVAL_RESULT: any = {
  status: 'success',
  summary: {
    evaluated_at: '2026-08-04T10:00:00Z',
    recommend_date: '2026-08-03',
    valid_stocks_count: 2,
    win_rate_1d: 60,
    win_rate_3d: 55,
    win_rate_5d: 50,
    avg_return_1d: 1.2,
    avg_return_3d: 2.5,
    avg_return_5d: 3.1,
    avg_max_drawdown: -4.2,
    score_return_correlation: 0.35,
    best_performer: { name: '贵州茅台', code: '600519', return_3d: 5.2 },
    worst_performer: { name: '宁德时代', code: '300750', return_3d: -1.5 },
  },
  evaluated_stocks: [],
};

const TASK_SUMMARY: any = {
  _id: 'task1',
  status: 'completed',
  prompt_count: 2,
  model_type: 'auto',
  price_min: 10,
  price_max: 50,
  final_stock_count: 2,
  created_at: '2026-08-04T09:00:00Z',
  weather: { status: 'sunny', description: '晴' },
  market_snapshot: { up_count: 3200, down_count: 900 },
  evaluation: { valid_stocks_count: 2, win_rate_3d: 55, avg_return_3d: 2.5 },
};

/* ------------------------------------------------------------------ */
/* fetch-event-source mock helpers                                     */
/* ------------------------------------------------------------------ */
type MockSSEOptions = {
  onopen?: (response: {
    ok: boolean;
    status: number;
    headers: { get: (name: string) => string | null };
  }) => void | Promise<void>;
  onmessage?: (msg: { event: string; data: string }) => void;
  onclose?: () => void;
  onerror?: (error: unknown) => void;
  signal?: AbortSignal;
};

function sseCallCount(): number {
  return fetchEventSourceMock.mock.calls.length;
}

function sseOptionsAt(index: number): MockSSEOptions {
  const call = fetchEventSourceMock.mock.calls[index];
  if (!call) throw new Error(`fetchEventSource 未被调用（第 ${index} 次）`);
  return (call[1] ?? {}) as MockSSEOptions;
}

const firstSSEOptions = () => sseOptionsAt(0);
const lastSSEOptions = () => sseOptionsAt(sseCallCount() - 1);

/** 模拟服务端推送默认事件（无 event 名） */
function emitTask(data: unknown, index?: number) {
  const opts = index === undefined ? lastSSEOptions() : sseOptionsAt(index);
  opts.onmessage?.({ event: '', data: JSON.stringify(data) });
}

/** 模拟服务端推送原始 data 字符串（用于非法 JSON 用例） */
function emitRawData(data: string, index?: number) {
  const opts = index === undefined ? lastSSEOptions() : sseOptionsAt(index);
  opts.onmessage?.({ event: '', data });
}

/** 模拟服务端推送指定事件名的消息（如 event: error） */
function emitEvent(event: string, data: string, index?: number) {
  const opts = index === undefined ? lastSSEOptions() : sseOptionsAt(index);
  opts.onmessage?.({ event, data });
}

/** 模拟连接失败：触发组件 onerror 的重试/降级逻辑 */
function failStream(index?: number) {
  const opts = index === undefined ? lastSSEOptions() : sseOptionsAt(index);
  try {
    opts.onerror?.(new Error('sse error'));
  } catch {
    // 组件 onerror 会抛出以阻止内置重试，此处忽略
  }
}

/** 模拟服务端以指定状态码打开连接（onopen 失败时回调 onerror） */
async function openWithStatus(status: number, index?: number) {
  const opts = index === undefined ? lastSSEOptions() : sseOptionsAt(index);
  try {
    await opts.onopen?.({
      ok: status >= 200 && status < 300,
      status,
      headers: { get: () => (status >= 200 && status < 300 ? 'text/event-stream' : null) },
    });
  } catch (err) {
    try {
      opts.onerror?.(err);
    } catch {
      // 同上
    }
  }
}

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */
function setupSwr(overrides: Record<string, any> = {}) {
  const defaults: Record<string, any> = {
    '/api/v1/screening/prompts': { data: [...PROMPTS], error: undefined, isLoading: false },
    '/api/v1/weather/current': {
      data: { status: 'sunny', description: '晴天', temperature: 22, factors: { up_down_ratio: 1.5, net_inflow: '+12亿' }, selected_stocks: [] },
      error: undefined,
      isLoading: false,
    },
    '/api/v1/predictions/track': { data: [], error: undefined, isLoading: false },
    '/api/v1/screening/stats': { data: undefined, error: undefined, isLoading: false },
  };
  const state = { ...defaults, ...overrides };
  swrMock.mockImplementation((key: string) => {
    const item = state[key];
    if (item) return { ...item, mutate: mutateMock };
    return { data: undefined, error: undefined, isLoading: false, mutate: mutateMock };
  });
}

function renderPanel() {
  return render(<AgentScreeningPanel />);
}

function startScreening(executeResult: any = { task_id: 'task1' }) {
  screeningApiMock.execute.mockResolvedValue(executeResult);
  renderPanel();
  fireEvent.click(screen.getByRole('button', { name: /开始筛选/ }));
}

async function completeViaSSE(task: any = COMPLETED_TASK, executeResult: any = { task_id: 'task1' }) {
  startScreening(executeResult);
  await waitFor(() => expect(sseCallCount()).toBe(1));
  const opts = firstSSEOptions();
  const emit = (payload: unknown) => opts.onmessage?.({ event: '', data: JSON.stringify(payload) });
  act(() => emit(task));
  return { emit };
}

/* ------------------------------------------------------------------ */
/* Tests                                                               */
/* ------------------------------------------------------------------ */
describe('AgentScreeningPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    refreshPlatformSessionMock.mockResolvedValue(true);
    vi.stubGlobal('confirm', vi.fn(() => true));
    vi.stubGlobal('alert', vi.fn());
    (URL as any).createObjectURL = vi.fn(() => 'blob:mock');
    (URL as any).revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
    Element.prototype.scrollIntoView = vi.fn();
    window.localStorage.clear();

    screeningApiMock.getPrompts.mockResolvedValue([...PROMPTS]);
    weatherApiMock.getCurrentWeather.mockResolvedValue({
      status: 'sunny',
      description: '晴天',
      temperature: 22,
      factors: { up_down_ratio: 1.5, net_inflow: '+12亿' },
      selected_stocks: [],
    });
    trackedApiMock.getTrackedPredictions.mockResolvedValue([]);
    screeningApiMock.getStats.mockResolvedValue({ status: 'no_data', total_tasks: 0, evaluated_count: 0 });
    screeningApiMock.getLatestTask.mockRejectedValue(new Error('No tasks found'));
    screeningApiMock.listTasks.mockResolvedValue({ tasks: [], total: 0 });
    setupSwr();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it('渲染提示词列表、启用数量与系统预设徽标', () => {
    renderPanel();
    expect(screen.getByText('筛选流编排')).toBeInTheDocument();
    expect(screen.getByText('妖股首板')).toBeInTheDocument();
    expect(screen.getByText('系统稳健默认')).toBeInTheDocument();
    expect(screen.getByText('系统预设')).toBeInTheDocument();
    expect(screen.getByText('1 / 2 条已启用')).toBeInTheDocument();
    expect(screen.getByText('筛选连板高度≥2的妖股')).toBeInTheDocument();
    expect(screen.getByText('稳步上涨策略默认参数')).toBeInTheDocument();
  });

  it('提示词加载中展示骨架屏', () => {
    setupSwr({ '/api/v1/screening/prompts': { data: undefined, error: undefined, isLoading: true } });
    renderPanel();
    const skeleton = document.querySelectorAll('.animate-pulse');
    expect(skeleton.length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: /开始筛选/ })).toBeDisabled();
  });

  it('无提示词时展示空态提示', () => {
    setupSwr({ '/api/v1/screening/prompts': { data: [], error: undefined, isLoading: false } });
    renderPanel();
    expect(screen.getByText('暂无提示词')).toBeInTheDocument();
    expect(screen.getByText('请先在左侧启用至少一条提示词')).toBeInTheDocument();
  });

  it('搜索框过滤提示词列表', () => {
    renderPanel();
    fireEvent.change(screen.getByPlaceholderText('搜索提示词...'), { target: { value: '妖股' } });
    expect(screen.getByText('妖股首板')).toBeInTheDocument();
    expect(screen.queryByText('系统稳健默认')).not.toBeInTheDocument();
  });

  it('快捷方向按钮填充并二次点击清空自定义指令', () => {
    renderPanel();
    const yaoguBtn = screen.getByRole('button', { name: /妖股/ });
    expect(yaoguBtn).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(yaoguBtn);
    expect(yaoguBtn).toHaveAttribute('aria-pressed', 'true');
    const textarea = screen.getByPlaceholderText(/例：选择妖股方向/) as HTMLTextAreaElement;
    expect(textarea.value).toContain('妖股方向。涨停概率评估');
    // 切换其他方向会直接替换指令
    fireEvent.click(screen.getByRole('button', { name: /T\+0/ }));
    expect(textarea.value).toContain('T+0日内交易方向');
    expect(textarea.value).not.toContain('妖股方向');
    // 再次点击已激活方向则清空
    fireEvent.click(screen.getByRole('button', { name: /T\+0/ }));
    expect(textarea.value).toBe('');
  });

  it('价格区间输入与清除按钮', () => {
    renderPanel();
    const minInput = screen.getByPlaceholderText('最低价');
    const maxInput = screen.getByPlaceholderText('最高价');
    fireEvent.change(minInput, { target: { value: '10' } });
    fireEvent.change(maxInput, { target: { value: '50' } });
    expect(screen.getByText('清除')).toBeInTheDocument();
    fireEvent.click(screen.getByText('清除'));
    expect(minInput).toHaveValue(null);
    expect(maxInput).toHaveValue(null);
  });

  it('开始筛选：无启用提示词时给出提示', () => {
    setupSwr({ '/api/v1/screening/prompts': { data: [{ ...PROMPTS[1] }], error: undefined, isLoading: false } });
    renderPanel();
    expect(screen.getByText('请先在左侧启用至少一条提示词')).toBeInTheDocument();
    expect(screeningApiMock.execute).not.toHaveBeenCalled();
  });

  it('开始筛选：负价格与非数字价格被拦截', () => {
    renderPanel();
    fireEvent.change(screen.getByPlaceholderText('最低价'), { target: { value: '-5' } });
    fireEvent.click(screen.getByRole('button', { name: /开始筛选/ }));
    // displayError 分支：actionError 存在时统一显示「加载提示词失败」
    expect(screen.getByText('价格筛选条件必须是非负数字，请检查输入')).toBeInTheDocument();
    expect(screeningApiMock.execute).not.toHaveBeenCalled();
  });

  it('开始筛选：价格下限大于上限被拦截', () => {
    renderPanel();
    fireEvent.change(screen.getByPlaceholderText('最低价'), { target: { value: '100' } });
    fireEvent.change(screen.getByPlaceholderText('最高价'), { target: { value: '50' } });
    fireEvent.click(screen.getByRole('button', { name: /开始筛选/ }));
    expect(screen.getByText('价格下限不能大于价格上限，请检查输入')).toBeInTheDocument();
    expect(screeningApiMock.execute).not.toHaveBeenCalled();
  });

  it('开始筛选：携带价格区间、自定义指令与方向调用 execute 并进入轮询', async () => {
    screeningApiMock.execute.mockResolvedValue({ task_id: 'task9' });
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /妖股/ }));
    fireEvent.change(screen.getByPlaceholderText('最低价'), { target: { value: '10' } });
    fireEvent.change(screen.getByPlaceholderText('最高价'), { target: { value: '50' } });
    fireEvent.click(screen.getByRole('button', { name: /开始筛选/ }));

    await waitFor(() => {
      expect(screeningApiMock.execute).toHaveBeenCalledWith(
        ['p1'],
        'auto',
        { status: 'sunny', description: '晴天' },
        10,
        50,
        expect.stringContaining('妖股方向'),
        'yaogu',
      );
    });
    await waitFor(() => expect(sseCallCount()).toBe(1));
    expect(fetchEventSourceMock.mock.calls[0][0]).toBe('/api/v1/screening/tasks/task9/stream');
    expect(screen.getByRole('button', { name: /排队中\.\.\./ })).toBeDisabled();
  });

  it('execute 异常时提示启动失败', async () => {
    screeningApiMock.execute.mockRejectedValue(new Error('服务不可用'));
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /开始筛选/ }));
    await waitFor(() => expect(screen.getByText('服务不可用')).toBeInTheDocument());
  });

  it('SSE 推送 processing/completed：进度、步骤、数据底座与最终结果', async () => {
    const task = {
      ...COMPLETED_TASK,
      data_context: {
        stock_count: 86,
        hotspot_count: 2,
        source: 'hot_stocks',
        top_stocks: [
          { code: '600519', name: '贵州茅台', score: 92 },
          { code: '300750', name: '宁德时代', score: 55 },
        ],
        hotspots: [
          { topic: '白酒', summary: '白酒板块资金回流' },
          { topic: '新能源', summary: '电池龙头放量' },
        ],
      },
    };
    startScreening();
    await waitFor(() => expect(sseCallCount()).toBe(1));
    // processing 状态
    act(() =>
      emitTask({
        _id: 'task1',
        status: 'processing',
        prompt_count: 2,
        message: '正在深度筛选',
        steps: [{ prompt_id: 'p1', prompt_name: '妖股首板', duration_seconds: 1.2, response: '', error: null }],
      }),
    );
    expect((await screen.findAllByText('正在深度筛选')).length).toBeGreaterThan(0);
    expect(screen.getByText(/1 \/ 2 步/)).toBeInTheDocument();
    expect(screen.getByText('暂停')).toBeInTheDocument();
    expect(screen.getByText('跳过')).toBeInTheDocument();
    expect(screen.getByText('停止')).toBeInTheDocument();
    // 暂停后出现「继续」
    act(() => emitTask({ _id: 'task1', status: 'paused', message: '已暂停' }));
    expect((await screen.findAllByText('已暂停')).length).toBeGreaterThan(0);
    expect(screen.getByText('继续')).toBeInTheDocument();

    // 完成态
    act(() => emitTask(task));
    expect(await screen.findByText('筛选完成')).toBeInTheDocument();
    expect(screen.getByText('100%')).toBeInTheDocument();
    // 步骤列表：含错误步骤的告警样式
    expect(screen.getByText('第1步')).toBeInTheDocument();
    expect(screen.getAllByText('妖股首板').length).toBeGreaterThan(0);
    expect(screen.getByText('3.3s')).toBeInTheDocument();
    // 带错误的步骤渲染告警图标
    expect(document.querySelectorAll('.lucide-circle-alert').length).toBeGreaterThan(0);
    // 数据底座
    expect(screen.getByText('数据底座')).toBeInTheDocument();
    expect(screen.getByText('行情热点池')).toBeInTheDocument();
    expect(screen.getByText('基础池 86 只 · 热点 2 个')).toBeInTheDocument();
    expect(screen.getAllByText(/白酒/).length).toBeGreaterThan(0);
    // 方向与价格条件横幅
    expect(screen.getByText(/本次筛选方向：/)).toBeInTheDocument();
    expect(screen.getByText(/本次筛选方向：/).textContent).toContain('妖股');
    expect(screen.getByText(/本次筛选已应用股价条件/)).toBeInTheDocument();
    expect(screen.getByText(/≥ 10 元/)).toBeInTheDocument();
    expect(screen.getByText(/≤ 50 元/)).toBeInTheDocument();
    // 大盘天气横幅
    expect(screen.getByText('当前大盘气候系数已应用')).toBeInTheDocument();
    // 精选池
    expect(screen.getByText('精选股票池')).toBeInTheDocument();
    expect(screen.getAllByText('贵州茅台').length).toBeGreaterThan(0);
    expect(screen.getAllByText('宁德时代').length).toBeGreaterThan(0);
    expect(screen.getByText('综合评分 92')).toBeInTheDocument();
    expect(screen.getByText('+2.35%')).toBeInTheDocument();
    expect(screen.getByText('1688.50')).toBeInTheDocument();
    expect(screen.getByText('-1.20%')).toBeInTheDocument();
  });

  it('SSE 连接失败时指数退避重试，超过上限后降级为轮询', async () => {
    vi.useFakeTimers();
    // 服务重启期间 SSE 长连接必然失败，但任务仍在后端运行：降级轮询应能继续跟踪。
    // 首次轮询仍失败（服务重启中）→ 显示降级提示；下一次恢复 → 提示自动清除。
    screeningApiMock.getTaskStatus
      .mockRejectedValueOnce(new Error('服务重启中'))
      .mockResolvedValue({
        ...COMPLETED_TASK,
        status: 'processing',
        message: '正在深度筛选',
      });
    startScreening();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(sseCallCount()).toBe(1);
    // 依次失败 5 次（每次重试），退避延迟 1s/2s/4s/8s/8s（上限 8s）
    const delays = [1000, 2000, 4000, 8000, 8000];
    for (let i = 0; i < 5; i++) {
      act(() => failStream());
      await vi.advanceTimersByTimeAsync(delays[i]);
      expect(sseCallCount()).toBe(i + 2);
    }
    // 第 6 次失败超过 MAX_RETRIES：不再重连，也不再要求用户刷新页面
    act(() => failStream());
    await act(async () => {
      await Promise.resolve();
    });
    expect(sseCallCount()).toBe(6);
    expect(screen.getByText('实时连接中断，已自动切换为轮询（任务仍在后台继续）')).toBeInTheDocument();
    // 轮询接管：首次轮询命中任务状态
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(screeningApiMock.getTaskStatus).toHaveBeenCalledWith('task1');
    // 服务恢复后自动清除降级提示，无需刷新页面
    expect(screen.queryByText('实时连接中断，已自动切换为轮询（任务仍在后台继续）')).not.toBeInTheDocument();
  });

  it('降级轮询期间任务完成：同步终态并触发自动留存', async () => {
    vi.useFakeTimers();
    screeningApiMock.getTaskStatus.mockResolvedValue(COMPLETED_TASK);
    trackedApiMock.addTrackedPrediction.mockImplementation(async (payload: any) => ({ code: payload.code }));
    startScreening();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    // 耗尽 SSE 重试，进入轮询模式
    const delays = [1000, 2000, 4000, 8000, 8000];
    for (let i = 0; i < 5; i++) {
      act(() => failStream());
      await vi.advanceTimersByTimeAsync(delays[i]);
    }
    act(() => failStream());
    await act(async () => {
      await Promise.resolve();
    });
    // 首次轮询即拿到 completed：终态处理 + 幂等补录精选池
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screeningApiMock.getTaskStatus).toHaveBeenCalledWith('task1');
    expect(trackedApiMock.addTrackedPrediction).toHaveBeenCalledTimes(2);
    expect(screen.getByText('已自动留存 2 只标的到个股栏')).toBeInTheDocument();
  });

  it('SSE 推送非法 JSON 时静默忽略', async () => {
    startScreening();
    await waitFor(() => expect(sseCallCount()).toBe(1));
    act(() => {
      emitRawData('{not-json', 0);
    });
    expect(screen.queryByText('筛选完成')).not.toBeInTheDocument();
  });

  it('SSE 鉴权失败(401)：刷新会话后自动重连', async () => {
    refreshPlatformSessionMock.mockResolvedValue(true);
    startScreening();
    await waitFor(() => expect(sseCallCount()).toBe(1));
    // 服务端以 401 打开连接 → onopen 抛错 → onerror 走鉴权分支
    await act(async () => {
      await openWithStatus(401);
    });
    await waitFor(() => expect(refreshPlatformSessionMock).toHaveBeenCalled());
    // 会话恢复后重新建立连接
    await waitFor(() => expect(sseCallCount()).toBe(2));
  });

  it('SSE 鉴权恢复后仍 401：停止重连并提示重新登录', async () => {
    refreshPlatformSessionMock.mockResolvedValue(true);
    startScreening();
    await waitFor(() => expect(sseCallCount()).toBe(1));
    // 第一次 401：刷新会话并重连
    await act(async () => {
      await openWithStatus(401);
    });
    await waitFor(() => expect(sseCallCount()).toBe(2));
    // 第二次 401：鉴权恢复次数已用尽 → 不再重连
    await act(async () => {
      await openWithStatus(401);
    });
    await waitFor(() => expect(screen.getByText('登录状态已失效，请重新登录')).toBeInTheDocument());
    expect(sseCallCount()).toBe(2);
  });

  it('SSE 服务端 error 事件（任务不存在）：停止跟踪并提示', async () => {
    startScreening();
    await waitFor(() => expect(sseCallCount()).toBe(1));
    act(() => {
      emitEvent('error', JSON.stringify({ error: 'Task not found' }));
    });
    await waitFor(() =>
      expect(screen.getByText('任务状态推送失败：Task not found')).toBeInTheDocument(),
    );
    // 确定性故障：不再重连
    expect(sseCallCount()).toBe(1);
  });

  it('控制按钮：暂停/继续/跳过/停止调用 controlTask', async () => {
    const es = await completeViaSSE({ ...COMPLETED_TASK, status: 'processing', message: '运行中' });
    fireEvent.click(screen.getByText('暂停'));
    await waitFor(() => expect(screeningApiMock.controlTask).toHaveBeenCalledWith('task1', 'pause'));
    fireEvent.click(screen.getByText('跳过'));
    await waitFor(() => expect(screeningApiMock.controlTask).toHaveBeenCalledWith('task1', 'skip'));
    fireEvent.click(screen.getByText('停止'));
    await waitFor(() => expect(screeningApiMock.controlTask).toHaveBeenCalledWith('task1', 'stop'));
    act(() => es.emit({ ...COMPLETED_TASK, status: 'paused', message: '已暂停' }));
    await waitFor(() => expect(screen.getByText('继续')).toBeInTheDocument());
    fireEvent.click(screen.getByText('继续'));
    await waitFor(() => expect(screeningApiMock.controlTask).toHaveBeenCalledWith('task1', 'resume'));
  });

  it('控制任务失败时提示错误', async () => {
    screeningApiMock.controlTask.mockRejectedValue(new Error('控制失败'));
    await completeViaSSE({ ...COMPLETED_TASK, status: 'processing', message: '运行中' });
    fireEvent.click(screen.getByText('暂停'));
    await waitFor(() => expect(screen.getByText('控制失败')).toBeInTheDocument());
  });

  it('完成后可清除状态重新筛选', async () => {
    await completeViaSSE();
    expect(await screen.findByText('筛选完成')).toBeInTheDocument();
    fireEvent.click(screen.getByText('清除状态，重新筛选'));
    expect(screen.queryByText('筛选完成')).not.toBeInTheDocument();
    expect(screen.getByText('已选 1 条提示词，点击「开始筛选」启动 AI 多维分析')).toBeInTheDocument();
  });

  it('失败任务展示错误详情与重试入口', async () => {
    await completeViaSSE({ _id: 'task1', status: 'failed', message: '模型超时', error: '上游接口 504' });
    expect(await screen.findByText('任务失败')).toBeInTheDocument();
    expect(screen.getByText('上游接口 504')).toBeInTheDocument();
    expect(screen.getByText('清除状态，重新筛选')).toBeInTheDocument();
    expect(screen.queryByText('精选股票池')).not.toBeInTheDocument();
  });

  it('点击个股卡片打开 K 线抽屉', async () => {
    await completeViaSSE();
    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
    fireEvent.click(screen.getByText('贵州茅台'));
    expect(await screen.findByTestId('kline-drawer')).toHaveTextContent('600519|贵州茅台');
    // 再点一次其他股票切换标的
    fireEvent.click(screen.getByText('宁德时代'));
    expect(await screen.findByTestId('kline-drawer')).toHaveTextContent('300750|宁德时代');
  });

  it('单股深度分析：调用 analyzeAsync 并弹出提示', async () => {
    analysisApiMock.analyzeAsync.mockResolvedValue({});
    await completeViaSSE();
    const stockCard = screen.getByText('贵州茅台').closest('div[class*="rounded-xl"]') as HTMLElement;
    const analyzeBtn = within(stockCard).getByTitle('加入个股栏进行深度分析与回测');
    fireEvent.click(analyzeBtn);
    await waitFor(() =>
      expect(analysisApiMock.analyzeAsync).toHaveBeenCalledWith({ stockCode: '600519', analysisPhase: 'auto' }),
    );
    await waitFor(() =>
      expect(notificationMock.success).toHaveBeenCalledWith('贵州茅台 已提交深度分析，稍后请在个股栏查看回测'),
    );
  });

  it('留存跟踪：未跟踪时调用 addTrackedPrediction 并贴方向标签', async () => {
    trackedApiMock.addTrackedPrediction.mockImplementation(async (payload: any) => ({
      id: 1,
      code: payload.code,
      name: payload.name,
    }));
    await completeViaSSE();
    const stockCard = screen.getByText('贵州茅台').closest('div[class*="rounded-xl"]') as HTMLElement;
    fireEvent.click(within(stockCard).getByTitle('留存跟踪'));
    await waitFor(() => {
      expect(trackedApiMock.addTrackedPrediction).toHaveBeenCalledWith(
        expect.objectContaining({
          code: '600519',
          name: '贵州茅台',
          predictionPrice: 1688.5,
          predictionScore: 92,
          screeningTag: '妖股',
        }),
      );
    });
  });

  it('已留存的股票点击后本地移除且不调用新增接口', async () => {
    setupSwr({
      '/api/v1/predictions/track': {
        data: [{ id: 1, code: '600519', name: '贵州茅台' }],
        error: undefined,
        isLoading: false,
      },
    });
    await completeViaSSE();
    const stockCard = screen.getByText('贵州茅台').closest('div[class*="rounded-xl"]') as HTMLElement;
    fireEvent.click(within(stockCard).getByTitle('已留存'));
    await waitFor(() => expect(mutateMock).toHaveBeenCalled());
    // 自动留存只补录未跟踪标的（宁德时代），点击已留存按钮不应重复新增贵州茅台
    expect(trackedApiMock.addTrackedPrediction).not.toHaveBeenCalledWith(
      expect.objectContaining({ code: '600519' }),
    );
    // 取消留存会真正调用后端删除接口（原实现只改本地缓存，刷新后记录会复活）
    expect(trackedApiMock.deleteTrackedPrediction).toHaveBeenCalledWith(1);
    // 本地移除已提交到 SWR 缓存：更新后的列表不再包含 600519
    expect(mutateMock).toHaveBeenCalledWith([], false);
  });

  it('一键加入个股栏：批量留存未跟踪标的', async () => {
    // 关闭自动留存，仅验证批量按钮本身对未跟踪标的的补录行为
    window.localStorage.setItem('dsa.screening.autoTrackEnabled.v1', '0');
    trackedApiMock.addTrackedPrediction.mockImplementation(async (payload: any) => ({ code: payload.code }));
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: /一键加入个股栏/ }));
    await waitFor(() => {
      expect(trackedApiMock.addTrackedPrediction).toHaveBeenCalledTimes(2);
    });
    expect(trackedApiMock.addTrackedPrediction).toHaveBeenCalledWith(
      expect.objectContaining({ code: '600519', name: '贵州茅台' }),
    );
    expect(trackedApiMock.addTrackedPrediction).toHaveBeenCalledWith(
      expect.objectContaining({ code: '300750', name: '宁德时代', predictionScore: 55 }),
    );
  });

  it('一键加入个股栏：无结果或无未跟踪标的不调用接口', async () => {
    // 预置全部已留存，点击后应无新增调用
    setupSwr({
      '/api/v1/predictions/track': {
        data: [
          { id: 1, code: '600519', name: '贵州茅台' },
          { id: 2, code: '300750', name: '宁德时代' },
        ],
        error: undefined,
        isLoading: false,
      },
    });
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: /一键加入个股栏/ }));
    await waitFor(() => expect(trackedApiMock.addTrackedPrediction).not.toHaveBeenCalled());
  });

  it('批量深度分析：提交前 10 只并展示提示', async () => {
    analysisApiMock.analyzeAsync.mockResolvedValue({});
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: /批量深度分析/ }));
    await waitFor(() =>
      expect(analysisApiMock.analyzeAsync).toHaveBeenCalledWith({
        stockCodes: ['600519', '300750'],
        analysisPhase: 'auto',
        notify: true,
      }),
    );
    expect(screen.getByText('已提交 2 只标的的深度分析，完成后可在个股栏 / 报告页查看')).toBeInTheDocument();
    // 点击操作提示的关闭按钮
    const notice = screen.getByText('已提交 2 只标的的深度分析，完成后可在个股栏 / 报告页查看').closest('div[class*="mb-4"]') as HTMLElement;
    fireEvent.click(notice.querySelector('button') as HTMLButtonElement);
    await waitFor(() => expect(screen.queryByText('已提交 2 只标的的深度分析，完成后可在个股栏 / 报告页查看')).not.toBeInTheDocument());
  });

  it('批量深度分析失败提示错误', async () => {
    analysisApiMock.analyzeAsync.mockRejectedValue(new Error('算力不足'));
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: /批量深度分析/ }));
    await waitFor(() => expect(screen.getByText('算力不足')).toBeInTheDocument());
  });

  it('导出 CSV：生成含 BOM 与表头的文件并触发下载', async () => {
    let capturedBlob: Blob | null = null;
    (URL as any).createObjectURL = vi.fn((blob: Blob) => {
      capturedBlob = blob;
      return 'blob:mock';
    });
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: /导出 CSV/ }));
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled());
    const text = await capturedBlob!.text();
    expect(text).toContain('"代码","名称"');
    expect(text).toContain('贵州茅台');
    expect(text).toContain('1688.5');
    const bytes = new Uint8Array(await capturedBlob!.arrayBuffer());
    expect([bytes[0], bytes[1], bytes[2]]).toEqual([0xef, 0xbb, 0xbf]);
    expect(HTMLAnchorElement.prototype.click).toHaveBeenCalled();
  });

  it('回归评测：成功后展示 1D/3D/5D 分析看板', async () => {
    screeningApiMock.evaluateTask.mockResolvedValue(EVAL_RESULT);
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: /回归准确性评测/ }));
    expect(await screen.findByText(/1D \/ 3D \/ 5D 后真实涨幅回归分析/)).toBeInTheDocument();
    expect(screen.getByText('最佳标的')).toBeInTheDocument();
    expect(screen.getByText('防守表现')).toBeInTheDocument();
    expect(screen.getByText('+5.20%')).toBeInTheDocument();
    expect(screen.getByText(/强正相关性，表明高评分选股池的未来表现显著优于低分/)).toBeInTheDocument();
  });

  it('回归评测：弱相关与负相关结论分支', async () => {
    screeningApiMock.evaluateTask.mockResolvedValueOnce({
      status: 'success',
      summary: { ...EVAL_RESULT.summary, score_return_correlation: 0.15, best_performer: null, worst_performer: null },
      evaluated_stocks: [],
    });
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: /回归准确性评测/ }));
    expect(
      await screen.findByText(/弱正相关性，表明排序起到了温和的分类效果，需配合基本面二次核验。/),
    ).toBeInTheDocument();
    expect(screen.queryByText('最佳标的')).not.toBeInTheDocument();

    screeningApiMock.evaluateTask.mockResolvedValueOnce({
      status: 'success',
      summary: { ...EVAL_RESULT.summary, score_return_correlation: -0.2 },
      evaluated_stocks: [],
    });
    fireEvent.click(screen.getByRole('button', { name: /回归准确性评测/ }));
    expect(
      await screen.findByText(/负相关或弱相关，说明模型给出的评分与未来走势出现了倒挂/),
    ).toBeInTheDocument();
  });

  it('回归评测：数据不足与未知状态', async () => {
    screeningApiMock.evaluateTask.mockResolvedValueOnce({ status: 'pending_data', message: '数据不足，需等待3个交易日' });
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: /回归准确性评测/ }));
    expect(await screen.findByText('数据不足，需等待3个交易日')).toBeInTheDocument();

    screeningApiMock.evaluateTask.mockResolvedValueOnce({ status: 'weird', message: '未知情况' });
    fireEvent.click(screen.getByRole('button', { name: /回归准确性评测/ }));
    expect(await screen.findByText('评估未就绪: 未知情况')).toBeInTheDocument();
  });

  it('回归评测：接口异常提示失败', async () => {
    screeningApiMock.evaluateTask.mockRejectedValue(new Error('评测服务挂了'));
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: /回归准确性评测/ }));
    expect(await screen.findByText('评测服务挂了')).toBeInTheDocument();
  });

  it('复制本次自定义指令', async () => {
    await completeViaSSE();
    fireEvent.click(screen.getByRole('button', { name: '复制本次自定义指令' }));
    expect(await screen.findByText('已复制')).toBeInTheDocument();
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('妖股方向。只保留连板高度≥3且流通市值<80亿的标的');
  });

  it('自动留存开关：完成后自动补录到个股栏', async () => {
    trackedApiMock.addTrackedPrediction.mockImplementation(async (payload: any) => ({ code: payload.code }));
    await completeViaSSE();
    expect(await screen.findByText('筛选完成')).toBeInTheDocument();
    // 自动留存默认开启：任务完成后立即幂等补录全部未跟踪标的
    await waitFor(() => expect(trackedApiMock.addTrackedPrediction).toHaveBeenCalledTimes(2));
    expect(screen.getByText('已自动留存 2 只标的到个股栏')).toBeInTheDocument();
    // 点击开关可关闭，并写入 localStorage 持久化
    fireEvent.click(screen.getByRole('checkbox', { name: /筛选完成后自动留存精选池到/ }));
    expect(window.localStorage.getItem('dsa.screening.autoTrackEnabled.v1')).toBe('0');
  });

  it('从 localStorage 恢复上次筛选结果', () => {
    window.localStorage.setItem('last_screening_results', JSON.stringify([COMPLETED_TASK.final_stocks[0]]));
    renderPanel();
    expect(screen.getByText('精选股票池')).toBeInTheDocument();
    expect(screen.getByText('(1 只)')).toBeInTheDocument();
    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
  });

  it('页面加载时恢复最近已完成任务及其评测结果', async () => {
    screeningApiMock.getLatestTask.mockResolvedValue({
      ...COMPLETED_TASK,
      evaluation: EVAL_RESULT.summary,
      evaluated_stocks: EVAL_RESULT.evaluated_stocks,
    });
    renderPanel();
    expect(await screen.findByText(/1D \/ 3D \/ 5D 后真实涨幅回归分析/)).toBeInTheDocument();
    expect(screen.getAllByText('贵州茅台').length).toBeGreaterThan(0);
    await waitFor(() => {
      expect(window.localStorage.getItem('last_screening_results')).toContain('600519');
    });
  });

  it('任务历史：渲染、查看详情与删除', async () => {
    screeningApiMock.listTasks.mockResolvedValue({ tasks: [TASK_SUMMARY], total: 1 });
    screeningApiMock.getTaskStatus.mockResolvedValue(COMPLETED_TASK);
    renderPanel();
    expect(await screen.findByText('最近 20 条')).toBeInTheDocument();
    expect(await screen.findByText('🎯 3D胜率 55% · 收益 2.5%')).toBeInTheDocument();
    expect(screen.getByText(/股价 10 ~ 50 元/)).toBeInTheDocument();
    expect(screen.getByText(/涨 3200 \/ 跌 900/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '查看' }));
    expect(await screen.findByText('精选股票池')).toBeInTheDocument();
    expect(screeningApiMock.getTaskStatus).toHaveBeenCalledWith('task1');

    fireEvent.click(screen.getByTitle('删除记录'));
    await waitFor(() => expect(screeningApiMock.deleteTask).toHaveBeenCalledWith('task1'));
    expect(screen.queryByText('🎯 3D胜率 55% · 收益 2.5%')).not.toBeInTheDocument();
    expect(screen.getByText('暂无历史筛选任务')).toBeInTheDocument();
  });

  it('任务历史：确认取消时不删除', async () => {
    (window.confirm as any).mockReturnValueOnce(false);
    screeningApiMock.listTasks.mockResolvedValue({ tasks: [TASK_SUMMARY], total: 1 });
    renderPanel();
    expect(await screen.findByRole('button', { name: '查看' })).toBeInTheDocument();
    fireEvent.click(screen.getByTitle('删除记录'));
    await waitFor(() => expect(screen.queryByText('🎯 3D胜率 55% · 收益 2.5%')).toBeInTheDocument());
    expect(screeningApiMock.deleteTask).not.toHaveBeenCalled();
  });

  it('任务历史加载失败展示错误', async () => {
    screeningApiMock.listTasks.mockRejectedValue(new Error('历史服务不可用'));
    renderPanel();
    expect(await screen.findByText('历史服务不可用')).toBeInTheDocument();
  });

  it('刷新按钮重新拉取任务历史与统计', async () => {
    renderPanel();
    await waitFor(() => expect(screeningApiMock.listTasks).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: /刷新/ }));
    await waitFor(() => expect(screeningApiMock.listTasks).toHaveBeenCalledTimes(2));
    expect(mutateMock).toHaveBeenCalledWith('/api/v1/screening/stats');
  });

  it('绩效总览：统计看板渲染', async () => {
    setupSwr({
      '/api/v1/screening/stats': {
        data: {
          status: 'success',
          total_tasks: 10,
          evaluated_count: 8,
          avg_win_rate_1d: 60,
          avg_win_rate_3d: 55,
          avg_return_3d: 2.5,
          best_task: { win_rate_3d: 70, created_at: '2026-08-01T00:00:00Z' },
          recent_win_rate_3d: [45, 60, 75],
          weather_buckets: [{ status: 'sunny', label: '晴天', count: 3, win3d: 58 }],
        },
        error: undefined,
        isLoading: false,
      },
    });
    renderPanel();
    expect(await screen.findByText('已评测任务')).toBeInTheDocument();
    expect(screen.getByText('8')).toBeInTheDocument();
    expect(screen.getByText('60.0%')).toBeInTheDocument();
    expect(screen.getByText('+2.50%')).toBeInTheDocument();
    expect(screen.getByText(/最佳任务 3D 胜率/)).toBeInTheDocument();
    expect(screen.getByText('70%')).toBeInTheDocument();
    expect(screen.getByText('晴天')).toBeInTheDocument();
    expect(screen.getByText('(3次)')).toBeInTheDocument();
    expect(screen.getByLabelText('最近 10 次任务 3D 胜率趋势')).toBeInTheDocument();
    expect(screen.getByLabelText('45.0%')).toBeInTheDocument();
  });

  it('新建提示词：空名称/内容校验与保存', async () => {
    screeningApiMock.createPrompt.mockResolvedValue({ _id: 'p3', name: '动量', content: 'x', category: 'custom', is_active: true, is_system: false, sort_order: 1 });
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /新建/ }));
    expect(screen.getByText('新建自定义提示词')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    expect(screen.getByText('名称和内容不能为空')).toBeInTheDocument();
    expect(screeningApiMock.createPrompt).not.toHaveBeenCalled();

    fireEvent.change(screen.getByPlaceholderText('例如：高成长动量策略'), { target: { value: '动量策略' } });
    fireEvent.change(screen.getByPlaceholderText(/请筛选出近3年净利润/), { target: { value: '筛选高ROE个股' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(screeningApiMock.createPrompt).toHaveBeenCalledWith({
        name: '动量策略',
        content: '筛选高ROE个股',
        category: 'custom',
        is_active: true,
      }),
    );
    await waitFor(() => expect(screen.queryByText('新建自定义提示词')).not.toBeInTheDocument());
    expect(mutateMock).toHaveBeenCalledWith('/api/v1/screening/prompts');
  });

  it('新建提示词保存失败提示错误', async () => {
    screeningApiMock.createPrompt.mockRejectedValue(new Error('保存失败'));
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /新建/ }));
    fireEvent.change(screen.getByPlaceholderText('例如：高成长动量策略'), { target: { value: '策略A' } });
    fireEvent.change(screen.getByPlaceholderText(/请筛选出近3年净利润/), { target: { value: '内容B' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(screen.getByText('保存失败')).toBeInTheDocument());
  });

  it('复制并编辑提示词：updatePrompt 生效', async () => {
    screeningApiMock.updatePrompt.mockResolvedValue({ ...PROMPTS[0] });
    renderPanel();
    fireEvent.click(screen.getAllByTitle('复制')[0]);
    expect(screen.getByText('新建自定义提示词')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('例如：高成长动量策略')).toHaveValue('妖股首板 (副本)');
    fireEvent.click(screen.getByRole('button', { name: '取消' }));
    expect(screen.queryByText('新建自定义提示词')).not.toBeInTheDocument();

    fireEvent.click(screen.getAllByTitle('编辑')[0]);
    expect(screen.getByText('编辑提示词')).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText(/请筛选出近3年净利润/), { target: { value: '更新后的指令' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() =>
      expect(screeningApiMock.updatePrompt).toHaveBeenCalledWith('p1', expect.objectContaining({ content: '更新后的指令' })),
    );
    expect(mutateMock).toHaveBeenCalledWith('/api/v1/screening/prompts');
  });

  it('切换启用状态调用 updatePrompt', async () => {
    screeningApiMock.updatePrompt.mockResolvedValue({ ...PROMPTS[0] });
    renderPanel();
    const card = screen.getByText('妖股首板').closest('div[class*="rounded-xl"]') as HTMLElement;
    // 第一个按钮是下移，第二个是启用开关
    const buttons = within(card).getAllByRole('button');
    fireEvent.click(buttons[1]);
    await waitFor(() => expect(screeningApiMock.updatePrompt).toHaveBeenCalledWith('p1', { is_active: false }));
  });

  it('删除提示词：confirm 通过后删除并刷新', async () => {
    screeningApiMock.deletePrompt.mockResolvedValue(undefined);
    renderPanel();
    fireEvent.click(screen.getByTitle('删除'));
    await waitFor(() => expect(screeningApiMock.deletePrompt).toHaveBeenCalledWith('p1'));
    expect(mutateMock).toHaveBeenCalledWith('/api/v1/screening/prompts');
  });

  it('删除提示词失败提示错误', async () => {
    screeningApiMock.deletePrompt.mockRejectedValue(new Error('删除失败'));
    renderPanel();
    fireEvent.click(screen.getByTitle('删除'));
    await waitFor(() => expect(screen.getByText('删除失败')).toBeInTheDocument());
  });

  it('上下移调整提示词顺序', async () => {
    screeningApiMock.reorderPrompts.mockResolvedValue(undefined);
    renderPanel();
    // 第一条记录点「下移」与第二条换位
    fireEvent.click(screen.getByTitle('下移'));
    await waitFor(() => expect(screeningApiMock.reorderPrompts).toHaveBeenCalledWith(['p2', 'p1']));
    // 调整失败提示错误
    screeningApiMock.reorderPrompts.mockRejectedValueOnce(new Error('排序失败'));
    fireEvent.click(screen.getByTitle('上移'));
    await waitFor(() => expect(screen.getByText('排序失败')).toBeInTheDocument());
  });

  it('导出提示词配置 JSON', async () => {
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: '导出配置' }));
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled());
    expect(HTMLAnchorElement.prototype.click).toHaveBeenCalled();
  });

  it('导入提示词配置：合法 JSON 创建非系统提示词', async () => {
    screeningApiMock.createPrompt.mockResolvedValue({ _id: 'p9', name: '导入', content: 'c', category: 'custom', is_active: true, is_system: false, sort_order: 0 });
    renderPanel();
    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(
      [
        JSON.stringify([
          { name: '导入A', content: '指令A', category: 'custom', sort_order: 2, is_system: false },
          { name: '系统内置', content: '跳过', category: 'system', sort_order: 0, is_system: true },
        ]),
      ],
      'prompts.json',
      { type: 'application/json' },
    );
    fireEvent.change(fileInput, { target: { files: [file] } });
    await waitFor(() => expect(screeningApiMock.createPrompt).toHaveBeenCalledTimes(1));
    expect(screeningApiMock.createPrompt).toHaveBeenCalledWith({
      name: '导入A',
      content: '指令A',
      category: 'custom',
      sort_order: 2,
    });
    expect(mutateMock).toHaveBeenCalledWith('/api/v1/screening/prompts');
  });

  it('导入提示词配置：非法 JSON 提示错误', async () => {
    renderPanel();
    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(['{bad json'], 'prompts.json', { type: 'application/json' });
    fireEvent.change(fileInput, { target: { files: [file] } });
    // 导入错误应如实显示自己的文案，而不是被张冠李戴成「加载提示词失败」
    await waitFor(() => expect(screen.getByText('文件格式不正确，请导入合法 JSON')).toBeInTheDocument());
    expect(screen.queryByText('加载提示词失败')).not.toBeInTheDocument();
    expect(screeningApiMock.createPrompt).not.toHaveBeenCalled();
  });

  it('模型选择器：选择后生效', async () => {
    screeningApiMock.execute.mockResolvedValue({ task_id: 'taskE' });
    renderPanel();
    fireEvent.click(screen.getByText('系统默认（自动分配）'));
    fireEvent.click(screen.getByText('DeepSeek V4 Flash（快速）'));
    fireEvent.click(screen.getByRole('button', { name: /开始筛选/ }));
    await waitFor(() => expect(screeningApiMock.execute).toHaveBeenCalled());
    await waitFor(() => expect(sseCallCount()).toBe(1));
    const args = screeningApiMock.execute.mock.calls[0];
    expect(args[1]).toBe('deepseek/deepseek-v4-flash');
  });

  it('天气接口异常时仍可启动（weather 参数为 undefined）', async () => {
    // swr 层无天气数据时，execute 的 weather 参数应为 undefined
    setupSwr({ '/api/v1/weather/current': { data: undefined, error: undefined, isLoading: false } });
    screeningApiMock.execute.mockResolvedValue({ task_id: 'taskW' });
    renderPanel();
    fireEvent.click(screen.getByRole('button', { name: /开始筛选/ }));
    await waitFor(() => expect(screeningApiMock.execute).toHaveBeenCalled());
    const args = screeningApiMock.execute.mock.calls[0];
    expect(args[2]).toBeUndefined();
    await waitFor(() => expect(sseCallCount()).toBe(1));
  });
});
