import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { klineApi } from '../../../api/kline';
import { AgentTradingScene } from '../AgentTradingScene';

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
 * 1) 必须挂载一张带无障碍描述的 canvas（这是纯绘制组件唯一的可测 DOM 契约）；
 * 2) jsdom 没有 2D 上下文时不得抛错 —— 首页不能让仪表盘因为装饰性动画而白屏；
 * 3) 挂载后必须按上证指数日线口径请求真实行情，接口失败/空数据时静默回退演示序列；
 * 4) 10 个 Agent 单元的状态、启停与调试入口必须可用，总开关关闭时不得继续轮询。
 */
describe('AgentTradingScene', () => {
  let getContextSpy: ReturnType<typeof vi.spyOn>;

  /**
   * 等待首轮 Agent 请求落地：既让控制台进入稳定态，也顺带冲掉未包裹的
   * 异步 setState，避免整份用例被 act(...) 警告刷屏。
   */
  const settle = async (expected: RegExp = /10\/10 正常/) => {
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Agent 控制台/ })).toHaveTextContent(expected);
    });
  };

  beforeEach(() => {
    // jsdom 未实现 canvas 2D，显式返回 null，避免 "Not implemented" 噪声
    getContextSpy = vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
    monitorMocks.getAgents.mockResolvedValue(monitorMocks.catalog);
    monitorMocks.toggle.mockImplementation(async (key: string, enabled: boolean) => ({ key, enabled }));
  });

  afterEach(() => {
    getContextSpy.mockRestore();
    vi.clearAllMocks();
  });

  it('renders an accessible canvas scene', async () => {
    render(<AgentTradingScene />);
    await settle();

    const canvas = screen.getByRole('img', {
      name: /智能体盯盘大屏/,
    }) as HTMLCanvasElement;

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

  it('keeps the operator badge in the canvas and leaves a single hub chip in the DOM', async () => {
    render(
      <AgentTradingScene
        operatorName="breeze"
        operatorTier="授权用户"
        operatorBinding="本机已绑定 · 8668"
      />,
    );
    await settle();

    // 账号铭牌只画在人物头顶的 canvas 帧里，右下角不再叠一份同名卡片（避免「高级用户 高级用户」重复）
    expect(screen.queryByText('breeze')).not.toBeInTheDocument();
    expect(screen.queryByText('授权用户')).not.toBeInTheDocument();
    expect(screen.queryByText('本机已绑定 · 8668')).not.toBeInTheDocument();
    // 右下角常驻叠层只保留一个推理中枢状态胶囊
    expect(screen.getByText(/推理中枢 · /)).toBeInTheDocument();
  });

  it('exposes all ten agent units in the console', async () => {
    render(<AgentTradingScene />);

    const header = await screen.findByRole('button', { name: /Agent 控制台/ });
    await waitFor(() => {
      expect(header).toHaveTextContent('10/10 正常');
    });

    fireEvent.click(header);

    expect(screen.getByText('大盘')).toBeInTheDocument();
    expect(screen.getByText('OHLC')).toBeInTheDocument();
    expect(screen.getByText('校验')).toBeInTheDocument();
  });

  it('folds every module into one canvas panel until the user opens it', async () => {
    render(
      <AgentTradingScene
        workbench={<div data-testid="scene-workbench-content">中枢与系统控制</div>}
      />,
    );
    await settle();

    // 默认收拢：工作台只在画布右下角露出一枚 HUD 胶囊，面板常驻但不占位。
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

  it('opens an agent page inside the same canvas when a node is clicked', async () => {
    render(<AgentTradingScene />);
    await settle();

    const canvas = screen.getByRole('img');
    vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue({
      width: 1280,
      height: 560,
      left: 0,
      top: 0,
      right: 1280,
      bottom: 560,
      x: 0,
      y: 0,
      toJSON: () => '',
    } as DOMRect);

    // 环上第一个节点「大盘」位于虚拟坐标 (1000, 140)。
    fireEvent.click(canvas, { clientX: 1000, clientY: 140 });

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

    // 按钮展示操作而非状态，避免被误读为「全部停用」
    const toggleButton = screen.getByRole('button', { name: '大盘已启用，点击停用' });
    expect(toggleButton).toHaveTextContent('点击停用');
    // 方向单元展示对 OHLC 收盘漂移的定量贡献
    expect(screen.getByText(/票权 20% · 对OHLC \+0\.08%/)).toBeInTheDocument();
    // OHLC 单元展示 Kronos 模型参考的混合校准信息
    expect(screen.getByText(/Kronos 校准 \+1\.20% · 权重 25%/)).toBeInTheDocument();
    fireEvent.click(toggleButton);

    await waitFor(() => {
      expect(monitorMocks.toggle).toHaveBeenCalledWith('market', false);
    });
    expect(monitorMocks.toggle).toHaveBeenCalledTimes(1);
  });

  it('stops at the console when the module is disabled by config', async () => {
    monitorMocks.getAgents.mockResolvedValue(monitorMocks.disabledCatalog);

    render(<AgentTradingScene />);

    await waitFor(() => {
      expect(screen.getByText(/Agent 模块已按配置停用/)).toBeInTheDocument();
    });
    // 总开关关闭后不再请求链路接口，避免持续打 404
    const { monitorAgentsApi } = await import('../../../api/monitorAgents');
    expect(monitorAgentsApi.run).not.toHaveBeenCalled();
  });
});
