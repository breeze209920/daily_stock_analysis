/**
 * 资金管理（模拟盘）集成测试
 *
 * 覆盖两类修复的端到端链路：
 *   A. 标题可见性回归
 *      根因是 Tailwind 主题颜色令牌 `base` 与内置字号工具 `text-base` 撞名，
 *      生成 `.text-base{color:hsl(var(--background))}`，使 `md:text-base` 的文字被染成背景色。
 *      → 这里直接对 tailwind 配置做「颜色 / 字号令牌不得同名」守卫，并断言标题元素自身
 *        使用 text-foreground + md:text-base 且不再挂内联 text-shadow hack。
 *   B. 持仓与自动 / 人工操盘对齐接入
 *      → 组件 + 真实全局预警日志 store + 实时行情 hook 入参联动：
 *        · 自动候选也纳入实时行情订阅（候选行显示实时价而非快照收盘价）
 *        · 持仓信号 / 新成交写入「今日风控预警日志」，并在个股栏日志组件中展示（跨模块）
 */
import React, { useEffect } from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { SWRConfig, useSWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FundManagementPanel } from '../FundManagementPanel';
import { HeaderAlertTicker } from '../../../pages/home/HeaderAlertTicker';
import { useAlertLogStore } from '../../../stores/alertLogStore';
import { HEADER_LOG_VISIBLE_KEY } from '../../../utils/persistedFlag';

const {
  getAccountMock,
  listPositionsMock,
  listOrdersMock,
  getAutoStatusMock,
  quotesStore,
  codesRef,
  calcSignalMock,
} = vi.hoisted(() => ({
  getAccountMock: vi.fn(),
  listPositionsMock: vi.fn(),
  listOrdersMock: vi.fn(),
  getAutoStatusMock: vi.fn(),
  /** 行情快照 + 订阅者：pushQuotes() 模拟一次 WS 推送并驱动订阅组件重渲染 */
  quotesStore: {
    value: new Map<string, unknown>(),
    listeners: new Set<(q: Map<string, unknown>) => void>(),
  },
  codesRef: { value: [] as string[] },
  calcSignalMock: vi.fn(() => null as unknown),
}));

vi.mock('../../../api/sim', () => ({
  simApi: {
    getAccount: getAccountMock,
    listPositions: listPositionsMock,
    listOrders: listOrdersMock,
    getAutoStatus: getAutoStatusMock,
  },
}));

vi.mock('../../../hooks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../hooks')>();
  const ReactModule = await import('react');
  return {
    ...actual,
    // 响应式行情 mock：WS 推送（quotesStore 通知）后订阅组件会重新渲染
    useRealtimeQuotesBatch: (codes: string[]) => {
      codesRef.value = codes;
      const [quotes, setQuotes] = ReactModule.useState<Map<string, unknown>>(
        () => quotesStore.value,
      );
      ReactModule.useEffect(() => {
        quotesStore.listeners.add(setQuotes);
        return () => {
          quotesStore.listeners.delete(setQuotes);
        };
      }, []);
      return { quotes, refresh: vi.fn() };
    },
  };
});

vi.mock('../../../hooks/useCapitalStrategy', () => ({
  useCapitalStrategy: () => ({
    strategy: {
      scale: 'MEDIUM',
      maxPositionPct: 40,
      t0BatchPct: 30,
      stopLossAtrMultiplier: 2,
      label: '中等资金',
    },
    saveStrategy: vi.fn(),
    DEFAULT_STRATEGIES: {},
  }),
}));

vi.mock('../../../utils/t0WatchlistSignal', () => ({
  calcT0WatchlistSignal: calcSignalMock,
}));

vi.mock('../../../utils/brokerBridge', () => ({
  getTradeBridge: () => ({
    channel: 'tonghuashun',
    capabilities: { label: '同花顺', supportsAutoWatch: false, supportsAutoTrade: false },
  }),
  TRADE_CHANNEL_TONGHUASHUN: 'tonghuashun',
}));

