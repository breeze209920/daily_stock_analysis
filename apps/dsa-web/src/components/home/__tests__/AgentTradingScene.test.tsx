import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { klineApi } from '../../../api/kline';
import { HUB_ROUTES } from '../hubRoutes';
import { AGENT_NODE_GEOMETRY, HUB_TAB_RECTS, ROUTE_CHIPS } from '../agentSceneRenderer';
import { formatForecastTextFromRun } from '../agentSceneData';
import { AgentTradingScene, barsToScene, forecastFromRun } from '../AgentTradingScene';

// 单测不触网：行情接口统一返回空 bars，组件应保持演示序列而不抛错。
vi.mock('../../../api/kline', () => ({
  klineApi: {
    getMultiPeriodKLine: vi.fn().mockResolvedValue({
      stockCode: 'SH000001',
      periods: [{ period: 'day', bars: [] }],
    }),
  },
}));

// 自动验收状态区同样不触网：返回两模块全绿的稳定替身。
vi.mock('../../../api/acceptance', () => ({
  acceptanceApi: {
    getStatus: vi.fn().mockResolvedValue({
      modules: [
        {
          module: 'market_ledger', label: '全市场台账', status: 'ok',
          checkedAt: '2026-10-28T20:00:00', summary: '10 项：10 通过 / 0 告警 / 0 未通过',
          passed: 10, warn: 0, fail: 0, total: 10, checks: [], metrics: {}, running: false,
          lastRunAt: null, lastRunId: null, repairs: [],
        },
        {
          module: 'next_day_prediction', label: '下一交易日预测', status: 'ok',
          checkedAt: '2026-10-28T20:00:00', summary: '10 项：10 通过 / 0 告警 / 0 未通过',
          passed: 10, warn: 0, fail: 0, total: 10, checks: [], metrics: {}, running: false,
          lastRunAt: null, lastRunId: null, repairs: [],
        },
      ],
      running: [],
      scheduler: { startedAt: '2026-10-28T09:00:00', tickSeconds: 600, alive: true, enabled: true },
      auditDir: 'data/acceptance',
      checkedAt: '2026-10-28T20:00:00',
    }),
    run: vi.fn().mockResolvedValue({ module: 'all', started: [] }),
    getAudit: vi.fn().mockResolvedValue([]),
  },
}));

/**
 * 路由中枢状态必须 mock：hook 会批量探测 16 个真实端点，
 * jsdom 下 axios 会发真实请求把 vitest 拖挂（与 useMonitorAccumulation 同坑）。
 * 这里给出稳定「全在线」替身，画布 / DOM 矩阵断言才有确定性。
 */
const hubRouteMocks = vi.hoisted(() => {
  const refresh = vi.fn();
  const statuses: Record<string, string> = {};
  // 不在此处 import HUB_ROUTES（hoisted 工厂无法引用外部模块），直接按注册顺序给全在线
  const keys = [
    'home', 'chat', 'screening', 'decision-signals', 'ipo',
    'portfolio', 'sim', 'playbook', 'alerts', 'robot-dashboard', 'workflows',
    'backtest', 'usage', 'notepad', 'tools', 'settings', 'server-files',
  ];
  for (const key of keys) statuses[key] = key === 'backtest' || key === 'server-files' ? 'registered' : 'ok';
  const probed = keys.filter((key) => statuses[key] === 'ok').length;
  const value = {
    statuses,
    latencyMs: Object.fromEntries(keys.map((key: string) => [key, 12])),
    summary: {
      total: keys.length, probed, online: probed, degraded: 0, offline: 0,
      ratio: 1, hasResult: true,
    },
    checkedAt: 1_766_000_000_000,
    loading: false,
    refresh,
    staticMode: false,
  };
  return { refresh, value };
});

vi.mock('../useHubRouteStatus', () => ({
  useHubRouteStatus: () => hubRouteMocks.value,
}));

/** 中枢长连接：默认在线，便于分别断言右上角状态条的正常态与异常态。 */
const hubMocks = vi.hoisted(() => ({
  value: { status: 'online' as string, weather: null, capabilities: null },
}));

