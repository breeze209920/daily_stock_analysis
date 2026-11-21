import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { T0WatchlistPanel } from '../T0WatchlistPanel';

const {
  toggleT0Mock,
  setT0CollapsedMock,
  getRealtimeQuotesBatchMock,
  refreshQuotesMock,
  setTurnoverAlertPctMock,
  setExitAlertPctMock,
  setStockExitAlertPctMock,
  createRuleMock,
  deleteRuleMock,
  listRulesMock,
  getLockedStocksMock,
} = vi.hoisted(() => ({
  toggleT0Mock: vi.fn(),
  setT0CollapsedMock: vi.fn(),
  getRealtimeQuotesBatchMock: vi.fn(),
  refreshQuotesMock: vi.fn(),
  setTurnoverAlertPctMock: vi.fn(),
  setExitAlertPctMock: vi.fn(),
  setStockExitAlertPctMock: vi.fn(),
  createRuleMock: vi.fn(),
  deleteRuleMock: vi.fn(),
  listRulesMock: vi.fn().mockResolvedValue({ items: [] }),
  getLockedStocksMock: vi.fn().mockResolvedValue({ data: [] }),
}));

const quotesData: { value: any } = { value: null };
const engineSignalsData: { value: any } = { value: null };
const alertRulesData: { value: any } = { value: null };
const predictionLookupData: { value: any } = { value: null };

vi.mock('swr', () => ({
  default: (key: unknown) => {
    const k = Array.isArray(key) ? key[0] : key;
    if (k === 't0-engine-signals') return { data: engineSignalsData.value };
    if (k === 't0-active-alert-rules') return { data: alertRulesData.value, mutate: vi.fn() };
    if (k === 't0-nextday-prediction') return { data: predictionLookupData.value };
    return { data: quotesData.value };
  },
}));

/** 行情走 useRealtimeQuotesBatch（WS 推送 + 10s 兜底）；这里把静态行情喂给它。 */
vi.mock('../../../hooks/useRealtimeQuote', () => ({
  useRealtimeQuotesBatch: () => ({
    quotes: new Map<string, any>(
      ((quotesData.value?.items ?? []) as any[]).map((q) => [q.stockCode, q]),
    ),
    isLoading: false,
    error: quotesErrorValue.value,
    refresh: refreshQuotesMock,
  }),
}));

const quotesErrorValue: { value: string | null } = { value: null };

const turnoverAlertPctValue: { value: number | null } = { value: null };
const exitAlertPctValue: { value: number | null } = { value: null };
const stockExitAlertMapValue: Record<string, number | null> = {};

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: () => ({
    t0Watchlist: t0WatchlistValue,
    toggleT0: toggleT0Mock,
    t0Collapsed: t0CollapsedValue,
    setT0Collapsed: setT0CollapsedMock,
    turnoverAlertPct: turnoverAlertPctValue.value,
    setTurnoverAlertPct: setTurnoverAlertPctMock,
    exitAlertPct: exitAlertPctValue.value,
    setExitAlertPct: setExitAlertPctMock,
    stockExitAlertMap: stockExitAlertMapValue,
    setStockExitAlertPct: setStockExitAlertPctMock,
    getStockExitAlertPct: (code: string) => stockExitAlertMapValue[code] ?? exitAlertPctValue.value,
  }),
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getRealtimeQuotesBatch: getRealtimeQuotesBatchMock },
}));

vi.mock('../../../api/stocks', () => ({
  stocksApi: { getEngineSignals: vi.fn() },
}));

vi.mock('../../../api/alerts', () => ({
  alertsApi: {
    createRule: createRuleMock,
    deleteRule: deleteRuleMock,
    listRules: listRulesMock,
  },
}));

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: { getLockedStocks: getLockedStocksMock },
}));


const t0WatchlistValue: string[] = [];
let t0CollapsedValue: boolean | null = null;

const quote = (over: Record<string, unknown> = {}) => ({
  stockCode: '600519',
  stockName: '贵州茅台',
  price: 1800.5,
  changePct: 1.2,
  prevClose: 1780,
  open: 1782,
  high: 1820,
  low: 1770,
  volumeRatio: 1.8,
  ...over,
});

