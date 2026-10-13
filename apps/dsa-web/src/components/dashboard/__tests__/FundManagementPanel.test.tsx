import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FundManagementPanel } from '../FundManagementPanel';
import { useAlertLogStore } from '../../../stores/alertLogStore';

/**
 * 「资金管理（模拟盘）→ 今日成交明细」单元测试
 *
 * 重点覆盖（对齐量化模拟交易 /api/v1/sim 的已成交委托）：
 *   - 无成交时渲染空态
 *   - 展示个股 / 方向 / 成交价 / 成交量 / 成交额 / 已实现盈亏 / 状态
 *   - 仅统计「今日」且状态为 filled / partially_filled 的委托（回归：历史单、未成交委托不展示）
 *   - 「今日成交」计数与明细行数一致
 *   - 今日已实现盈亏合计
 *   - 点击成交行回调 onSelectStock
 */

const {
  getAccountMock,
  listPositionsMock,
  listOrdersMock,
  getAutoStatusMock,
  createOrderMock,
  getLimitUpLadderMock,
  quotesRef,
  calcSignalMock,
} = vi.hoisted(() => ({
  getAccountMock: vi.fn(),
  listPositionsMock: vi.fn(),
  listOrdersMock: vi.fn(),
  getAutoStatusMock: vi.fn(),
  createOrderMock: vi.fn(),
  getLimitUpLadderMock: vi.fn(),
  quotesRef: { value: new Map<string, unknown>() },
  calcSignalMock: vi.fn(() => null),
}));

vi.mock('../../../api/sim', () => ({
  simApi: {
    getAccount: getAccountMock,
    listPositions: listPositionsMock,
    listOrders: listOrdersMock,
    getAutoStatus: getAutoStatusMock,
    createOrder: createOrderMock,
  },
}));

vi.mock('../../../api/shortTermReview', () => ({
  shortTermReviewApi: { getLimitUpLadder: getLimitUpLadderMock },
}));

vi.mock('../../../hooks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../hooks')>();
  return {
    ...actual,
    useRealtimeQuotesBatch: () => ({ quotes: quotesRef.value, refresh: vi.fn() }),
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

// 「模拟盘」页签里挂着跟随交易清单：本用例只测资金管理面板本身，子面板用替身，
// 避免把 Router / 走势图抽屉等无关依赖拖进本测试（该子面板有独立测试文件）。
vi.mock('../../sim/SimFollowPanel', () => ({
  SimFollowPanel: ({ accountId }: { accountId: number | null }) => (
    <div data-testid="sim-follow-panel">{accountId ?? 'none'}</div>
  ),
}));

vi.mock('../../../utils/brokerBridge', () => ({
  getTradeBridge: () => ({
    channel: 'tonghuashun',
    capabilities: { label: '同花顺（预留）', supportsAutoWatch: false, supportsAutoTrade: false },
  }),
  TRADE_CHANNEL_TONGHUASHUN: 'tonghuashun',
}));

// 组件仅从 common 取 Modal / notification：Modal 置空，notification 打桩避免真实弹窗副作用。
vi.mock('../../common', () => ({
  Modal: () => null,
  notification: { success: vi.fn(), info: vi.fn(), warning: vi.fn(), error: vi.fn() },
}));

const BASE_DAY = new Date();

/** 构造「今天 HH:mm」的本地时间 ISO 字符串 */
const isoToday = (hour: number, minute: number) => {
  const d = new Date(BASE_DAY);
  d.setHours(hour, minute, 0, 0);
  return d.toISOString();
};

/** 构造「N 天前」的本地时间 ISO 字符串 */
const isoDaysAgo = (days: number, hour = 10, minute = 0) => {
  const d = new Date(BASE_DAY);
  d.setDate(d.getDate() - days);
  d.setHours(hour, minute, 0, 0);
  return d.toISOString();
};

const account = {
  id: 1,
  userId: 1,
  name: '模拟账户',
  mode: 'manual',
  status: 'active',
  note: '',
  initialCapital: 100000,
  cashAvailable: 50000,
  cashFrozen: 0,
  realizedPnl: 0,
};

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
  source: 'manual',
  reason: '',
  errorMessage: '',
  createdAt: isoToday(9, 31),
  filledAt: isoToday(9, 31),
  ...over,
});