// 只挡 Modal / notification（用例关注的是标题可见性与行情联动），其余按真实导出透传：
// 原先"整体替换"会漏掉后来新增的导出（如 Typography），组件一 import 就整文件收集失败。
vi.mock('../../common', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../common')>();
  return {
    ...actual,
    Modal: () => null,
    notification: { success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() },
  };
});

// ── fixture ─────────────────────────────────────────────────────────────────

const BASE_DAY = new Date();

const isoToday = (hour: number, minute: number) => {
  const d = new Date(BASE_DAY);
  d.setHours(hour, minute, 0, 0);
  return d.toISOString();
};

const account = {
  id: 1,
  userId: 1,
  name: '模拟账户',
  mode: 'auto',
  status: 'active',
  note: '',
  initialCapital: 100000,
  cashAvailable: 50000,
  cashFrozen: 0,
  realizedPnl: 0,
};

const position = (over: Record<string, unknown> = {}) => ({
  id: 1,
  accountId: 1,
  symbol: '600519',
  name: '贵州茅台',
  market: 'SH',
  quantity: 200,
  availableQuantity: 200,
  frozenQuantity: 0,
  avgCost: 1600,
  lastPrice: 1650,
  marketValue: 330000,
  unrealizedPnl: 10000,
  pnlPct: 3.13,
  realizedPnl: 0,
  ...over,
});

const order = (over: Record<string, unknown> = {}) => ({
  id: 1,
  accountId: 1,
  symbol: '300503',
  name: '宏昌科技',
  market: 'SZ',
  side: 'sell',
  orderType: 'market',
  quantity: 100,
  limitPrice: 0,
  referencePrice: 51.63,
  quantityFilled: 100,
  avgFillPrice: 51.63,
  fee: 5,
  realizedPnl: -260.16,
  status: 'filled',
  source: 'auto',
  reason: '',
  errorMessage: '',
  createdAt: isoToday(9, 31),
  filledAt: isoToday(9, 31),
  ...over,
});

const candidate = (over: Record<string, unknown> = {}) => ({
  code: '600519',
  name: '贵州茅台',
  close: 1650,
  probabilityPct: 68.5,
  riskRewardRatio: 2.1,
  trendScore: 81.2,
  amountYi: 42.5,
  amplitudePct: 3.1,
  turnoverRate: 1.8,
  changePct: 1.25,
  riskLevel: '低',
  grade: 'A',
  score: 76.2,
  entryScore: 78,
  entryLabel: '买点已到',
  entryReasons: ['回踩 MA5'],
  reason: '量比放大 · 主力净流入',
  ...over,
});

const autoStatus = (over: Record<string, unknown> = {}) => ({
  enabled: true,
  running: true,
  startedAt: isoToday(9, 30),
  lastTickAt: isoToday(10, 0),
  lastSummary: '',
  tickSeconds: 60,
  strategy: {
    id: 1,
    accountId: 1,
    name: '全自动量化-稳健版',
    strategyType: 'momentum_follow',
    strategyLabel: '动量跟随',
    symbols: [],
    params: {},
    status: 'running',
    autoTrade: true,
    maxPositionPct: 20,
    stopLossPct: 0.08,
    takeProfitPct: 0.2,
    lastRunAt: null,
    lastSignal: '',
    errorMessage: '',
  },
  universeMode: 'auto',
  universeSize: 60,
  riskLimits: {},
  entryPolicy: {},
  exitPolicy: {},
  t0: {
    config: {
      enabled: false,
      highPct: 3,
      lowPct: -3,
      ratio: 0.5,
      minSpreadPct: 1,
      settlementHhmm: '14:50',
      maxRounds: 2,
    },
    stats: { rounds: 0, closed: 0, open: 0, expired: 0, success: 0, successRatePct: 0, totalPnl: 0 },
  },
  candidates: [],
  snapshot: { available: true, tradeDate: '2026-09-30', generatedAt: isoToday(8, 30), universeSize: 5000, dataSource: 'warehouse.duckdb' },
  ...over,
});

