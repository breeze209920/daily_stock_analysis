import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_MONITOR_CHANNELS,
  useMultiStockMonitorStore,
} from '../../../stores/multiStockMonitorStore';
import { useStockPoolStore } from '../../../stores/stockPoolStore';
import { useT0Store } from '../../../stores/t0Store';
import {
  MultiStockMonitorPanel,
  calculateMonitorColumnCount,
  calculateMonitorMaxColumnCount,
  calculateSmartMonitorColumnCount,
} from '../MultiStockMonitorPanel';

const {
  quotesRef,
  getStocksMock,
  getLiveMonitorMock,
  getKlineMock,
  listPositionsMock,
  playBeepMock,
  sendNotificationMock,
  navigateMock,
  accumRef,
} = vi.hoisted(() => ({
  quotesRef: { value: new Map() },
  getStocksMock: vi.fn(),
  getLiveMonitorMock: vi.fn(),
  getKlineMock: vi.fn(),
  listPositionsMock: vi.fn(),
  playBeepMock: vi.fn(),
  sendNotificationMock: vi.fn(),
  navigateMock: vi.fn(),
  accumRef: { value: new Map() },
}));

vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return {
    ...actual,
    useNavigate: () => navigateMock,
  };
});

vi.mock('../../../hooks', () => ({
  useRealtimeQuotesBatch: () => ({
    quotes: quotesRef.value,
    isLoading: false,
    error: null,
    refresh: vi.fn(),
  }),
}));

vi.mock('../../../api/jiayiScore', () => ({
  jiayiScoreApi: {
    getStocks: (...args: unknown[]) => getStocksMock(...args),
    getLiveMonitor: (...args: unknown[]) => getLiveMonitorMock(...args),
  },
}));

vi.mock('../../../api/kline', () => ({
  klineApi: {
    getMultiPeriodKLine: (...args: unknown[]) => getKlineMock(...args),
    prefetchMultiPeriodKLine: vi.fn(),
  },
}));

vi.mock('../../../api/sim', () => ({
  simApi: {
    listPositions: (...args: unknown[]) => listPositionsMock(...args),
  },
}));

// 吸筹批量取数在单测里走可控 mock：与个股中控台同源的后端链路不在 jsdom 里真实发请求
vi.mock('../../../hooks/useMonitorAccumulation', () => ({
  useMonitorAccumulation: () => ({
    byCode: accumRef.value,
    isLoading: false,
    hasAny: accumRef.value.size > 0,
  }),
}));

vi.mock('../../StockAutocomplete', () => ({
  StockAutocomplete: ({
    value,
    onChange,
    onSubmit,
  }: {
    value: string;
    onChange: (value: string) => void;
    onSubmit: (code: string) => void;
  }) => (
    <input
      aria-label="盯盘搜索"
      value={value}
      onChange={(event) => onChange(event.target.value)}
      onKeyDown={(event) => {
        if (event.key === 'Enter') onSubmit(value);
      }}
    />
  ),
}));

vi.mock('../CompactKronosChart', () => ({
  CompactKronosChart: ({ stockCode }: { stockCode: string }) => (
    <div data-testid={`mock-kronos-chart-${stockCode}`}>chart-{stockCode}</div>
  ),
}));

// 预案弹窗只验证「复用同一组件 + 预填价位」接线，下单台本身有独立测试
vi.mock('../../holdings/AccumulationBuyPrepCard', () => ({
  AccumulationBuyPrepCard: ({
    stockCode,
    plan,
    onClose,
  }: {
    stockCode: string;
    plan: { entryPrice: number; watchLow: number };
    onClose: () => void;
  }) => (
    <div
      data-testid="mock-accum-prep-card"
      data-code={stockCode}
      data-entry={plan?.entryPrice}
      data-low={plan?.watchLow}
    >
      <button type="button" onClick={onClose}>关闭预案</button>
    </div>
  ),
}));