const renderPanel = (props: Record<string, unknown> = {}) =>
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <FundManagementPanel {...props} />
    </SWRConfig>,
  );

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

/** 自动量化操盘状态（/api/v1/sim/account/auto） */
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
  snapshot: {
    available: true,
    tradeDate: '2026-09-30',
    generatedAt: isoToday(8, 30),
    universeSize: 5000,
    dataSource: 'warehouse.duckdb',
  },
  ...over,
});

/** 打板个股（全量涨停梯队 /api/v1/short-term-review/limit-up-ladder） */
const boardStock = (over: Record<string, unknown> = {}) => ({
  code: '600825',
  name: '新华传媒',
  boardCount: 9,
  boardType: '连板',
  industry: '出版',
  pctChg: 10.02,
  price: 6.71,
  sealAmount: 1421180000,
  sealAmountYi: 14.2118,
  sealStrengthPct: 10.85,
  firstSealTime: '09:25:00',
  lastSealTime: '09:25:00',
  brokenCount: 0,
  resealed: false,
  limitStat: '9/9',
  turnoverRate: 3.2,
  sectorZtCount: 5,
  promoteScore: 90,
  promoteLevel: '高',
  promoteReasons: ['09:25:00 早盘强封', '封单/流通市值 10.9%，封单极厚'],
  // 次日涨停概率（后端新字段：逐因子倍率 + 文字依据）
  limitUpProb: 46.9,
  limitUpProbFactors: [
    { name: '封单强度', value: '6.63%', multiplier: 1.15 },
    { name: '首封时间', value: '09:25:00', multiplier: 1.35 },
    { name: '板块合力', value: '同板块 6 只', multiplier: 1.25 },
  ],
  limitUpProbReasons: [
    '基准：昨日 1 板→今日晋级率 24.2%（8/33）',
    '封单强度 6.63% ×1.15',
    '首封 09:25:00 ×1.35',
  ],
  // 甲乙综合评分（后端注入，命中评分快照才有）
  compositeScore: 71.4,
  rating: 'B',
  ratingLabel: '上涨潜力较强',
  prediction: {
    open: 6.9,
    high: 7.12,
    low: 6.66,
    close: 7.05,
    prevClose: 6.71,
    confidence: 62,
    probUp: 55,
    changePct: 4.3,
    source: 'panel',
    rawOpen: 6.82,
    rawHigh: 7.03,
    rawLow: 6.31,
    rawClose: 6.58,
    note: '开盘/收盘为幅度收缩+锚定昨收后的展示口径，不可用于判断涨停；最高/最低为模型原始输出。',
  },
  // 结构化基本面（列表页 ROE 独立列数据源）
  fundamentals: {
    roe: 13.44,
    roeReportDate: '2025-12-31',
    pe: 6.5,
    pb: 0.9,
    source: 'tencent_quote+eastmoney_roe',
  },
  ...over,
});

/** 四价 × 涨停概率一致性标注（后端交叉校验字段，仅渲染用） */
const fourPriceConflictCheck = {
  level: 'conflict' as const,
  note: '四价与涨停概率来自不同模型：该行两者口径不一致，封板/断板以涨停概率与连板晋级率为准。',
  prob: 46.9,
  limitUpPrice: 7.38,
  reachesLimitUp: false,
  predClosePct: -2.22,
};

const emptyLadder = {
  maxContinuousLimit: 0,
  ladder: {},
  gaps: [],
  topStocks: [],
  boardStocks: [],
  boardStats: null,
  promotionStats: [],
  limitUpProbNote: '',
  yesterdayHighPosTracking: [],
};