const quote = (symbol: string, price: number, changePct: number) => ({
  symbol,
  name: symbol,
  price,
  changePct,
  volume: 12345,
  amount: price * 12345,
  open: price,
  high: price,
  low: price,
  prevClose: price,
  updatedAt: isoToday(10, 0),
});

/** 资金管理面板 + 个股栏预警日志（共用真实 store），并暴露 SWR mutate 以驱动二次拉取 */
let capturedMutate: ((key: unknown) => Promise<unknown>) | undefined;

/** 在组件外定义回调，避免「组件内直接修改外部变量」 */
function handleMutateBind(mutate: unknown) {
  capturedMutate = mutate as (key: unknown) => Promise<unknown>;
}

const BindMutate: React.FC<{ mutate: unknown; onBind: (m: unknown) => void }> = ({ mutate, onBind }) => {
  useEffect(() => {
    onBind(mutate);
  }, [mutate, onBind]);
  return null;
};

const PanelWithAlertLogs: React.FC = () => {
  const { mutate } = useSWRConfig();
  return (
    <>
      <BindMutate mutate={mutate} onBind={handleMutateBind} />
      <FundManagementPanel />
      {/* 预警日志展示已迁至主页页眉，集成测试按新位置断言跨模块写入 */}
      <HeaderAlertTicker />
    </>
  );
};

const renderHarness = () =>
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <PanelWithAlertLogs />
    </SWRConfig>,
  );

// ── A. 标题可见性回归 ───────────────────────────────────────────────────────

/** Tailwind 默认字号刻度：这些名字会生成 .text-<key> 字号工具 */
const TAILWIND_DEFAULT_FONT_SIZES = [
  'xs', 'sm', 'base', 'lg', 'xl', '2xl', '3xl', '4xl', '5xl', '6xl', '7xl', '8xl', '9xl',
];

interface TailwindThemeLike {
  theme?: {
    extend?: {
      colors?: Record<string, unknown>;
      fontSize?: Record<string, unknown>;
      backgroundColor?: Record<string, unknown>;
    };
  };
}

describe('资金管理（模拟盘）集成 · 标题可见性回归', () => {
  it('主题颜色令牌不得与字号令牌同名（防止 text-base 被染成背景色）', async () => {
    // @ts-expect-error tailwind.config.js 无类型声明（allowJs=false），此处仅做配置断言
    const config = (await import('../../../../tailwind.config.js')).default as TailwindThemeLike;

    const fontSizeKeys = new Set([
      ...TAILWIND_DEFAULT_FONT_SIZES,
      ...Object.keys(config.theme?.extend?.fontSize ?? {}),
    ]);
    const colorKeys = Object.keys(config.theme?.extend?.colors ?? {});
    const collisions = colorKeys.filter((key) => fontSizeKeys.has(key));

    // 一旦出现同名令牌，Tailwind 会额外生成 .text-<key> 颜色工具，
    // 在响应式变体中覆盖 text-foreground，导致文字与背景同色而不可见。
    expect(collisions).toEqual([]);
  });

  it('bg-base 令牌仍保留（迁移到 backgroundColor 而非直接删除）', async () => {
    // @ts-expect-error tailwind.config.js 无类型声明（allowJs=false），此处仅做配置断言
    const config = (await import('../../../../tailwind.config.js')).default as TailwindThemeLike;

    expect(config.theme?.extend?.backgroundColor?.base).toBe('hsl(var(--background))');
  });

  it('标题使用 text-foreground + md:text-base，且未挂内联 text-shadow hack', async () => {
    getAccountMock.mockResolvedValue(account);
    listPositionsMock.mockResolvedValue([]);
    listOrdersMock.mockResolvedValue([]);
    getAutoStatusMock.mockResolvedValue(autoStatus());

    const { container } = render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <FundManagementPanel />
      </SWRConfig>,
    );

    const title = await screen.findByText('💰 资金管理（模拟盘）');
    expect(title.tagName).toBe('H3');
    expect(title.className).toContain('text-foreground');
    expect(title.className).toContain('md:text-base');
    expect(title.getAttribute('style')).toBeNull();
    expect(container).toBeTruthy();
  });
});