vi.mock('../../../utils/beep', () => ({ playBeep: playBeepMock }));
vi.mock('../../../utils/notificationUtils', () => ({
  sendNotification: sendNotificationMock,
  requestNotificationPermission: vi.fn().mockResolvedValue(true),
}));

const CODES = Array.from({ length: 10 }, (_, index) => String(600000 + index));

function quoteFor(code: string, index: number) {
  return {
    stockCode: code,
    price: 10 + index,
    changePct: index % 2 === 0 ? 1.2 : -0.8,
    turnoverRate: 2 + index / 10,
    volumeRatio: index === 0 ? 2.3 : 1.1,
    isTrading: true,
    updatedAt: '2026-10-20T14:00:00+08:00',
  };
}

function renderPanel() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MultiStockMonitorPanel accountId={1} />
    </SWRConfig>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  useMultiStockMonitorStore.setState({
    items: [],
    layoutLocked: false,
    layoutMode: 'auto',
    wideMode: false,
    viewMode: 'cards',
    displayFields: ['price', 'changePct', 'volume', 'turnoverRate', 'volumeRatio'],
    sortKey: 'manual',
    sortDirection: 'desc',
    groupMode: 'none',
    notificationChannels: { ...DEFAULT_MONITOR_CHANNELS },
    showAccumulation: true,
  });
  useT0Store.setState({
    t0Watchlist: [],
  });
  useStockPoolStore.setState({
    stockBarItems: [],
    consoleNavSeq: 0,
  });
  quotesRef.value = new Map(CODES.map((code, index) => [code, quoteFor(code, index)]));
  accumRef.value = new Map();
  getStocksMock.mockResolvedValue({
    items: Object.fromEntries(
      CODES.map((code) => [
        code,
        {
          code,
          name: `股票${code.slice(-2)}`,
          prediction: {
            open: 10,
            high: 11,
            low: 9.5,
            close: 10.6,
            prevClose: 10,
            targetDate: '2026-10-21',
            source: 'panel',
          },
        },
      ]),
    ),
    missing: [],
    meta: null,
  });
  getLiveMonitorMock.mockResolvedValue({
    items: CODES.map((code) => ({
      stockCode: code,
      monitor: {
        dynamicForecast: {
          open: 10,
          high: 11.2,
          low: 9.7,
          close: 10.8,
        },
      },
    })),
    missing: [],
    fetchedAt: '2026-10-20T14:00:00+08:00',
  });
  getKlineMock.mockResolvedValue({
    stockCode: '600000',
    periods: [
      {
        period: 'day',
        periodLabel: '日线',
        isPartial: false,
        bars: Array.from({ length: 30 }, (_, index) => ({
          date: `2026-09-${String(index + 1).padStart(2, '0')}`,
          open: 9 + index / 10,
          high: 9.5 + index / 10,
          low: 8.8 + index / 10,
          close: 9.2 + index / 10,
        })),
      },
    ],
  });
  listPositionsMock.mockResolvedValue([
    { id: 1, symbol: '600000', name: '股票00', avgCost: 9.5, quantity: 100 },
  ]);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('MultiStockMonitorPanel', () => {
  it('renders ten stock cards with one batch quote subscription', async () => {
    useMultiStockMonitorStore.getState().addStocks(CODES);

    renderPanel();

    expect(await screen.findByText('10 只')).toBeInTheDocument();
    expect(await screen.findAllByTestId(/^monitor-card-/)).toHaveLength(10);
    expect(await screen.findAllByTestId(/^mock-kronos-chart-/)).toHaveLength(10);
    expect(screen.getAllByText('Kronos 预测 OHLC')).toHaveLength(10);
    expect(screen.getAllByLabelText('行情实时更新')).toHaveLength(10);
    expect(screen.queryByRole('button', { name: /设置 .* 的预警/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '预警设置' })).toBeInTheDocument();
  }, 30_000);

  it('renders 24 dense quote rows without mounting heavy chart cards', async () => {
    const codes = Array.from({ length: 24 }, (_, index) => String(600100 + index));
    quotesRef.value = new Map(codes.map((code, index) => [code, quoteFor(code, index)]));
    useMultiStockMonitorStore.setState({ viewMode: 'matrix' });
    useMultiStockMonitorStore.getState().addStocks(codes);
    renderPanel();

    expect(await screen.findAllByTestId('monitor-matrix-row')).toHaveLength(24);
    expect(screen.getByTestId('multi-stock-market-board')).toBeInTheDocument();
    expect(screen.queryByTestId(/^mock-kronos-chart-/)).not.toBeInTheDocument();
    expect(getKlineMock).not.toHaveBeenCalled();
  });

  it('supports pinning, sorting and custom grouping from the dense matrix', async () => {
    useMultiStockMonitorStore.setState({ viewMode: 'matrix' });
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    fireEvent.click(await screen.findByRole('button', { name: '置顶 股票00' }));
    expect(useMultiStockMonitorStore.getState().items[0].pinned).toBe(true);
    fireEvent.change(screen.getByLabelText('行情排序'), { target: { value: 'turnoverRate' } });
    expect(useMultiStockMonitorStore.getState().sortKey).toBe('turnoverRate');
    fireEvent.change(screen.getByLabelText('行情分组'), { target: { value: 'custom' } });
    expect(useMultiStockMonitorStore.getState().groupMode).toBe('custom');
    fireEvent.click(screen.getByText('字段'));
    fireEvent.click(screen.getByRole('checkbox', { name: '成交额' }));
    expect(useMultiStockMonitorStore.getState().displayFields).toContain('amount');

    fireEvent.click(screen.getByRole('button', { name: '股票00 快捷操作' }));
    const dialog = screen.getByRole('dialog', { name: '股票00 快捷操作' });
    fireEvent.change(within(dialog).getByLabelText('自定义分组'), { target: { value: '核心持仓' } });
    fireEvent.click(within(dialog).getByRole('button', { name: '保存' }));
    expect(useMultiStockMonitorStore.getState().items[0].customGroup).toBe('核心持仓');
  });

  it('integrates stock search into the section header row', async () => {
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    const heading = await screen.findByRole('heading', { name: '多股 Kronos 盯盘' });
    const header = heading.closest('header');
    expect(header).not.toBeNull();
    expect(within(header as HTMLElement).getByLabelText('盯盘搜索')).toBeInTheDocument();
    expect(within(header as HTMLElement).getByRole('button', { name: '添加个股' })).toBeInTheDocument();
  });

  it('shows a fast-fall status only once in a compact single-line title', async () => {
    quotesRef.value.set('600000', {
      ...quoteFor('600000', 0),
      changePct: -3.6,
      volumeRatio: 2.4,
    });
    useMultiStockMonitorStore.getState().addStock('600000', '善水科技');
    renderPanel();

    const card = await screen.findByTestId('monitor-card-600000');
    expect(within(card).getAllByText('快速回落')).toHaveLength(1);
    expect(within(card).getByText('快速回落').className).toContain('min-w-[4.5rem]');
    expect(within(card).getByText('放量')).toBeInTheDocument();
    expect(card.querySelector('header')?.className).not.toContain('flex-wrap');
  });

  it('opens the central console from the whole card', async () => {
    const submitSpy = vi
      .spyOn(useStockPoolStore.getState(), 'submitAnalysis')
      .mockResolvedValue(undefined);
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    const card = await screen.findByRole('button', {
      name: '股票00 600000 点击进入中控台',
    });
    fireEvent.click(card);

    await waitFor(() => expect(navigateMock).toHaveBeenCalledWith('/'));
    expect(submitSpy).toHaveBeenCalledWith({
      stockCode: '600000',
      stockName: '股票00',
      selectionSource: 'manual',
    });
  });

  it('adds all T+0 monitored stocks with one click and removes a card immediately', async () => {
    useT0Store.setState({ t0Watchlist: ['600519', '000858'] });
    renderPanel();
    fireEvent.click(
      within(screen.getByRole('heading', { name: '多股 Kronos 盯盘' }).closest('header') as HTMLElement)
        .getByRole('button', { name: '同步 T+0 监控个股' }),
    );

    await waitFor(() =>
      expect(useMultiStockMonitorStore.getState().items.map((item) => item.code)).toEqual([
        '600519',
        '000858',
      ]),
    );
    expect(await screen.findAllByTestId(/^monitor-card-/)).toHaveLength(2);

    fireEvent.click(screen.getByRole('button', { name: '移除 600519 盯盘' }));
    expect(useMultiStockMonitorStore.getState().items).toHaveLength(1);
    expect(screen.queryByTestId('monitor-card-600519')).not.toBeInTheDocument();
  });

  it('supports manual buy price and one-click position-cost sync', async () => {
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    const input = await screen.findByLabelText('股票00 买入价');
    fireEvent.change(input, { target: { value: '12.50' } });
    fireEvent.blur(input);
    expect(
      useMultiStockMonitorStore.getState().items[0],
    ).toMatchObject({ buyPrice: 12.5, buyPriceSource: 'manual' });

    fireEvent.click(screen.getByRole('button', { name: '同步 股票00 持仓成本' }));
    expect(
      useMultiStockMonitorStore.getState().items[0],
    ).toMatchObject({ buyPrice: 9.5, buyPriceSource: 'position' });
    // 同步持仓成本时一并带上持股数量（position.quantity = 100）
    expect(useMultiStockMonitorStore.getState().items[0].quantity).toBe(100);
  });

  it('按 成本 × 持股数量 计算持仓盈亏，并可展开持仓计算器', async () => {
    quotesRef.value.set('600000', { ...quoteFor('600000', 0), price: 12 });
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    const costInput = await screen.findByLabelText('股票00 买入价');
    fireEvent.change(costInput, { target: { value: '10' } });
    fireEvent.blur(costInput);

    const qtyInput = screen.getByLabelText('股票00 持股数量');
    fireEvent.change(qtyInput, { target: { value: '1000' } });
    fireEvent.blur(qtyInput);

    expect(useMultiStockMonitorStore.getState().items[0]).toMatchObject({
      buyPrice: 10,
      quantity: 1000,
    });

    // 卡片上直接给出绝对盈亏：(12 - 10) × 1000 = +2000
    const card = screen.getByTestId('monitor-card-600000');
    expect(card.textContent).toContain('+2000.00');

    fireEvent.click(screen.getByTestId('monitor-calc-toggle-600000'));
    const panel = await screen.findByTestId('monitor-calc-panel-600000');
    expect(panel.textContent).toContain('10000.00'); // 成本额
    expect(panel.textContent).toContain('12000.00'); // 市值
    expect(panel.textContent).toContain('+2000.00'); // 盈亏
    expect(panel.textContent).toContain('1000 股 × 10.00');

    fireEvent.click(screen.getByTestId('monitor-calc-toggle-600000'));
    await waitFor(() =>
      expect(screen.queryByTestId('monitor-calc-panel-600000')).not.toBeInTheDocument(),
    );
  });

  it('saves per-stock alert settings through the settings module', async () => {
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    fireEvent.click(screen.getByRole('button', { name: '预警设置' }));
    const riseInput = await screen.findByTestId('monitor-alert-risePct-600000');
    fireEvent.change(riseInput, { target: { value: '5' } });
    fireEvent.change(screen.getByTestId('monitor-alert-volumeRatioMin-600000'), {
      target: { value: '2.5' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存设置' }));

    await waitFor(() =>
      expect(useMultiStockMonitorStore.getState().items[0].alerts).toMatchObject({
        risePct: 5,
        volumeRatioMin: 2.5,
      }),
    );
  });

  it('defaults to intraday, switches to daily, and locks layout controls', async () => {
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    const intraday = await screen.findByRole('button', { name: '分时' });
    expect(intraday).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: '日线' }));
    expect(useMultiStockMonitorStore.getState().items[0].chartPeriod).toBe('day');

    fireEvent.click(screen.getByRole('button', { name: '3 列' }));
    expect(useMultiStockMonitorStore.getState().layoutMode).toBe(3);

    const wideButton = screen.getByRole('button', { name: '宽屏浏览' });
    const lockButton = screen.getByRole('button', { name: '锁定布局' });
    expect(
      wideButton.compareDocumentPosition(lockButton) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    fireEvent.click(wideButton);
    const monitor = screen.getByTestId('multi-stock-monitor');
    expect(monitor).toHaveClass('relative', 'left-1/2', 'w-[calc(100vw-1rem)]', '-translate-x-1/2');
    expect(monitor).not.toHaveClass('fixed');
    expect(screen.getByRole('button', { name: '恢复标准宽度' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '锁定布局' }));
    expect(useMultiStockMonitorStore.getState().layoutLocked).toBe(true);
    expect(screen.getByRole('button', { name: '股票00 向后排列' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '放大 股票00 图表' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '智能' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '3 列' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '恢复标准宽度' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '卡片' })).toBeDisabled();
    expect(screen.getByLabelText('行情排序')).toBeDisabled();
    expect(screen.getByLabelText('行情分组')).toBeDisabled();
    expect(screen.getByRole('button', { name: '解锁布局' })).toBeInTheDocument();
  });

  it('calculates adaptive and explicit layout capacities across widths', () => {
    expect([
      calculateMonitorColumnCount(600),
      calculateMonitorColumnCount(900),
      calculateMonitorColumnCount(1200),
      calculateMonitorColumnCount(1600),
      calculateMonitorColumnCount(2300),
    ]).toEqual([1, 2, 2, 2, 3]);
    expect([
      calculateMonitorMaxColumnCount(500),
      calculateMonitorMaxColumnCount(800),
      calculateMonitorMaxColumnCount(1200),
      calculateMonitorMaxColumnCount(1500),
      calculateMonitorMaxColumnCount(2000),
    ]).toEqual([1, 3, 4, 5, 6]);
    expect([
      calculateSmartMonitorColumnCount(2300, 1),
      calculateSmartMonitorColumnCount(2300, 2),
      calculateSmartMonitorColumnCount(2300, 3),
      calculateSmartMonitorColumnCount(900, 8),
      calculateSmartMonitorColumnCount(600, 8),
      calculateSmartMonitorColumnCount(2000, 10),
    ]).toEqual([1, 2, 3, 3, 2, 6]);
  });

  it('delivers triggered alerts through every enabled notification channel', async () => {
    const store = useMultiStockMonitorStore.getState();
    store.addStock('600000', '股票00');
    store.updateAlertConfig('600000', { risePct: 1 });
    store.setNotificationChannels({ desktop: true, sound: true, message: true });
    renderPanel();

    expect(await screen.findByText('股票00 涨幅预警')).toBeInTheDocument();
    expect(playBeepMock).toHaveBeenCalledTimes(1);
    expect(sendNotificationMock).toHaveBeenCalledWith(
      '股票00 涨幅预警',
      expect.stringContaining('当前涨幅 +1.20%'),
    );
  });

  it('always renders fixed prediction H/L and flashes the card red when H is hit', async () => {
    quotesRef.value.set('600000', { ...quoteFor('600000', 0), price: 11.3 });
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    const card = await screen.findByTestId('monitor-card-600000');
    const strip = await screen.findByTestId('monitor-hl-strip-600000');
    expect(within(strip).getByText('11.00')).toBeInTheDocument();
    expect(within(strip).getByText('9.50')).toBeInTheDocument();
    await waitFor(() => expect(card).toHaveAttribute('data-hl-alert', 'hit-high'));
    expect(strip).toHaveAttribute('data-hl-state', 'hit-high');
    expect(card.getAttribute('style') || '').toContain('monitorHlHitHigh');
    expect(within(strip).getByText('触及 H 11.00')).toBeInTheDocument();
  });

  it('flashes green when price approaches the fixed prediction low', async () => {
    quotesRef.value.set('600000', { ...quoteFor('600000', 0), price: 9.52 });
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    const card = await screen.findByTestId('monitor-card-600000');
    const strip = await screen.findByTestId('monitor-hl-strip-600000');
    await waitFor(() => expect(card).toHaveAttribute('data-hl-alert', 'near-low'));
    expect(strip).toHaveAttribute('data-hl-state', 'near-low');
    expect(card.getAttribute('style') || '').toContain('monitorHlNearLow');
    expect(within(strip).getByText('接近 L 9.50')).toBeInTheDocument();
  });

  it('keeps H/L visible without any alert styling while price stays inside the range', async () => {
    quotesRef.value.set('600000', { ...quoteFor('600000', 0), price: 10.4 });
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    const card = await screen.findByTestId('monitor-card-600000');
    const strip = await screen.findByTestId('monitor-hl-strip-600000');
    expect(within(strip).getByText('11.00')).toBeInTheDocument();
    expect(within(strip).getByText('9.50')).toBeInTheDocument();
    await waitFor(() => expect(card).toHaveAttribute('data-hl-alert', 'idle'));
    expect(card.getAttribute('style') || '').not.toContain('monitorHl');
  });

  it('按预测开→收 / 低→收 计算价值，并把最有价值的卡片自动排到前面', async () => {
    getStocksMock.mockResolvedValue({
      items: {
        '600000': {
          code: '600000',
          name: '股票00',
          prediction: {
            open: 10,
            high: 10.6,
            low: 9.5,
            close: 10.2,
            prevClose: 10,
            targetDate: '2026-10-21',
            source: 'panel',
          },
        },
        '600001': {
          code: '600001',
          name: '股票01',
          prediction: {
            open: 10,
            high: 11.6,
            low: 9.2,
            close: 11.5,
            prevClose: 10,
            targetDate: '2026-10-21',
            source: 'panel',
          },
        },
      },
      missing: [],
      meta: null,
    });
    useMultiStockMonitorStore.getState().addStocks(['600000', '600001']);
    renderPanel();

    // 卡片直接给出与固定预测四价同源的两项收益
    expect((await screen.findByTestId('monitor-value-open-close-600000')).textContent).toContain('+2.00%');
    expect(screen.getByTestId('monitor-value-low-close-600000').textContent).toContain('+7.37%');

    fireEvent.change(screen.getByLabelText('行情排序'), { target: { value: 'predValue' } });
    expect(useMultiStockMonitorStore.getState().sortKey).toBe('predValue');
    await waitFor(() =>
      expect(
        screen.getAllByTestId(/^monitor-card-/).map((element) => element.getAttribute('data-testid')),
      ).toEqual(['monitor-card-600001', 'monitor-card-600000']),
    );
  });

  it('卡片信息满版时各行保持单行，不用换行避免越界', async () => {
    useMultiStockMonitorStore.getState().addStock('600000', '股票00');
    renderPanel();

    const card = await screen.findByTestId('monitor-card-600000');
    await screen.findByTestId('monitor-hl-strip-600000');

    // 卡片内部不再有 flex-wrap 容器：窄卡片时改为按容器宽度逐级隐藏次要信息
    expect(card.querySelectorAll('.flex-wrap')).toHaveLength(0);
    expect(card.querySelector('header')?.className).not.toContain('flex-wrap');
    const footer = card.querySelector('footer');
    expect(footer?.className).not.toContain('flex-wrap');
    // 长文案统一用 truncate + tooltip，而不是折行
    expect(footer?.firstElementChild?.className).toContain('truncate');
    expect(footer?.firstElementChild?.textContent?.trim().length).toBeGreaterThan(0);
  });

  describe('主力吸筹 × Kronos 盯盘对齐', () => {
    const activeZone = (overrides: Record<string, unknown> = {}) => ({
      startDate: '2026-11-02',
      endDate: '2026-11-10',
      grade: 'strong',
      durationDays: 7,
      priceLow: 9.9,
      priceHigh: 11.2,
      status: 'active',
      verification: { forwardBars: 5, verdict: 'pending', breakout: false },
      ...overrides,
    });
    const analysis = (code: string, zones: unknown[] = [activeZone()]) => ({
      stockCode: code,
      generatedAt: '2026-11-10T15:00:00+08:00',
      barsUsed: 320,
      dataQuality: 'ok',
      zones,
      activeZone: zones.find((zone) => (zone as { status?: string }).status === 'active') ?? null,
      earlySignal: null,
      stats: { zones: zones.length, closed: 0, validated: 0, failed: 0 },
    });

    it('卡片显示同源吸筹条，准备买入复用个股中控台预案（现价预填）', async () => {
      accumRef.value = new Map([['600000', analysis('600000')]]);
      useMultiStockMonitorStore.getState().addStock('600000', '股票00');
      renderPanel();

      const strip = await screen.findByTestId('monitor-accum-strip-600000');
      expect(strip.getAttribute('data-accum-status')).toBe('active');
      expect(strip.getAttribute('data-accum-position')).toBe('inside');
      expect(strip.textContent).toContain('吸筹·进行中(强)');
      expect(strip.textContent).toContain('9.90–11.20');
      expect(strip.textContent).toContain('可留意准备买入');
      // 口径说明与四价动态预测一致（tooltip 内容）
      expect(strip.getAttribute('data-tooltip')).toContain('落在吸筹区间内');

      fireEvent.click(screen.getByTestId('monitor-accum-prep-600000'));
      const prep = await screen.findByTestId('mock-accum-prep-card');
      expect(prep.getAttribute('data-code')).toBe('600000');
      expect(prep.getAttribute('data-entry')).toBe('10'); // quoteFor(600000,0).price
      expect(prep.getAttribute('data-low')).toBe('9.9');
      // 点按钮不应触发卡片跳转中控台（事件已 stopPropagation）
      expect(navigateMock).not.toHaveBeenCalled();
    });

    it('现价跌破吸筹下沿：结构失效，不显示准备买入', async () => {
      accumRef.value = new Map([['600000', analysis('600000', [activeZone({ priceLow: 12, priceHigh: 13 })])]]);
      useMultiStockMonitorStore.getState().addStock('600000', '股票00');
      renderPanel();

      const strip = await screen.findByTestId('monitor-accum-strip-600000');
      expect(strip.getAttribute('data-accum-position')).toBe('below');
      expect(strip.textContent).toContain('结构失效');
      expect(screen.queryByTestId('monitor-accum-prep-600000')).not.toBeInTheDocument();
    });

    it('关闭吸筹开关后卡片与取数全部停用', async () => {
      accumRef.value = new Map([['600000', analysis('600000')]]);
      useMultiStockMonitorStore.setState({ showAccumulation: false });
      useMultiStockMonitorStore.getState().addStock('600000', '股票00');
      renderPanel();

      await screen.findByTestId('monitor-card-600000');
      expect(screen.queryByTestId('monitor-accum-strip-600000')).not.toBeInTheDocument();
      const toggle = screen.getByTestId('monitor-accum-toggle');
      expect(toggle.getAttribute('aria-pressed')).toBe('false');
      fireEvent.click(toggle);
      expect(useMultiStockMonitorStore.getState().showAccumulation).toBe(true);
      expect(await screen.findByTestId('monitor-accum-strip-600000')).toBeInTheDocument();
    });

    it('矩阵视图与卡片同口径显示吸筹列，无吸筹数据时布局不变', async () => {
      accumRef.value = new Map([['600000', analysis('600000')]]);
      useMultiStockMonitorStore.setState({ viewMode: 'matrix' });
      useMultiStockMonitorStore.getState().addStocks(['600000', '600001']);
      renderPanel();

      expect(await screen.findByTestId('monitor-matrix-accum-600000')).toHaveTextContent('吸筹·进行中(强)');
      expect(screen.getByText('吸筹')).toBeInTheDocument();
      expect(screen.queryByTestId('monitor-matrix-accum-600001')).not.toBeInTheDocument();
    });
  });
});