vi.mock('../../../contexts/ReasoningHubContext', () => ({
  reasoningHubStatusLabel: (status: string) => (
    ({ online: '在线', offline: '离线', connecting: '握手中' } as Record<string, string>)[status] ?? '未知'
  ),
  useOptionalReasoningHub: () => hubMocks.value,
}));

const navigateMock = vi.hoisted(() => vi.fn());
vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return { ...actual, useNavigate: () => navigateMock };
});

/**
 * Agent 链路的测试替身：10 个单元全部正常，共识偏多。
 * 用 `vi.hoisted` 共享同一份数据，便于单测里临时改成「总开关关闭」。
 */
const monitorMocks = vi.hoisted(() => {
  const keys: Array<[string, string]> = [
    ['market', '大盘'],
    ['capital', '资金'],
    ['sentiment', '情绪'],
    ['breadth', '盘面'],
    ['factor', '因子'],
    ['scenario', '情景'],
    ['kline', 'K线'],
    ['consensus', '共识'],
    ['ohlc', 'OHLC'],
    ['validator', '校验'],
  ];
  const registry = keys.map(([key, label], index) => ({
    key,
    label,
    dimension: key,
    description: '',
    weight: 0.1,
    directional: true,
    minBars: 20,
    enabled: true,
    runOrder: index,
    prerequisites: [],
  }));
  const agents = keys.map(([key, label]) => ({
    key,
    label,
    dimension: key,
    status: 'ok' as const,
    score: 52,
    bias: 'bullish' as const,
    confidence: 0.6,
    weight: 0.1,
    features: { score: 52 },
    payload: {},
    notes: [],
    error: null,
    elapsedMs: 12,
  }));
  return {
    catalog: { masterEnabled: true, agents: registry },
    disabledCatalog: { masterEnabled: false, agents: registry },
    run: {
      schemaVersion: 1,
      code: 'SH000001',
      asOf: '2026-10-28',
      source: 'akshare',
      generatedAt: '2026-10-28T15:00:00',
      marketCode: null,
      agents,
      consensus: {
        score: 52,
        bias: 'bullish' as const,
        tiltPct: 4,
        agreement: 0.8,
        participation: 7,
        votes: [],
        riskFlags: [],
      },
      ohlc: {
        open: 3300,
        high: 3350,
        low: 3280,
        close: 3330,
        optimizer: {
          contributions: [
            { key: 'market', label: '大盘', weight_share: 0.2, drift_pct: 0.08 },
          ],
          kronos_reference: { applied: true, weight: 0.25, change_pct: 1.2, target_date: '2026-10-29' },
        },
      },
      validation: { verdict: 'pass' as const, issues: [], warnings: [], checks: {} },
      summary: {
        total: 10,
        ok: 10,
        skipped: 0,
        insufficient: 0,
        error: 0,
        verdict: 'pass' as const,
        overall: 'ok' as const,
        bias: 'bullish' as const,
        score: 52,
        confidence: 0.6,
      },
      registry,
    },
    getAgents: vi.fn(),
    toggle: vi.fn(),
  };
});

vi.mock('../../../api/monitorAgents', () => ({
  monitorAgentsApi: {
    getAgents: monitorMocks.getAgents,
    run: vi.fn(async () => monitorMocks.run),
    runSingle: vi.fn(),
    toggle: monitorMocks.toggle,
  },
}));

/**
 * 首页大屏场景的回归点：
 * 1) 必须挂载一张带无障碍描述的 canvas（纯绘制组件唯一的可测 DOM 契约）；
 * 2) jsdom 没有 2D 上下文时不得抛错 —— 首页不能让仪表盘因为装饰性动画而白屏；
 * 3) 挂载后必须按上证指数日线口径请求真实行情，接口失败/空数据时静默回退演示序列；
 * 4) 10 个 Agent 单元的状态、启停与调试入口必须可用，总开关关闭时不得继续轮询；
 * 5) 中枢里必须登记全部真实路由接口，点击节点 / 列表项都能打开对应路由。
 */