// ── B. 持仓 / 自动 / 人工 对齐接入 ──────────────────────────────────────────

describe('资金管理（模拟盘）集成 · 持仓与自动/人工对齐', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    quotesStore.value = new Map();
    codesRef.value = [];
    calcSignalMock.mockReturnValue(null);
    useAlertLogStore.setState({ logs: [] });
    // 页眉预警条默认折叠为摘要；跨模块用例校验日志条目文案，显式展开滚动条
    window.localStorage.setItem(HEADER_LOG_VISIBLE_KEY, 'true');
    capturedMutate = undefined;
    getAccountMock.mockResolvedValue(account);
    listPositionsMock.mockResolvedValue([]);
    listOrdersMock.mockResolvedValue([]);
    getAutoStatusMock.mockResolvedValue(autoStatus());
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.removeItem(HEADER_LOG_VISIBLE_KEY);
  });

  it('自动候选也订阅实时行情：候选行显示实时价而非快照收盘价', async () => {
    getAutoStatusMock.mockResolvedValue(autoStatus({ candidates: [candidate()] }));
    quotesStore.value = new Map([['600519', quote('600519', 1701.5, -1.8)]]);

    renderHarness();

    expect(await screen.findByText('自动量化操盘 · 持仓盈亏明细')).toBeInTheDocument();
    // 行情订阅范围 = 持仓 ∪ 自动候选
    expect(codesRef.value).toContain('600519');

    const row = (await screen.findByText('贵州茅台')).closest('tr');
    expect(row).not.toBeNull();
    // 实时价 1701.50 / 实时涨跌幅 -1.80%（而非候选快照 close=1650）
    expect(within(row as HTMLElement).getByText('1701.50')).toBeInTheDocument();
    expect(within(row as HTMLElement).getByText('-1.80%')).toBeInTheDocument();
    expect(screen.queryByText('1650.00')).not.toBeInTheDocument();
  });

  it('持仓信号写入「今日风控预警日志」，并在页眉滚动条中展示（跨模块）', async () => {
    listPositionsMock.mockResolvedValue([position()]);
    quotesStore.value = new Map([['600519', quote('600519', 10, 1.2)]]);
    calcSignalMock.mockReturnValue({
      action: 'BUY_T',
      label: '金叉买入信号',
      reason: '量价配合',
      entryHint: '回踩 MA5 入场',
    });

    renderHarness();

    // 信号 → 全局 store → 主页页眉滚动日志组件
    const ticker = await screen.findByTestId('header-alert-ticker');
    expect(within(ticker).getByText('预警')).toBeInTheDocument();
    expect(screen.getAllByText('贵州茅台 (600519)').length).toBeGreaterThan(0);
    expect(screen.getAllByText('交易信号').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/建议买入 1500 股 @ 10\.00/).length).toBeGreaterThan(0);
    // 交易明细行：价格 / 数量（滚动副本会渲染两份）
    expect(screen.getAllByText(/价 10\.00/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/量 1500/).length).toBeGreaterThan(0);
  });

  it('新成交按来源写入预警日志（人工单标注「人工」），并展示价格/数量/盈亏', async () => {
    listOrdersMock.mockResolvedValue([order({ id: 21, source: 'auto' })]);

    renderHarness();

    // 首次加载只做「已见」登记，不写日志。
    // 页眉预警浮窗的常驻开关在无日志时也会渲染 ticker 容器，故按「日志条目」判据，
    // 而非容器存在性——这样漂移前（无日志即不渲染）与漂移后（开关常驻）均成立。
    expect(await screen.findByText('宏昌科技')).toBeInTheDocument();
    expect(screen.queryByText(/自动卖出成交 100 股 @ 51\.63/)).not.toBeInTheDocument();

    // 二次拉取出现一笔新的人工成交 → 触发写入
    listOrdersMock.mockResolvedValue([
      order({ id: 22, symbol: '000001', name: '平安银行', side: 'sell', source: 'manual' }),
      order({ id: 21, source: 'auto' }),
    ]);
    await act(async () => {
      await capturedMutate?.(['sim-orders', 1]);
    });

    // 页眉滚动条内断言，避免与「今日成交明细」的方向徽标重名
    const ticker = await screen.findByTestId('header-alert-ticker');
    expect(within(ticker).getByText('预警')).toBeInTheDocument();
    expect(ticker).not.toBeNull();
    expect(within(ticker).getAllByText('平安银行 (000001)').length).toBeGreaterThan(0);
    expect(within(ticker).getAllByText('卖出').length).toBeGreaterThan(0);
    expect(within(ticker).getAllByText(/人工卖出成交 100 股 @ 51\.63/).length).toBeGreaterThan(0);
    // 明细行以「盈亏」开头（消息里也含「已实现盈亏」，故用行首锚定）
    expect(within(ticker).getAllByText(/^盈亏 -260\.16/).length).toBeGreaterThan(0);
  });

  it('自动 / 人工 成交分别统计，且持仓来源按最近成交归因到持仓盈亏明细表', async () => {
    listPositionsMock.mockResolvedValue([position()]);
    quotesStore.value = new Map([['600519', quote('600519', 1650, 1.2)]]);
    listOrdersMock.mockResolvedValue([
      order({
        id: 31,
        symbol: '600519',
        name: '贵州茅台',
        side: 'buy',
        source: 'auto',
        quantity: 200,
        quantityFilled: 200,
        avgFillPrice: 1600,
        realizedPnl: 0,
      }),
      order({ id: 32, symbol: '000001', name: '平安银行', side: 'sell', source: 'manual', quantityFilled: 200, avgFillPrice: 20, realizedPnl: -50 }),
    ]);

    renderHarness();

    // 自动：1 笔 / 成交额 320000.00（200×1600） / 已实现盈亏 0.00
    const autoCard = (await screen.findByText('自动操盘（量化策略下单）')).parentElement;
    expect(autoCard?.textContent).toContain('成交 1 笔');
    expect(autoCard?.textContent).toContain('成交额 320000.00');
    // 人工：1 笔 / 成交额 4000.00 / 已实现盈亏 -50.00
    const manualCard = screen.getByText('人工操盘（手动下单）').parentElement;
    expect(manualCard?.textContent).toContain('成交 1 笔');
    expect(manualCard?.textContent).toContain('成交额 4000.00');
    expect(manualCard?.textContent).toContain('已实现盈亏 -50.00');

    // 持仓来源归因：合并后的「持仓盈亏明细」表内，「已买入」行显示「自动」
    const heldRow = screen.getByText('已买入').closest('tr');
    expect(heldRow).not.toBeNull();
    expect(within(heldRow as HTMLElement).getByText('自动')).toBeInTheDocument();
    expect(screen.getAllByText('自动').length).toBeGreaterThanOrEqual(1);
  });
});