describe('FundManagementPanel 资金管理（模拟盘）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    quotesRef.value = new Map();
    calcSignalMock.mockReturnValue(null);
    useAlertLogStore.setState({ logs: [] });
    getAccountMock.mockResolvedValue(account);
    listPositionsMock.mockResolvedValue([]);
    listOrdersMock.mockResolvedValue([]);
    getAutoStatusMock.mockResolvedValue(autoStatus());
    createOrderMock.mockReset();
    getLimitUpLadderMock.mockResolvedValue(emptyLadder);
  });

  it('无成交记录时渲染空态', async () => {
    renderPanel();

    expect(await screen.findByText('今日成交明细')).toBeInTheDocument();
    expect(await screen.findByText('今日暂无成交记录。')).toBeInTheDocument();
  });

  it('展示个股 / 方向 / 成交价 / 成交量 / 成交额 / 已实现盈亏 / 状态', async () => {
    listOrdersMock.mockResolvedValue([
      order(),
      order({
        id: 2,
        symbol: '000001',
        name: '平安银行',
        side: 'buy',
        status: 'partially_filled',
        quantity: 400,
        quantityFilled: 200,
        avgFillPrice: 11.5,
        referencePrice: 11.5,
        realizedPnl: 0,
        createdAt: isoToday(10, 5),
        filledAt: isoToday(10, 5),
      }),
    ]);

    renderPanel();
    expect(await screen.findByText('宏昌科技')).toBeInTheDocument();

    // 个股代码
    expect(screen.getByText('300503')).toBeInTheDocument();
    expect(screen.getByText('000001')).toBeInTheDocument();
    // 成交价 / 成交额
    expect(screen.getByText('51.63')).toBeInTheDocument();
    expect(screen.getByText('5163.00')).toBeInTheDocument();
    expect(screen.getByText('2300.00')).toBeInTheDocument();
    // 已实现盈亏（自动/人工统计卡也会出现该数字，这里限定在成交行内断言）
    const tradeRow = screen.getByText('宏昌科技').closest('tr');
    expect(tradeRow).not.toBeNull();
    expect(within(tradeRow as HTMLElement).getByText('-260.16')).toBeInTheDocument();
    // 状态：已成交 / 部分成交
    expect(screen.getByText('已成交')).toBeInTheDocument();
    expect(screen.getByText('部分成交')).toBeInTheDocument();
    // 方向徽标
    expect(screen.getAllByText('卖出').length).toBeGreaterThan(0);
    expect(screen.getAllByText('买入').length).toBeGreaterThan(0);
  });

  it('仅展示今日已成交，过滤历史成交与未成交委托', async () => {
    listOrdersMock.mockResolvedValue([
      order(),
      // 历史成交：不展示
      order({ id: 2, symbol: '600519', name: '贵州茅台', createdAt: isoDaysAgo(2), filledAt: isoDaysAgo(2) }),
      // 今日未成交委托：不展示
      order({
        id: 3,
        symbol: '000002',
        name: '万科A',
        status: 'pending',
        quantityFilled: 0,
        createdAt: isoToday(11, 0),
        filledAt: null,
      }),
    ]);

    renderPanel();
    expect(await screen.findByText('宏昌科技')).toBeInTheDocument();
    expect(screen.queryByText('贵州茅台')).not.toBeInTheDocument();
    expect(screen.queryByText('万科A')).not.toBeInTheDocument();
  });

  it('「今日成交」计数与明细一致，历史成交不计入（回归）', async () => {
    listOrdersMock.mockResolvedValue([
      order({ id: 1 }),
      order({
        id: 2,
        symbol: '000001',
        name: '平安银行',
        side: 'buy',
        status: 'partially_filled',
        quantity: 400,
        quantityFilled: 200,
        avgFillPrice: 11.5,
        referencePrice: 11.5,
        realizedPnl: 0,
      }),
      order({ id: 3, symbol: '600519', name: '贵州茅台', createdAt: isoDaysAgo(1), filledAt: isoDaysAgo(1) }),
      order({ id: 4, symbol: '600000', name: '浦发银行', createdAt: isoDaysAgo(3), filledAt: isoDaysAgo(3) }),
    ]);

    renderPanel();
    expect(await screen.findByText('宏昌科技')).toBeInTheDocument();

    // 今日仅 2 笔（1 已成交 + 1 部分成交），历史 2 笔被排除
    expect(screen.getByText('2 笔')).toBeInTheDocument();
    expect(screen.queryByText('贵州茅台')).not.toBeInTheDocument();
    expect(screen.queryByText('浦发银行')).not.toBeInTheDocument();
  });

  it('展示今日已实现盈亏合计', async () => {
    listOrdersMock.mockResolvedValue([
      order({ id: 1, realizedPnl: -260.16 }),
      order({
        id: 2,
        symbol: '000001',
        name: '平安银行',
        side: 'buy',
        realizedPnl: 100,
        avgFillPrice: 11.5,
        referencePrice: 11.5,
      }),
    ]);

    renderPanel();
    expect(await screen.findByText('宏昌科技')).toBeInTheDocument();
    // -260.16 + 100 = -160.16
    expect(screen.getByText('(-160.16)')).toBeInTheDocument();
  });

  it('点击成交行回调 onSelectStock', async () => {
    const onSelectStock = vi.fn();
    listOrdersMock.mockResolvedValue([order()]);

    renderPanel({ onSelectStock });
    fireEvent.click(await screen.findByText('宏昌科技'));

    expect(onSelectStock).toHaveBeenCalledWith('300503');
  });

  it('无持仓且无候选时展示合并后的空态引导', async () => {
    listPositionsMock.mockResolvedValue([]);
    listOrdersMock.mockResolvedValue([order()]);

    renderPanel();
    expect(await screen.findByText('宏昌科技')).toBeInTheDocument();
    expect(
      screen.getByText(/暂无持仓或自动选股候选（可能自动操盘未启动、量化快照未就绪，或全部被风控过滤）。/),
    ).toBeInTheDocument();
  });

  it('无持仓时买卖信号区引导查看候选与成交明细', async () => {
    listPositionsMock.mockResolvedValue([]);
    listOrdersMock.mockResolvedValue([]);

    renderPanel();
    expect(
      await screen.findByText(
        /当前模拟盘无持仓，暂无可提醒的交易信号。可查看上方「持仓盈亏明细」与下方「今日成交明细」。/,
      ),
    ).toBeInTheDocument();
  });

  // ── 自动 / 人工 对齐接入 ──────────────────────────────────────────────

  it('「持仓盈亏明细」展示自动量化操盘的自动选股候选（无持仓也可用）', async () => {
    listPositionsMock.mockResolvedValue([]);
    getAutoStatusMock.mockResolvedValue(autoStatus({ candidates: [candidate()] }));

    renderPanel();

    expect(await screen.findByText('自动量化操盘 · 持仓盈亏明细')).toBeInTheDocument();
    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
    // 候选行：状态=候选、来源=自动
    expect(screen.getByText('候选')).toBeInTheDocument();
    expect(screen.getAllByText('自动').length).toBeGreaterThan(0);
    // 评分 / 概率 / 入选依据
    expect(screen.getByText('76.2')).toBeInTheDocument();
    expect(screen.getByText('68.5%')).toBeInTheDocument();
    expect(screen.getByText('买点已到 · 量比放大 · 主力净流入')).toBeInTheDocument();
  });

  it('已买入个股与候选对齐：同代码只保留一行并标记「已买入」，来源按最近成交归因', async () => {
    listPositionsMock.mockResolvedValue([position()]);
    getAutoStatusMock.mockResolvedValue(autoStatus({ candidates: [candidate()] }));
    listOrdersMock.mockResolvedValue([
      order({
        id: 11,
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

    renderPanel();

    expect(await screen.findByText('自动量化操盘 · 持仓盈亏明细')).toBeInTheDocument();
    // 同代码已买入 → 不再重复渲染候选行
    expect(screen.getByText('已买入')).toBeInTheDocument();
    expect(screen.queryByText('候选')).not.toBeInTheDocument();

    const row = screen.getByText('已买入').closest('tr');
    expect(row).not.toBeNull();
    expect(within(row as HTMLElement).getByText('自动')).toBeInTheDocument();
    expect(within(row as HTMLElement).getByText('200/200')).toBeInTheDocument();
    expect(within(row as HTMLElement).getByText('1600.00')).toBeInTheDocument();
  });

  it('自动 / 人工 操盘分别统计成交笔数、成交额与已实现盈亏', async () => {
    listOrdersMock.mockResolvedValue([
      order({ id: 1, source: 'auto', quantity: 100, quantityFilled: 100, avgFillPrice: 10, realizedPnl: 100 }),
      order({ id: 2, source: 'manual', quantity: 200, quantityFilled: 200, avgFillPrice: 20, realizedPnl: -50 }),
      order({
        id: 3,
        source: 'manual',
        symbol: '000001',
        name: '平安银行',
        quantity: 100,
        quantityFilled: 100,
        avgFillPrice: 30,
        realizedPnl: 0,
      }),
    ]);

    renderPanel();

    expect(await screen.findByText('自动操盘（量化策略下单）')).toBeInTheDocument();
    expect(screen.getByText('人工操盘（手动下单）')).toBeInTheDocument();
    // 数字在 <b> 中，这里按卡片整体 textContent 断言
    const autoCard = screen.getByText('自动操盘（量化策略下单）').parentElement;
    const manualCard = screen.getByText('人工操盘（手动下单）').parentElement;
    // 自动：1 笔 / 成交额 1000.00 / 已实现盈亏 +100.00
    expect(autoCard?.textContent).toContain('成交 1 笔');
    expect(autoCard?.textContent).toContain('成交额 1000.00');
    expect(autoCard?.textContent).toContain('已实现盈亏 +100.00');
    // 人工：2 笔 / 成交额 7000.00 / 已实现盈亏 -50.00
    expect(manualCard?.textContent).toContain('成交 2 笔');
    expect(manualCard?.textContent).toContain('成交额 7000.00');
    expect(manualCard?.textContent).toContain('已实现盈亏 -50.00');
  });

  it('今日成交明细逐行标注操盘来源（自动 / 人工）', async () => {
    listOrdersMock.mockResolvedValue([
      order({ id: 1, source: 'auto', symbol: '300503', name: '宏昌科技' }),
      order({ id: 2, source: 'manual', symbol: '000001', name: '平安银行', side: 'buy', realizedPnl: 0 }),
    ]);

    renderPanel();

    const autoRow = (await screen.findByText('宏昌科技')).closest('tr');
    const manualRow = screen.getByText('平安银行').closest('tr');
    expect(autoRow).not.toBeNull();
    expect(manualRow).not.toBeNull();
    expect(within(autoRow as HTMLElement).getByText('自动')).toBeInTheDocument();
    expect(within(manualRow as HTMLElement).getByText('人工')).toBeInTheDocument();
  });

  // ── 打板个股（连板梯队） ──────────────────────────────────────────
  it('打板个股区块按涨停价买入（限价单）', async () => {
    getLimitUpLadderMock.mockResolvedValue({
      ...emptyLadder,
      maxContinuousLimit: 9,
      boardStocks: [boardStock({ fourPriceCheck: fourPriceConflictCheck })],
      compositeMeta: { available: true, generatedAt: '2026-10-09T19:31:02', counts: {}, ttlSeconds: 600 },
    });
    createOrderMock.mockResolvedValue({
      id: 99,
      symbol: '600825',
      name: '新华传媒',
      status: 'filled',
      quantityFilled: 100,
      avgFillPrice: 6.71,
      fee: 5,
    });

    renderPanel();

    expect(await screen.findByText('打板个股（全量涨停梯队）')).toBeInTheDocument();
    expect(await screen.findByText('新华传媒')).toBeInTheDocument();
    expect(screen.getByText('9 连板')).toBeInTheDocument();
    // 新增「综合分/评级」「预测四价」列 + 排序口径 + 评分数据时间
    expect(screen.getByText('综合分/评级')).toBeInTheDocument();
    expect(screen.getByText('预测四价')).toBeInTheDocument();
    expect(screen.getByText('71.4')).toBeInTheDocument();
    expect(screen.getByText('B')).toBeInTheDocument();
    expect(screen.getByText('7.12')).toBeInTheDocument();
    expect(screen.getByText('Kronos 面板')).toBeInTheDocument();
    expect(screen.getByText(/按甲乙综合评分降序/)).toBeInTheDocument();
    expect(screen.getByText(/评分数据/)).toBeInTheDocument();

    // 新增「涨停概率」列 + 上行空间（预测最高，融合口径）
    expect(screen.getByText('涨停概率')).toBeInTheDocument();
    expect(screen.getByText('46.9%')).toBeInTheDocument();
    expect(screen.getByText(/预测最高/)).toBeInTheDocument();
    // 四价 × 涨停概率矛盾时显式标注（⚠）
    expect(screen.getByLabelText('四价与涨停概率不一致')).toBeInTheDocument();
    // 打板行只给「幅度参考」（高低 + 上行空间），开/收收进悬停
    expect(screen.getByText('幅度参考')).toBeInTheDocument();
    // 默认限高只露 4~5 行，可展开/收起
    const expandToggle = screen.getByRole('button', { name: /展开全部/ });
    expect(document.getElementById('fund-board-ladder-table')?.className).toContain('max-h-[236px]');
    fireEvent.click(expandToggle);
    expect(document.getElementById('fund-board-ladder-table')?.className).not.toContain('max-h-[236px]');

    // 新增「ROE」独立列（年报加权，与详情页基本面块同源）
    expect(screen.getByText('ROE')).toBeInTheDocument();
    expect(screen.getByText('13.44%')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '打板 新华传媒' }));
    fireEvent.click(await screen.findByRole('button', { name: '确认打板' }));

    await waitFor(() => expect(createOrderMock).toHaveBeenCalled());
    expect(createOrderMock).toHaveBeenCalledWith(
      1,
      expect.objectContaining({
        symbol: '600825',
        side: 'buy',
        quantity: 100,
        orderType: 'limit',
        limitPrice: 6.71,
        name: '新华传媒',
      }),
    );
    expect(await screen.findByText(/打板成交：600825 100 股/)).toBeInTheDocument();
  });

  it('涨停价缺失的打板个股仍可点击，按市价兜底买入', async () => {
    getLimitUpLadderMock.mockResolvedValue({
      ...emptyLadder,
      boardStocks: [boardStock({ code: '002786', name: '银宝山新', price: null })],
    });
    createOrderMock.mockResolvedValue({
      id: 100,
      symbol: '002786',
      name: '银宝山新',
      status: 'filled',
      quantityFilled: 100,
      avgFillPrice: 5.5,
      fee: 5,
    });

    renderPanel();

    const btn = await screen.findByRole('button', { name: '打板 银宝山新' });
    expect(btn).toBeEnabled();
    fireEvent.click(btn);
    expect(await screen.findByText('涨停价缺失，将按市价买入')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '确认打板' }));
    await waitFor(() => expect(createOrderMock).toHaveBeenCalled());
    expect(createOrderMock).toHaveBeenCalledWith(
      1,
      expect.objectContaining({
        symbol: '002786',
        side: 'buy',
        quantity: 100,
        orderType: 'market',
        limitPrice: 0,
      }),
    );
  });

  it('打板个股支持「炸板回封」筛选（首板也在池内）', async () => {
    getLimitUpLadderMock.mockResolvedValue({
      ...emptyLadder,
      boardStats: { total: 2, firstBoard: 1, continuous: 1, resealed: 1 },
      boardStocks: [
        boardStock(),
        boardStock({
          code: '605399',
          name: '晨光新材',
          boardCount: 1,
          boardType: '首板',
          resealed: true,
          promoteScore: 67,
          promoteLevel: '中',
        }),
      ],
    });

    renderPanel();
    await screen.findByText('新华传媒');

    fireEvent.click(screen.getByRole('button', { name: '炸板回封' }));

    expect(await screen.findByText('晨光新材')).toBeInTheDocument();
    expect(screen.queryByText('新华传媒')).not.toBeInTheDocument();
  });

  it('涨停概率列悬停展示逐因子倍率与依据，并在页脚展示概率口径', async () => {
    getLimitUpLadderMock.mockResolvedValue({
      ...emptyLadder,
      boardStocks: [boardStock()],
      limitUpProbNote: '涨停概率为「基准晋级率 × 逐因子倍率」的启发式合成；倍率未经拟合，仅作参考。',
    });

    renderPanel();
    await screen.findByText('新华传媒');

    // 页脚口径说明可见
    expect(screen.getByText(/涨停概率口径/)).toBeInTheDocument();
    expect(screen.getByText(/倍率未经拟合/)).toBeInTheDocument();

    // 悬停概率值 → 项目 Tooltip 展示逐因子倍率与依据
    fireEvent.mouseEnter(screen.getByText('46.9%'));
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent('封单强度 6.63% ×1.15');
    expect(tip).toHaveTextContent('首封 09:25:00 ×1.35');
  });
});