describe('AgentTradingScene', () => {
  let getContextSpy: ReturnType<typeof vi.spyOn>;

  const settle = async (expected: RegExp = /10\/10 正常/) => {
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Agent 控制台/ })).toHaveTextContent(expected);
    });
  };

  /** 让 canvas 的 getBoundingClientRect 对齐 1280×560 虚拟坐标，点击命中才可复现。 */
  const alignCanvas = () => {
    const canvas = screen.getByRole('img');
    vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue({
      width: 1280, height: 560, left: 0, top: 0, right: 1280, bottom: 560,
      x: 0, y: 0, toJSON: () => '',
    } as DOMRect);
    return canvas;
  };

  beforeEach(() => {
    getContextSpy = vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
    monitorMocks.getAgents.mockResolvedValue(monitorMocks.catalog);
    monitorMocks.toggle.mockImplementation(async (key: string, enabled: boolean) => ({ key, enabled }));
    navigateMock.mockClear();
    hubRouteMocks.refresh.mockClear();
    // 每个用例都从「中枢在线 + 路由全绿」起步，避免异常态用例污染后续断言
    hubMocks.value.status = 'online';
    hubRouteMocks.value.summary.degraded = 0;
    hubRouteMocks.value.summary.offline = 0;
  });

  afterEach(() => {
    getContextSpy.mockRestore();
    vi.clearAllMocks();
  });

  it('renders an accessible canvas scene', async () => {
    render(<AgentTradingScene />);
    await settle();

    const canvas = screen.getByRole('img', { name: /智能体盯盘大屏/ }) as HTMLCanvasElement;
    expect(canvas).toBeInTheDocument();
    expect(canvas.tagName).toBe('CANVAS');
  });

  it('degrades quietly without a 2d context', async () => {
    expect(() => render(<AgentTradingScene />)).not.toThrow();
    await settle();
    expect(screen.getByRole('img')).toBeInTheDocument();
    expect(getContextSpy).toHaveBeenCalledWith('2d');
  });

  it('accepts an extra className on the frame', async () => {
    const { container } = render(<AgentTradingScene className="custom-scene" />);
    await settle();
    expect(container.firstElementChild).toHaveClass('custom-scene');
  });

  it('requests real index daily bars on mount', async () => {
    render(<AgentTradingScene />);
    await waitFor(() => {
      expect(klineApi.getMultiPeriodKLine).toHaveBeenCalledWith('SH000001', {
        periods: ['day'],
        withAnnotations: false,
        fast: true,
        fullHistory: true,
      });
    });
    await settle();
  });

  it('labels daily history with the API-reported provider instead of claiming real-time AKSHARE', () => {
    const scene = barsToScene(
      [{ date: '2026-10-28', open: 10, high: 11, low: 9, close: 10.5, volume: 100 }],
      'SH000001',
      '上证指数',
      'local_sqlite_full+remote_tail',
    );

    expect(scene?.subtitle).toBe('1D · 日线');
    expect(scene?.realData).toBe(true);
    expect(scene?.asOfDate).toBe('2026-10-28');
    expect(scene?.sourceLabel).toBe('日线来源 · local_sqlite_full+remote_tail · 截至 2026-10-28');
  });

  it('filters malformed historical OHLC bars before drawing the scene', () => {
    const scene = barsToScene([
      { date: '2026-10-27', open: 10, high: 9, low: 8, close: 10, volume: 5 },
      { date: '2026-10-28', open: Number.NaN, high: 11, low: 9, close: 10, volume: 5 },
      { date: '2026-10-26', open: 10, high: 11, low: 9, close: 10.5, volume: -2 },
    ]);

    expect(scene?.candles).toHaveLength(1);
    expect(scene?.asOfDate).toBe('2026-10-26');
    expect(scene?.candles[0].v).toBe(0);
    expect(barsToScene([
      { date: '2026-10-27', open: 10, high: 9, low: 8, close: 10, volume: 5 },
    ])).toBeNull();
  });

  it('sorts valid daily bars chronologically before drawing the market scene', () => {
    const scene = barsToScene([
      { date: '2026-10-28', open: 10.2, high: 10.4, low: 10.1, close: 10.3, volume: 300 },
      { date: '2026-10-26', open: 10.0, high: 10.2, low: 9.9, close: 10.1, volume: 100 },
      { date: '2026-10-27', open: 10.1, high: 10.3, low: 10.0, close: 10.2, volume: 200 },
    ]);

    expect(scene?.candles.map((candle) => candle.c)).toEqual([10.1, 10.2, 10.3]);
    expect(scene?.asOfDate).toBe('2026-10-28');
  });

  it('shows only positive, internally consistent OHLC forecasts that are not rejected', () => {
    const valid = forecastFromRun({
      ...monitorMocks.run,
      ohlc: { open: 10, high: 11, low: 9, close: 10.5 },
    });
    const invalidOrder = forecastFromRun({
      ...monitorMocks.run,
      ohlc: { open: 10, high: 9.5, low: 9, close: 10.5 },
    });
    const invalidPrice = forecastFromRun({
      ...monitorMocks.run,
      ohlc: { open: 10, high: 11, low: 0, close: 10.5 },
    });
    const rejected = forecastFromRun({
      ...monitorMocks.run,
      validation: { verdict: 'reject', issues: ['bad_ohlc'], warnings: [], checks: {} },
      ohlc: { open: 10, high: 11, low: 9, close: 10.5 },
    });

    expect(valid).toEqual({ o: 10, h: 11, l: 9, c: 10.5, v: 0 });
    expect(formatForecastTextFromRun({
      ...monitorMocks.run,
      ohlc: { open: 10, high: 11, low: 9, close: 10.5 },
    })).toBe('OHLC 10.00/11.00/9.00/10.50');
    expect(formatForecastTextFromRun({
      ...monitorMocks.run,
      validation: { verdict: 'reject', issues: ['bad_ohlc'], warnings: [], checks: {} },
      ohlc: { open: 10, high: 11, low: 9, close: 10.5 },
    })).toBeNull();
    expect(invalidOrder).toBeNull();
    expect(invalidPrice).toBeNull();
    expect(rejected).toBeNull();
  });

  it('exposes a validated forecast in the console and canvas accessible name', async () => {
    render(<AgentTradingScene />);
    await settle();

    expect(screen.getByText('OHLC 3300.00/3350.00/3280.00/3330.00')).toBeInTheDocument();
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('OHLC 3300.00/3350.00/3280.00/3330.00');
  });

  it('keeps the operator badge in the canvas and leaves a single hub chip in the DOM', async () => {
    render(
      <AgentTradingScene
        operatorName="breeze"
        operatorTier="授权用户"
        operatorBinding="本机已绑定 · 8668"
      />,
    );
    await settle();

    expect(screen.queryByText('breeze')).not.toBeInTheDocument();
    expect(screen.queryByText('授权用户')).not.toBeInTheDocument();
    expect(screen.queryByText('本机已绑定 · 8668')).not.toBeInTheDocument();
    expect(screen.getByText(/推理中枢 · /)).toBeInTheDocument();
  });

  it('exposes all ten agent units in the console', async () => {
    render(<AgentTradingScene />);
    const header = await screen.findByRole('button', { name: /Agent 控制台/ });
    await waitFor(() => expect(header).toHaveTextContent('10/10 正常'));
    fireEvent.click(header);

    expect(screen.getByText('大盘')).toBeInTheDocument();
    expect(screen.getByText('OHLC')).toBeInTheDocument();
    expect(screen.getByText('校验')).toBeInTheDocument();
  });

  it('folds every module into one canvas panel until the user opens it', async () => {
    render(
      <AgentTradingScene workbench={<div data-testid="scene-workbench-content">中枢与系统控制</div>} />,
    );
    await settle();

    const openEntry = screen.getByTestId('scene-workbench-open');
    const panel = screen.getByTestId('scene-workbench-panel');
    const closeEntry = screen.getByTestId('scene-workbench-close');
    expect(openEntry).toHaveAttribute('aria-expanded', 'false');
    expect(closeEntry).toHaveAttribute('aria-expanded', 'false');
    await waitFor(() => expect(openEntry).toHaveTextContent('Agent 10/10 正常'));
    expect(screen.getByTestId('scene-workbench-content')).toBeInTheDocument();
    expect(panel).toHaveClass('absolute', 'inset-0');

    fireEvent.click(openEntry);
    expect(screen.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(screen.getByTestId('scene-workbench-close'));
    expect(screen.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'false');
  });

  it('honours a page-controlled expand state', async () => {
    render(<AgentTradingScene workbench={<div>中枢</div>} workbenchOpen />);
    expect(screen.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('scene-workbench-panel')).toHaveClass('visible');
    await settle();
  });

  it('opens an agent page inside the same canvas when a node is clicked in Agent view', async () => {
    render(<AgentTradingScene />);
    await settle();
    const canvas = alignCanvas();

    // 默认停在「路由中枢」视图，先切到「Agent 链路」tab，再点环上第一个节点「大盘」。
    const agentsTab = HUB_TAB_RECTS.find((tab) => tab.view === 'agents');
    expect(agentsTab).toBeTruthy();
    fireEvent.click(canvas, { clientX: agentsTab!.x + 10, clientY: agentsTab!.y + 10 });

    const geom = AGENT_NODE_GEOMETRY[0];
    fireEvent.click(canvas, { clientX: geom.x, clientY: geom.y });

    const page = screen.getByTestId('scene-agent-page');
    expect(page).toBeInTheDocument();
    expect(page).toHaveTextContent('大盘');

    fireEvent.click(screen.getByTestId('scene-agent-back'));
    expect(screen.queryByTestId('scene-agent-page')).toBeNull();
  });

  it('toggles a single agent without touching the others', async () => {
    render(<AgentTradingScene />);
    const header = await screen.findByRole('button', { name: /Agent 控制台/ });
    await waitFor(() => expect(header).toHaveTextContent('10/10 正常'));
    fireEvent.click(header);

    const toggleButton = screen.getByRole('button', { name: '大盘已启用，点击停用' });
    expect(toggleButton).toHaveTextContent('点击停用');
    expect(screen.getByText(/票权 20% · 对OHLC \+0\.08%/)).toBeInTheDocument();
    expect(screen.getByText(/Kronos 校准 \+1\.20% · 权重 25%/)).toBeInTheDocument();
    fireEvent.click(toggleButton);

    await waitFor(() => expect(monitorMocks.toggle).toHaveBeenCalledWith('market', false));
    expect(monitorMocks.toggle).toHaveBeenCalledTimes(1);
  });

  it('stops at the console when the module is disabled by config', async () => {
    monitorMocks.getAgents.mockResolvedValue(monitorMocks.disabledCatalog);
    render(<AgentTradingScene />);
    await waitFor(() => expect(screen.getByText(/Agent 模块已按配置停用/)).toBeInTheDocument());
    const { monitorAgentsApi } = await import('../../../api/monitorAgents');
    expect(monitorAgentsApi.run).not.toHaveBeenCalled();
  });

  it('registers every real route interface in the hub workbench', async () => {
    render(<AgentTradingScene />);
    await settle();

    const matrix = screen.getByTestId('scene-hub-route-matrix');
    expect(matrix).toBeInTheDocument();
    for (const route of HUB_ROUTES) {
      expect(screen.getByTestId(`scene-hub-route-${route.key}`)).toBeInTheDocument();
    }
    expect(matrix).toHaveTextContent('路由接口 · 中枢打通状态');
    expect(matrix).toHaveTextContent('/api/v1/dashboard/capabilities');
  });

  it('shows route interface details instead of duplicating page navigation', async () => {
    render(<AgentTradingScene />);
    await settle();

    const simRow = screen.getByTestId('scene-hub-route-sim');
    fireEvent.click(simRow.querySelector('button') as HTMLButtonElement);
    const detail = screen.getByTestId('scene-hub-route-detail');
    expect(detail).toHaveTextContent('/sim');
    expect(detail).toHaveTextContent('/api/v1/sim/account');
    expect(navigateMock).not.toHaveBeenCalled();
  });

  it('opens the workbench with route details when its canvas chip is clicked', async () => {
    render(<AgentTradingScene />);
    await settle();
    const canvas = alignCanvas();

    const chip = ROUTE_CHIPS[0];
    fireEvent.click(canvas, { clientX: chip.x + 8, clientY: chip.y + 8 });
    expect(screen.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('scene-hub-route-detail')).toHaveTextContent('/api/v1/dashboard/capabilities');
    expect(navigateMock).not.toHaveBeenCalled();
    expect(screen.queryByTestId('scene-agent-page')).toBeNull();
  });

  it('shows the route online summary on the workbench HUD', async () => {
    render(<AgentTradingScene />);
    await settle();
    await waitFor(() => {
      expect(screen.getByTestId('scene-workbench-open')).toHaveTextContent(/路由 \d+\/\d+ 在线/);
    });
  });

  it('pins the status HUD to the top-right empty band instead of over the animation', async () => {
    render(<AgentTradingScene />);
    await settle();

    const hud = screen.getByTestId('scene-status-hud');
    expect(hud).toHaveClass('absolute', 'right-3', 'top-2');
    expect(hud.className).not.toMatch(/bottom-/);
    // 两个在线标签合并进同一枚胶囊，不再各占一个圆角 pill
    const pill = screen.getByTestId('scene-status-pill');
    expect(pill).toContainElement(screen.getByTestId('scene-workbench-open'));
    expect(pill).toHaveTextContent(/推理中枢 · 在线/);
    expect(pill.className).toContain('border-primary/30');
    // 窄屏被 truncate 的完整状态仍可通过 aria / 主题化 data-tooltip 读到
    const open = screen.getByTestId('scene-workbench-open');
    expect(open.getAttribute('data-tooltip')).toContain('Agent 10/10 正常');
    expect(open.getAttribute('aria-label')).toContain('盯盘工作台');
    // 全绿时不渲染异常徽标
    expect(screen.queryByTestId('scene-status-attention')).not.toBeInTheDocument();
  });

  it('flags degraded routes in the corner and opens the workbench on click', async () => {
    hubRouteMocks.value.summary.degraded = 2;
    render(<AgentTradingScene />);
    await settle();

    const flag = screen.getByTestId('scene-status-attention');
    expect(flag).toHaveTextContent('异常 2');
    expect(screen.getByTestId('scene-status-pill').className).toContain('border-amber-500/45');
    fireEvent.click(flag);
    expect(screen.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'true');
  });

  it('flags an offline hub link in the corner chip', async () => {
    hubMocks.value.status = 'offline';
    render(<AgentTradingScene />);
    await settle();

    expect(screen.getByTestId('scene-status-attention')).toHaveTextContent('离线');
    expect(screen.getByText(/推理中枢 · /)).toBeInTheDocument();
  });

  it('offers keyboard equivalents for interactive canvas targets (view tabs / routes / agents)', async () => {
    render(<AgentTradingScene />);
    await settle();

    expect(screen.getByTestId('scene-keyboard-controls')).toHaveClass('sr-only');

    // 视图切换 tab：键盘按钮与画布点击等价
    fireEvent.click(screen.getByTestId('scene-keyboard-view-agents'));
    expect(screen.getByTestId('scene-keyboard-view-agents')).toHaveAttribute('aria-pressed', 'true');

    // Agent 节点：选中单元即打开单元页
    fireEvent.change(screen.getByTestId('scene-keyboard-agent-select'), { target: { value: 'ohlc' } });
    expect(screen.getByTestId('scene-agent-page')).toHaveTextContent('OHLC');
    fireEvent.click(screen.getByTestId('scene-agent-back'));
    expect(screen.queryByTestId('scene-agent-page')).toBeNull();

    // 路由节点：选中路由 = 写入详情并展开工作台
    fireEvent.click(screen.getByTestId('scene-keyboard-view-routes'));
    fireEvent.change(screen.getByTestId('scene-keyboard-route-select'), {
      target: { value: HUB_ROUTES[0].key },
    });
    expect(screen.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('scene-hub-route-detail')).toHaveTextContent(HUB_ROUTES[0].path);
  });
});