// ── C. 持仓盈亏明细打通（持仓 ∪ 候选 合并为单表） ───────────────────────────

/** 打通后「持仓盈亏明细」的 13 列表头（顺序即列对齐口径） */
const MERGED_HEADERS = [
  '个股',
  '来源',
  '状态',
  '现价',
  '涨跌幅',
  '成交量',
  '持仓/可用',
  '成本',
  '市值',
  '浮动盈亏',
  '盈亏%',
  '评分/概率',
  '依据',
];

/** 只渲染资金管理面板（不挂预警日志，便于表格断言） */
const renderPanelOnly = (props: Record<string, unknown> = {}) =>
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <FundManagementPanel {...props} />
    </SWRConfig>,
  );

/** 取一行的单元格文本；textContent 会拼接行内多个内联元素，故按实际渲染结果断言 */
const cellsOf = (row: HTMLElement) =>
  within(row)
    .getAllByRole('cell')
    .map((cell) => (cell.textContent || '').replace(/\s+/g, ' ').trim());

/**
 * 模拟一次 WebSocket 行情推送：替换行情快照并通知所有订阅组件（触发重新渲染）。
 * 用于验证「行情变动 → 行内容更新」的实时链路。
 */
const pushQuotes = (next: Map<string, unknown>) => {
  quotesStore.value = next;
  act(() => {
    quotesStore.listeners.forEach((notify) => notify(next));
  });
};