/** 卡片默认缩小版（只到涨跌色条）：断言折叠区内容前先经标题行展开钮展开 */
const expandCard = (code: string) => {
  fireEvent.click(screen.getByLabelText(`${code} 展开详情`));
};

describe('T0WatchlistPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // 口径选择会写入 localStorage：每个用例都从默认「预LC」开始，避免相互串味
    window.localStorage.clear();
    t0WatchlistValue.length = 0;
    t0CollapsedValue = null;
    quotesData.value = null;
    quotesErrorValue.value = null;
    engineSignalsData.value = null;
    predictionLookupData.value = null;
    turnoverAlertPctValue.value = null;
    getLockedStocksMock.mockResolvedValue({ data: [] });
  });

  it('盯盘池为空时给出显式空态，而不是静默空白（2026-10-16 冒烟修复）', () => {
    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(screen.getByTestId('t0-watchlist-empty')).toBeInTheDocument();
    expect(screen.getByText(/盯盘池为空/)).toBeInTheDocument();
    // 空态要讲清数据从哪来、去哪加
    expect(screen.getByText(/个股栏|一键留存/)).toBeInTheDocument();
  });

  it('不在「T+0监控」TAB 上时不占任何空间（visible=false）', () => {
    const { container } = render(<T0WatchlistPanel onSelectStock={() => {}} visible={false} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('renders T0 cards with quotes and tracks the watchlist', async () => {
    t0WatchlistValue.push('600519', '000001');
    quotesData.value = { items: [quote(), quote({ stockCode: '000001', stockName: '平安银行', price: 12.3 })] };
    getRealtimeQuotesBatchMock.mockResolvedValue({ items: [] });

    render(<T0WatchlistPanel onSelectStock={() => {}} isTracked={(code) => code === '600519'} />);

    expect(screen.getByText('T+0 实时监控矩阵')).toBeInTheDocument();
    expect(screen.getByText('2 支')).toBeInTheDocument();
    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
    expect(screen.getByText('平安银行')).toBeInTheDocument();
    expect(screen.getAllByText('1800.50').length).toBeGreaterThan(0);
    expect(screen.getByTestId('t0-day-ohlc-600519')).toHaveTextContent('O1782.00');
    expect(screen.getByTestId('t0-day-ohlc-600519')).toHaveTextContent('H1820.00');
    expect(screen.getByTestId('t0-day-ohlc-600519')).toHaveTextContent('L1770.00');
    expect(screen.getByTestId('t0-day-ohlc-600519')).toHaveTextContent('C1800.50');
    expandCard('600519');
    expandCard('000001');
    expect(screen.getByText('话题 跟踪股')).toBeInTheDocument();
    expect(screen.getByText('话题 日内T+0')).toBeInTheDocument();
    expect(screen.getAllByText(/放量 1.8/)).toHaveLength(2);
  });

  it('卡片默认缩小版（到色条为止），仅展开钮可展开，点卡片本体直接打开个股', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    const onSelect = vi.fn();
    render(<T0WatchlistPanel onSelectStock={onSelect} />);

    // 默认收起：折叠区（双台账）不可见
    expect(screen.queryByTestId('t0-position-ledger')).toBeNull();

    // 收起态点击卡片本体 → 直接打开个股，不展开详情
    fireEvent.click(screen.getByText('贵州茅台'));
    expect(onSelect).toHaveBeenCalledWith('600519');
    expect(screen.queryByTestId('t0-position-ledger')).toBeNull();

    // 仅标题行展开钮可展开
    expandCard('600519');
    expect(screen.getByTestId('t0-position-ledger')).toBeInTheDocument();

    // 展开态点击卡片本体仍打开个股
    fireEvent.click(screen.getByText('贵州茅台'));
    expect(onSelect).toHaveBeenCalledTimes(2);
  });

  it('标题行展开钮切换单卡详情，头部按钮一键全部展开/收起', () => {
    t0WatchlistValue.push('600519', '000001');
    quotesData.value = { items: [quote(), quote({ stockCode: '000001', stockName: '平安银行', price: 12.3 })] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    expect(screen.queryByTestId('t0-position-ledger')).toBeNull();

    // 单卡展开 → 只展开这一张
    expandCard('600519');
    expect(screen.getByTestId('t0-position-ledger')).toBeInTheDocument();
    expect(screen.getAllByTestId('t0-position-ledger')).toHaveLength(1);

    // 头部一键全部展开 / 收起
    fireEvent.click(screen.getByLabelText('全部展开卡片详情'));
    expect(screen.getAllByTestId('t0-position-ledger')).toHaveLength(2);
    fireEvent.click(screen.getByLabelText('全部收起卡片详情'));
    expect(screen.queryByTestId('t0-position-ledger')).toBeNull();
  });

  it('toggles removal via the 解除监控 button', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    fireEvent.click(screen.getByLabelText('解除监控'));
    expect(toggleT0Mock).toHaveBeenCalledWith('600519');
  });

  it('collapses and expands the matrix', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    t0CollapsedValue = false;
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    fireEvent.click(screen.getByLabelText('收起监控矩阵'));
    expect(setT0CollapsedMock).toHaveBeenCalledWith(true);

    t0CollapsedValue = true;
    const { rerender } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(screen.getByText('矩阵已收起（1 支监控中）')).toBeInTheDocument();
    rerender(<T0WatchlistPanel onSelectStock={() => {}} />);
    fireEvent.click(screen.getByLabelText('展开监控矩阵'));
    expect(setT0CollapsedMock).toHaveBeenCalledWith(false);
  });

  it('toggles alert mute state', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    fireEvent.click(screen.getByLabelText('关闭警报声音'));
    expect(screen.getByLabelText('开启警报声音')).toBeInTheDocument();
  });

  it('renders the visibility toggle with mode-specific aria labels', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    const onToggle = vi.fn();
    const { rerender } = render(<T0WatchlistPanel onSelectStock={() => {}} visibilityMode="auto" onToggleVisibility={onToggle} />);

    fireEvent.click(screen.getByLabelText(/随页面滚动浏览/));
    expect(onToggle).toHaveBeenCalled();

    rerender(<T0WatchlistPanel onSelectStock={() => {}} visibilityMode="pinned-open" onToggleVisibility={onToggle} />);
    expect(screen.getByLabelText('已固定显示（点击恢复智能跟随）')).toBeInTheDocument();

    rerender(<T0WatchlistPanel onSelectStock={() => {}} visibilityMode="pinned-closed" onToggleVisibility={onToggle} />);
    expect(screen.getByLabelText('已收起：滚动到页面顶部自动展开（点击改为固定显示）')).toBeInTheDocument();
  });

  it('shows placeholder price when the quote is missing', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(screen.getAllByText('600519')).toHaveLength(2);
    expect(screen.getAllByText('--').length).toBeGreaterThan(0);
  });

  it('renders the engine score badge from the batch engine-signals API', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    engineSignalsData.value = {
      items: [
        {
          stock_code: '600519',
          available: true,
          score: 72,
          bias: '看多',
          action_label: '强买',
          weekly_trend: 'up',
          medium_score: 68,
          medium_bias: '看多',
          medium_adjustments: { candle_bias: 2 },
        },
      ],
    };

    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    expandCard('600519');
    expect(screen.getByText('72')).toBeInTheDocument();
    expect(screen.getByText('强买 · 看多')).toBeInTheDocument();
    expect(screen.getByText('周多')).toBeInTheDocument();
    // 中期（5 日口径）评分徽标
    expect(screen.getByText('中68')).toBeInTheDocument();
    expect(screen.getByLabelText('中期评分 68（5日权重校准 candle_bias+2）')).toBeInTheDocument();
  });

  it('uses explicit 1/2/4 card columns and keeps ledger rows stacked at every card width', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    const cardGrid = screen.getByTestId('t0-card-grid');
    expect(cardGrid.className).toContain('md:grid-cols-2');
    expect(cardGrid.className).toContain('xl:grid-cols-4');
    expect(cardGrid.className).not.toContain('lg:grid-cols-3');

    expandCard('600519');
    const ledger = screen.getByTestId('t0-position-ledger');
    expect(ledger.className).toContain('grid-cols-1');
    expect(ledger.className).not.toContain('lg:grid-cols-2');
  });

  it('hides the engine badge when the signal is unavailable', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    engineSignalsData.value = {
      items: [{ stock_code: '600519', available: false, score: null, error: '日线样本不足' }],
    };

    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    // 展开后信号不可用也不渲染引擎徽标
    expandCard('600519');
    expect(screen.queryByText('引擎')).not.toBeInTheDocument();
  });

  it('fires a beep and flashes the card when price moves above the +2.5% threshold', async () => {
    const osc = {
      type: '',
      connect: vi.fn(),
      frequency: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() },
      start: vi.fn(),
      stop: vi.fn(),
    };
    const gain = { connect: vi.fn(), gain: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() } };
    const AudioContextMock = vi.fn(function (this: any) {
      return {
        createOscillator: vi.fn(() => osc),
        createGain: vi.fn(() => gain),
        destination: {},
        currentTime: 0,
      };
    });
    vi.stubGlobal('AudioContext', AudioContextMock);

    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote({ price: 1824.5, changePct: 2.5 })] };

    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
    expect(AudioContextMock).toHaveBeenCalledTimes(1);
    expect(osc.start).toHaveBeenCalled();
    expect(osc.stop).toHaveBeenCalled();
  });

  it('fires a beep when price drops below the -2.5% threshold and alerts only once', async () => {
    const osc = {
      type: '',
      connect: vi.fn(),
      frequency: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() },
      start: vi.fn(),
      stop: vi.fn(),
    };
    const AudioContextMock = vi.fn(function (this: any) {
      return {
        createOscillator: vi.fn(() => osc),
        createGain: vi.fn(() => ({ connect: vi.fn(), gain: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() } })),
        destination: {},
        currentTime: 0,
      };
    });
    vi.stubGlobal('AudioContext', AudioContextMock);

    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote({ price: 1735.5, changePct: -2.5 })] };

    const { rerender } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
    expect(AudioContextMock).toHaveBeenCalledTimes(1);

    // 同一卡片价格继续下跌，不重复报警
    quotesData.value = { items: [quote({ price: 1700, changePct: -4.5 })] };
    rerender(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(AudioContextMock).toHaveBeenCalledTimes(1);
  });

  it('degrades silently when Web Audio is unavailable', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.stubGlobal('AudioContext', undefined);
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote({ price: 1824.5, changePct: 2.5 })] };

    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
  });

  it('renders a sparkline once the card accumulates a price history', async () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote({ price: 1800.5 })] };

    const { rerender, container } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
    expect(container.querySelector('polyline')).toBeNull();

    quotesData.value = { items: [quote({ price: 1810.2 })] };
    rerender(<T0WatchlistPanel onSelectStock={() => {}} />);
    await screen.findByText('贵州茅台');
    expect(container.querySelector('polyline')).not.toBeNull();
  });

  it('marks near-flat cards as 空间极小 when amplitude is below 1%', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = {
      items: [quote({ price: 1801, high: 1802, low: 1800, prevClose: 1801, volumeRatio: 1.0 })],
    };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(screen.getByText('空间极小')).toBeInTheDocument();
  });

  it('marks cards as 数据延迟 when the quote is stale (updatedAt 超过 3 分钟)', () => {
    vi.useFakeTimers();
    try {
      vi.setSystemTime(new Date('2026-08-04T12:00:00+08:00'));
      t0WatchlistValue.push('600519');
      quotesData.value = {
        items: [quote({ updatedAt: '2026-08-04T11:50:00+08:00', price: 1800.5 })],
      };
      render(<T0WatchlistPanel onSelectStock={() => {}} />);
      expandCard('600519');
      expect(screen.getByText('⚠ 数据延迟')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not flag fresh quotes as delayed', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = {
      items: [quote({ updatedAt: new Date().toISOString() })],
    };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expandCard('600519');
    expect(screen.queryByText('⚠ 数据延迟')).not.toBeInTheDocument();
  });


  it('shows the realtime turnover rate badge on cards', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote({ turnoverRate: 12.34 })] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expandCard('600519');
    expect(screen.getByText('换手 12.34%')).toBeInTheDocument();
  });

  it('renders the turnover sparkline once history accumulates', async () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote({ turnoverRate: 5 })] };
    const { rerender } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expandCard('600519');
    quotesData.value = { items: [quote({ turnoverRate: 5.5 })] };
    rerender(<T0WatchlistPanel onSelectStock={() => {}} />);
    quotesData.value = { items: [quote({ turnoverRate: 6 })] };
    rerender(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(await screen.findByText('换手趋势')).toBeInTheDocument();
    expect(screen.getByText(/现 6.00% · 峰 6.00%/)).toBeInTheDocument();
  });

  it('opens the turnover alert settings and applies a threshold', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    fireEvent.click(screen.getByLabelText('设置换手率预警阈值'));
    fireEvent.change(screen.getByPlaceholderText('如 15'), { target: { value: '12' } });
    fireEvent.click(screen.getByText('应用'));
    expect(setTurnoverAlertPctMock).toHaveBeenCalledWith(12);
  });

  it('marks cards above the alert threshold', () => {
    t0WatchlistValue.push('600519');
    turnoverAlertPctValue.value = 10;
    quotesData.value = { items: [quote({ turnoverRate: 15 })] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expandCard('600519');
    expect(screen.getByText('换手 15.00%')).toBeInTheDocument();
    expect(screen.getByText('⚠')).toBeInTheDocument();
  });

  it('卡片预警按钮打开弹窗并创建价格预警规则', () => {
    createRuleMock.mockResolvedValue({ id: 1 });
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    expandCard('600519');
    fireEvent.click(screen.getByLabelText('600519 功能设置'));
    fireEvent.click(screen.getByRole('button', { name: /价格预警/ }));
    expect(screen.getByText(/价格预警 · 贵州茅台/)).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText('目标价'), { target: { value: '1850' } });
    fireEvent.click(screen.getByText('创建规则'));
    expect(createRuleMock).toHaveBeenCalledWith(
      expect.objectContaining({
        target: '600519',
        alertType: 'price_cross',
        parameters: { direction: 'above', price: 1850 },
        severity: 'warning',
        enabled: true,
      }),
    );
  });

  it('锁定持仓卡片置顶展示，首行名称+代码、次行价格+涨跌，无锁定图标与金额', async () => {
    getLockedStocksMock.mockResolvedValue({
      data: [{ id: 1, code: '000001', name: '平安银行', buy_price: 12.1, volume: 100, status: 'active', priority: 'N1' }],
    });
    t0WatchlistValue.push('600519', '000001');
    quotesData.value = {
      items: [
        quote({ stockCode: '600519', changePct: 0.1, volumeRatio: 1.0 }),
        quote({ stockCode: '000001', stockName: '平安银行', price: 12.3, changePct: 0.2, volumeRatio: 1.0 }),
      ],
    };
    const { container } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
    await screen.findByText('贵州茅台');
    await screen.findByText('平安银行');
    const codes = Array.from(container.querySelectorAll('[data-testid="t0-card"]')).map((el) => el.getAttribute('data-code'));
    expect(codes[0]).toBe('000001');
    expect(codes[1]).toBe('600519');
    // 锁定持仓卡片不再展示锁定图标与持仓金额
    expect(container.querySelector('[aria-label="持仓锁定"]')).toBeNull();
    expect(screen.queryByText(/¥/)).toBeNull();
    // 首行：股票名称 + 股票代码；次行：最新价格 + 涨跌
    expect(screen.getByText('平安银行')).toBeTruthy();
    expect(screen.getByText('000001')).toBeTruthy();
    expect(screen.getAllByText('12.30').length).toBeGreaterThan(0);
    expect(screen.getByText('0.20%')).toBeTruthy();
    // 名称单行完整显示：truncate 仅为极窄兜底（防止换行导致竖排列显），代码徽标靠右固定
    const nameSpan = screen.getByText('平安银行');
    expect(nameSpan.className).toContain('truncate');
    // 不再展示冗余的「点击直接打开」提示文本
    expect(screen.queryByText(/点击直接打开|点击将先分析/)).toBeNull();
  });

  it('默认按预测LC口径展示；切换口径后分栏与卡片边框同步变化，持股LC按成本价计算', async () => {
    getLockedStocksMock.mockResolvedValue({
      data: [{ id: 1, code: '000001', name: '平安银行', buy_price: 12.1, volume: 100, status: 'active', priority: 'N1' }],
    });
    t0WatchlistValue.push('000001');
    quotesData.value = {
      items: [
        quote({
          stockCode: '000001',
          stockName: '平安银行',
          price: 12.3,
          changePct: 1.65,
          prevClose: 12.1,
          open: 12.15,
          high: 12.4,
          low: 12.0,
          volumeRatio: 1.0,
        }),
      ],
    };
    const { container } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
    await screen.findByText('平安银行');

    const band = container.querySelector('[data-testid="t0-pct-bands-000001"]') as HTMLElement;
    const card = container.querySelector('[data-testid="t0-card"]') as HTMLElement;
    // 默认预测LC：预测快照缺失时口径点位为 --，边框回到中性色
    expect(band.textContent).toContain('预LC');
    expect(card.className).toContain('border-border/40');

    // 持股 LC：现价 12.30 / 成本 12.10 → +1.65%
    await waitFor(() => {
      expect(screen.getByTestId('t0-cost-pct-000001').textContent).toBe('+1.65%');
    });

    // 切到当天涨跌：分栏标签与边框方向一起跟随（现价高于昨收 → 红框）
    fireEvent.click(screen.getByLabelText(/卡片涨跌口径：预测 LC/));
    fireEvent.click(screen.getByText('当天涨跌 LC'));
    expect(band.textContent).toContain('今LC');
    expect(card.className).toContain('border-danger/60');
  });

  it('固定预测四价标注目标交易日而不是数据基准日（10-23 基准 → 10-26 预测）', async () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    predictionLookupData.value = {
      items: {
        '600519': {
          code: '600519',
          name: '贵州茅台',
          tradeDate: '2026-10-23',
          prediction: {
            open: 1790,
            high: 1820,
            low: 1770,
            close: 1810,
            prevClose: 1780,
            source: 'panel',
            note: '',
            targetDate: '2026-10-26',
            asOfDate: '2026-10-23',
          },
        },
      },
    };
    const { container } = render(<T0WatchlistPanel onSelectStock={() => {}} />);

    const date = await screen.findByTestId('t0-pred-date-600519');
    expect(date.textContent).toBe('10-26');

    // 预LC 以预测最低价 L 为基准计算 L→C（低位吸筹到收盘），不再用预测昨收：
    // (1810 - 1770) / 1770 = +2.26%；边框随该口径转红。
    const chip = screen.getByTestId('t0-pct-up-pred-low-close');
    expect(chip.textContent).toContain('低吸C');
    expect(chip.textContent).toContain('+2.26%');
    expect(container.querySelector('[data-testid="t0-pct-down-pred-low-close"]')).toBeNull();
    expect(container.querySelector('[data-testid="t0-card"]')?.className).toContain('border-danger/60');
  });

  it('预LC 口径不展示下跌栏，并强制按 L→C 涨幅从高到低排列（覆盖锁定/预警分组）', async () => {
    getLockedStocksMock.mockResolvedValue({
      data: [{ id: 1, code: '000001', name: '平安银行', buy_price: 12.1, volume: 100, status: 'active', priority: 'N1' }],
    });
    t0WatchlistValue.push('000001', '600519');
    quotesData.value = {
      items: [
        quote({ stockCode: '000001', stockName: '平安银行', price: 12.3, changePct: 5, prevClose: 11.7, high: 12.5, low: 11.8 }),
        quote({ stockCode: '600519', changePct: 1, turnoverRate: 20 }),
      ],
    };
    predictionLookupData.value = {
      items: {
        '000001': {
          code: '000001',
          name: '平安银行',
          prediction: { open: 12, high: 12.5, low: 12.0, close: 12.1, prevClose: 11.7, targetDate: '2026-10-26', asOfDate: '2026-10-23' },
        },
        '600519': {
          code: '600519',
          name: '贵州茅台',
          prediction: { open: 1790, high: 1820, low: 1770, close: 1810, prevClose: 1780, targetDate: '2026-10-26', asOfDate: '2026-10-23' },
        },
      },
    };
    const { container } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
    await screen.findByText('贵州茅台');
    await screen.findByText('平安银行');

    // 600519: (1810-1770)/1770 = +2.26% > 000001: (12.1-12)/12 = +0.83%
    // 即便 000001 是锁定持仓、且换手更高，预LC 口径下仍按涨幅降序
    const codes = Array.from(container.querySelectorAll('[data-testid="t0-card"]')).map((el) => el.getAttribute('data-code'));
    expect(codes[0]).toBe('600519');
    expect(codes[1]).toBe('000001');

    // L→C 恒不为负：预LC 分栏只保留上涨栏，不渲染空的下跌栏
    const band = container.querySelector('[data-testid="t0-pct-bands-000001"]') as HTMLElement;
    expect(band.querySelector('[data-testid="t0-pct-row-up"]')).not.toBeNull();
    expect(band.querySelector('[data-testid="t0-pct-row-down"]')).toBeNull();
  });

  it('预警优先模式按预警强弱排序，换手超阈值的卡片置顶', async () => {
    // 预LC 口径已固定按涨幅降序、不参与分组，这里切到「今LC」验证分组排序仍然有效
    window.localStorage.setItem('dsa.t0.viewMode', 'dayLC');
    getLockedStocksMock.mockResolvedValue({
      data: [{ id: 1, code: '000001', name: '平安银行', buy_price: 12.1, volume: 100, status: 'active', priority: 'N1' }],
    });
    turnoverAlertPctValue.value = 10;
    t0WatchlistValue.push('000001', '600519');
    quotesData.value = {
      items: [
        quote({ stockCode: '000001', stockName: '平安银行', changePct: 0.2, volumeRatio: 1.0 }),
        quote({ stockCode: '600519', changePct: 0.1, volumeRatio: 1.0, turnoverRate: 15 }),
      ],
    };
    const { container } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
    await screen.findByText('贵州茅台');
    await screen.findByText('平安银行');

    // 默认锁定优先：000001（锁定）在前
    let codes = Array.from(container.querySelectorAll('[data-testid="t0-card"]')).map((el) => el.getAttribute('data-code'));
    expect(codes[0]).toBe('000001');

    // 切换预警优先：600519（换手超阈值）置顶
    fireEvent.click(screen.getByLabelText(/卡片排序：锁定优先（点击切换）/));
    codes = Array.from(container.querySelectorAll('[data-testid="t0-card"]')).map((el) => el.getAttribute('data-code'));
    expect(codes[0]).toBe('600519');
    expect(codes[1]).toBe('000001');
  });

  it('打开单只个股涨跌离场%个点设置弹窗并提交设定值', async () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    fireEvent.click(await screen.findByLabelText('600519 展开详情'));
    fireEvent.click(await screen.findByLabelText('600519 功能设置'));
    fireEvent.click(screen.getByRole('button', { name: /^离场保护/ }));
    expect(screen.getByText('离场%个点 · 贵州茅台')).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText('如 2.0'), { target: { value: '2.5' } });
    fireEvent.click(screen.getByText('保存设置'));
    expect(setStockExitAlertPctMock).toHaveBeenCalledWith('600519', 2.5);
  });

  it('在卡片上显示设定的离场值，达到设定值时高亮离场风控提醒', async () => {
    t0WatchlistValue.push('600519');
    exitAlertPctValue.value = 2.0;
    // 涨跌 2.1% 达到设定的 2.0% 离场点
    quotesData.value = { items: [quote({ changePct: 2.1 })] };

    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
    expandCard('600519');
    expect(screen.getByText('已触离场保护')).toBeInTheDocument();
  });

  it('当股票存在生效预警规则时，卡片 🔔 预警按钮点亮并展示已生效规则列表与删除选项', async () => {
    deleteRuleMock.mockResolvedValue({ deleted: 1 });
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    alertRulesData.value = {
      items: [
        {
          id: 88,
          name: '600519 突破 1850.00',
          target: '600519',
          targetScope: 'single_symbol',
          alertType: 'price_cross',
          enabled: true,
        },
      ],
    };

    render(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(await screen.findByText('贵州茅台')).toBeInTheDocument();
    expandCard('600519');

    // 预警已点亮：卡片底部功能条显示「预警 1」
    expect(screen.getByText('预警 1')).toBeInTheDocument();

    // 经「功能设置」菜单打开价格预警弹窗，展示已生效规则列表
    fireEvent.click(screen.getByLabelText('600519 功能设置'));
    fireEvent.click(screen.getByRole('button', { name: /价格预警/ }));
    expect(screen.getByText('🔔 预警已点亮')).toBeInTheDocument();
    expect(screen.getByText('600519 突破 1850.00')).toBeInTheDocument();

    // 点击删除规则
    fireEvent.click(screen.getByText('删除'));
    expect(deleteRuleMock).toHaveBeenCalledWith(88);
  });

  it('实时价触及预测 H 时弹出顶层悬浮提醒、卡片持续高亮并写入盯盘日志，确认后清除', async () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote({ price: 1821, changePct: 1.2 })] };
    predictionLookupData.value = {
      items: {
        '600519': {
          code: '600519',
          name: '贵州茅台',
          prediction: {
            open: 1790, high: 1820, low: 1770, close: 1810, prevClose: 1780,
            targetDate: '2026-10-26', asOfDate: '2026-10-23',
          },
        },
      },
    };

    // 本用例验证浮层：显式关闭「仅卡片提醒」开关
    window.localStorage.setItem('dsa.t0.cardOnlyAlerts', '0');
    const { rerender } = render(<T0WatchlistPanel onSelectStock={() => {}} />);

    const entry = await screen.findByTestId('t0-hl-overlay-entry');
    expect(entry.textContent).toContain('贵州茅台');
    expect(entry.textContent).toContain('触及预测H 1820.00');
    expect(entry.textContent).toContain('当前价 1821.00');

    const card = screen.getByTestId('t0-card');
    expect(card.getAttribute('data-hl-alert')).toBe('high');
    expect(screen.getByTestId('t0-hl-hit-600519')).toBeInTheDocument();

    // 同一触及在后续轮询中不重复触发
    rerender(<T0WatchlistPanel onSelectStock={() => {}} />);
    expect(screen.getAllByTestId('t0-hl-overlay-entry')).toHaveLength(1);

    // 触发记录进入盯盘日志，供后续查询
    fireEvent.click(screen.getByLabelText('盯盘日志'));
    expect(screen.getByTestId('t0-hl-log')).toBeInTheDocument();
    expect(screen.getAllByTestId('t0-hl-log-entry')).toHaveLength(1);

    // 卡片手动确认后，高亮标识与悬浮提醒同时清除
    fireEvent.click(within(screen.getByTestId('t0-hl-hit-600519')).getByText('确认'));
    expect(screen.queryByTestId('t0-hl-hit-600519')).toBeNull();
    expect(screen.queryByTestId('t0-hl-overlay-entry')).toBeNull();
    expect(screen.getByTestId('t0-card').getAttribute('data-hl-alert')).toBe('idle');
  });

  it('默认开启「仅卡片提醒」：不弹浮层，卡片高亮与盯盘日志仍生效，关闭开关后浮层出现', async () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote({ price: 1821, changePct: 1.2 })] };
    predictionLookupData.value = {
      items: {
        '600519': {
          code: '600519',
          name: '贵州茅台',
          prediction: {
            open: 1790, high: 1820, low: 1770, close: 1810, prevClose: 1780,
            targetDate: '2026-10-26', asOfDate: '2026-10-23',
          },
        },
      },
    };

    render(<T0WatchlistPanel onSelectStock={() => {}} />);

    // 默认只卡片提醒：卡片持续高亮，但屏幕顶层不弹浮层
    const strip = await screen.findByTestId('t0-hl-hit-600519');
    expect(strip.textContent).toContain('触及预测H 1820.00');
    expect(screen.queryByTestId('t0-hl-overlay')).toBeNull();
    expect(screen.getByTestId('t0-card').getAttribute('data-hl-alert')).toBe('high');

    // 日志照旧记录
    fireEvent.click(screen.getByLabelText('盯盘日志'));
    expect(screen.getAllByTestId('t0-hl-log-entry')).toHaveLength(1);
    fireEvent.click(screen.getByLabelText('盯盘日志'));

    // 关闭「仅卡片提醒」→ 浮层补上，卡片高亮保持
    fireEvent.click(screen.getByTestId('t0-hl-card-only-toggle'));
    expect(await screen.findByTestId('t0-hl-overlay-entry')).toBeInTheDocument();
    expect(screen.getByTestId('t0-card').getAttribute('data-hl-alert')).toBe('high');
  });
});