describe('资金管理（模拟盘）集成 · 持仓盈亏明细打通', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    quotesStore.value = new Map();
    codesRef.value = [];
    calcSignalMock.mockReturnValue(null);
    useAlertLogStore.setState({ logs: [] });
    capturedMutate = undefined;
    getAccountMock.mockResolvedValue(account);
    listPositionsMock.mockResolvedValue([]);
    listOrdersMock.mockResolvedValue([]);
    getAutoStatusMock.mockResolvedValue(autoStatus());
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('候选行补齐 13 列，持仓类列显示 --，且表头逐列对齐', async () => {
    getAutoStatusMock.mockResolvedValue(autoStatus({ candidates: [candidate()] }));
    quotesStore.value = new Map([['600519', quote('600519', 1701.5, -1.8)]]);

    renderPanelOnly();

    // 用状态徽标定位（个股名在成交明细中也可能出现）
    const row = (await screen.findByText('候选')).closest('tr') as HTMLElement;
    expect(row).not.toBeNull();

    const table = row.closest('table') as HTMLElement;
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((h) => (h.textContent || '').trim()),
    ).toEqual(MERGED_HEADERS);

    expect(cellsOf(row)).toEqual([
      '贵州茅台600519',
      '自动',
      '候选',
      '1701.50',
      '-1.80%',
      '1.23万',
      '--',
      '--',
      '--',
      '--',
      '--',
      '76.268.5%',
      '买点已到 · 量比放大 · 主力净流入',
    ]);
  });

  it('同一只个股同时命中持仓与候选时只保留一行（持仓优先）并标记已买入', async () => {
    listPositionsMock.mockResolvedValue([position()]);
    getAutoStatusMock.mockResolvedValue(autoStatus({ candidates: [candidate()] }));
    quotesStore.value = new Map([['600519', quote('600519', 1650, 1.2)]]);
    // 成交记到别的票，避免干扰「本表内唯一」的断言
    listOrdersMock.mockResolvedValue([order({ id: 41 })]);

    renderPanelOnly();

    const row = (await screen.findByText('已买入')).closest('tr') as HTMLElement;
    expect(cellsOf(row)[2]).toBe('已买入');
    // 候选行被持仓行覆盖 → 全页仅一处「贵州茅台」
    expect(screen.getAllByText('贵州茅台')).toHaveLength(1);
    expect(screen.queryByText('候选')).not.toBeInTheDocument();
  });

  it('已买入行按实时行情重算 市值 / 浮动盈亏 / 盈亏%', async () => {
    listPositionsMock.mockResolvedValue([position()]);
    quotesStore.value = new Map([['600519', quote('600519', 1701.5, -1.8)]]);
    listOrdersMock.mockResolvedValue([
      order({
        id: 51,
        symbol: '600519',
        name: '贵州茅台',
        side: 'buy',
        source: 'auto',
        quantity: 200,
        quantityFilled: 200,
        avgFillPrice: 1600,
        realizedPnl: 0,
      }),
    ]);

    renderPanelOnly();

    const row = (await screen.findByText('已买入')).closest('tr') as HTMLElement;
    expect(cellsOf(row)).toEqual([
      '贵州茅台600519',
      '自动',
      '已买入',
      '1701.50',
      '-1.80%',
      '1.23万',
      '200/200',
      '1600.00',
      '340300.00', // 1701.5 × 200
      '+20300.00', // 340300 - 320000
      '+6.34%',
      '--',
      '模拟盘持仓',
    ]);
  });

  it('人工买入的持仓在单表内标注「人工」来源', async () => {
    listPositionsMock.mockResolvedValue([position()]);
    quotesStore.value = new Map([['600519', quote('600519', 1650, 1.2)]]);
    listOrdersMock.mockResolvedValue([
      order({
        id: 61,
        symbol: '600519',
        name: '贵州茅台',
        side: 'buy',
        source: 'manual',
        quantityFilled: 200,
        quantity: 200,
        avgFillPrice: 1600,
        realizedPnl: 0,
      }),
    ]);

    renderPanelOnly();

    const row = (await screen.findByText('已买入')).closest('tr') as HTMLElement;
    expect(cellsOf(row)[1]).toBe('人工');
    // 「今日成交明细」的来源列同样标注「人工」，故全页共 2 处（口径一致）
    expect(screen.getAllByText('人工')).toHaveLength(2);
  });

  it('无持仓且无候选时展示合并后的空态', async () => {
    renderPanelOnly();

    expect(
      await screen.findByText(/暂无持仓或自动选股候选（可能自动操盘未启动、量化快照未就绪，或全部被风控过滤）。/),
    ).toBeInTheDocument();
  });

  it('存在候选时不再展示空态，且整块仅保留两张表（持仓盈亏明细 + 今日成交明细）', async () => {
    getAutoStatusMock.mockResolvedValue(autoStatus({ candidates: [candidate()] }));
    listOrdersMock.mockResolvedValue([order({ id: 71 })]);

    const { container } = renderPanelOnly();
    await screen.findByText('候选');

    expect(screen.queryByText(/暂无持仓或自动选股候选/)).not.toBeInTheDocument();

    /**
     * 断言口径（2026-10-16 修正）：这里要守的是**本模块的两张业务表**——
     * 「持仓盈亏明细」（合并了原「候选对齐表」）与「今日成交明细」。
     * 不能用 `container.querySelectorAll('table')` 数总数：同一容器里还挂着
     * 「跟随清单」卡片（SimFollowPanel），它自带两张独立表格，与本次合并无关，
     * 数总数会把它们算进来（旧断言因此恒失败）。改为按表头契约断言。
     */
    const headers = Array.from(container.querySelectorAll('table')).map((t) =>
      within(t)
        .getAllByRole('columnheader')
        .map((h) => (h.textContent || '').trim()),
    );
    const aligned = headers.find((h) => h[0] === '个股' && h.includes('依据'));
    const trades = headers.find((h) => h[0] === '个股' && h.includes('方向'));

    expect(aligned).toBeDefined();
    expect(aligned).toHaveLength(13);
    expect(trades).toEqual(['个股', '来源', '方向', '成交价', '成交量', '成交额', '已实现盈亏', '状态', '时间']);
    // 旧的「候选对齐表」不得再单独出现（它已并入持仓盈亏明细）
    expect(headers.some((h) => h.includes('对齐状态') || h.includes('建议仓位'))).toBe(false);
  });

  it('合并表内点击候选行 / 已买入行均联动 onSelectStock', async () => {
    const onSelectStock = vi.fn();
    listPositionsMock.mockResolvedValue([position()]);
    getAutoStatusMock.mockResolvedValue(
      autoStatus({ candidates: [candidate({ code: '603626', name: '科森科技', score: 91.5, probabilityPct: 76.9 })] }),
    );
    quotesStore.value = new Map([
      ['600519', quote('600519', 1650, 1.2)],
      ['603626', quote('603626', 24.22, 1.3)],
    ]);

    renderPanelOnly({ onSelectStock });

    // 候选行点击（名称文本冒泡到 <tr> 的 onClick）
    fireEvent.click(await screen.findByText('科森科技'));
    expect(onSelectStock).toHaveBeenCalledWith('603626');

    // 已买入行点击（状态徽标冒泡到 <tr> 的 onClick）
    fireEvent.click(screen.getByText('已买入'));
    expect(onSelectStock).toHaveBeenCalledWith('600519');
  });

  it('合并表排序：已买入优先，候选按评分降序', async () => {
    listPositionsMock.mockResolvedValue([position()]);
    getAutoStatusMock.mockResolvedValue(
      autoStatus({
        candidates: [
          candidate({ code: '300684', name: '中石科技', score: 90.1, probabilityPct: 81.2 }),
          candidate({ code: '603626', name: '科森科技', score: 91.5, probabilityPct: 76.9 }),
        ],
      }),
    );
    quotesStore.value = new Map([
      ['600519', quote('600519', 1650, 1.2)],
      ['603626', quote('603626', 24.22, 1.3)],
      ['300684', quote('300684', 108.1, 0.67)],
    ]);

    renderPanelOnly();

    const table = (await screen.findByText('已买入')).closest('table') as HTMLElement;
    const bodyRows = within(table)
      .getAllByRole('row')
      .slice(1); // 去掉表头行
    const names = bodyRows.map((r) => (within(r).getAllByRole('cell')[0].textContent || '').replace(/\s+/g, ''));

    expect(names).toEqual(['贵州茅台600519', '科森科技603626', '中石科技300684']);
  });
});

// ── D. WS 推送行情变动驱动的行更新 ─────────────────────────────────────────

describe('资金管理（模拟盘）集成 · WS 推送行情变动驱动行更新', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    quotesStore.value = new Map();
    quotesStore.listeners.clear();
    codesRef.value = [];
    calcSignalMock.mockReturnValue(null);
    useAlertLogStore.setState({ logs: [] });
    capturedMutate = undefined;
    getAccountMock.mockResolvedValue(account);
    listPositionsMock.mockResolvedValue([]);
    listOrdersMock.mockResolvedValue([]);
    getAutoStatusMock.mockResolvedValue(autoStatus());
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('行情推送后候选行的 现价 / 涨跌幅 即时更新', async () => {
    getAutoStatusMock.mockResolvedValue(autoStatus({ candidates: [candidate()] }));
    quotesStore.value = new Map([['600519', quote('600519', 1650, 1.0)]]);

    renderPanelOnly();

    const row = (await screen.findByText('候选')).closest('tr') as HTMLElement;
    // [现价, 涨跌幅]
    expect(cellsOf(row).slice(3, 5)).toEqual(['1650.00', '+1.00%']);

    // 模拟一次 WS 行情推送
    pushQuotes(new Map([['600519', quote('600519', 1720.5, 4.2)]]));

    expect(cellsOf(row).slice(3, 5)).toEqual(['1720.50', '+4.20%']);
  });

  it('行情推送后已买入行的 市值 / 浮动盈亏 / 盈亏% 重算', async () => {
    listPositionsMock.mockResolvedValue([position()]);
    quotesStore.value = new Map([['600519', quote('600519', 1650, 1.0)]]);

    renderPanelOnly();

    const row = (await screen.findByText('已买入')).closest('tr') as HTMLElement;
    // 200 股 @1600，市价 1650 → 市值 330000 / 浮盈 +10000 / +3.13%
    expect(cellsOf(row).slice(6, 11)).toEqual([
      '200/200',
      '1600.00',
      '330000.00',
      '+10000.00',
      '+3.13%',
    ]);

    pushQuotes(new Map([['600519', quote('600519', 1701.5, -1.8)]]));

    // 市价 1701.5 → 市值 340300 / 浮盈 +20300 / +6.34%
    expect(cellsOf(row).slice(6, 11)).toEqual([
      '200/200',
      '1600.00',
      '340300.00',
      '+20300.00',
      '+6.34%',
    ]);
  });

  it('候选行由快照收盘价切换到实时价（证明自动候选已纳入行情订阅）', async () => {
    getAutoStatusMock.mockResolvedValue(autoStatus({ candidates: [candidate()] }));
    // 初始无该标的行情 → 回落到候选快照 close=1650
    quotesStore.value = new Map();

    renderPanelOnly();

    const row = (await screen.findByText('候选')).closest('tr') as HTMLElement;
    expect(cellsOf(row)[3]).toBe('1650.00');

    pushQuotes(new Map([['600519', quote('600519', 1701.5, -1.8)]]));

    expect(cellsOf(row)[3]).toBe('1701.50');
  });
});
