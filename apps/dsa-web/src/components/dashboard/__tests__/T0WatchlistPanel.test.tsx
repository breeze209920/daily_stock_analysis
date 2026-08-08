import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { T0WatchlistPanel } from '../T0WatchlistPanel';

const {
  toggleT0Mock,
  setT0CollapsedMock,
  getRealtimeQuotesBatchMock,
} = vi.hoisted(() => ({
  toggleT0Mock: vi.fn(),
  setT0CollapsedMock: vi.fn(),
  getRealtimeQuotesBatchMock: vi.fn(),
}));

const quotesData: { value: any } = { value: null };
const engineSignalsData: { value: any } = { value: null };

vi.mock('swr', () => ({
  default: (key: unknown) => {
    const k = Array.isArray(key) ? key[0] : key;
    if (k === 't0-engine-signals') return { data: engineSignalsData.value };
    return { data: quotesData.value };
  },
}));

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: () => ({
    t0Watchlist: t0WatchlistValue,
    toggleT0: toggleT0Mock,
    t0Collapsed: t0CollapsedValue,
    setT0Collapsed: setT0CollapsedMock,
  }),
}));

vi.mock('../../../api/kline', () => ({
  klineApi: { getRealtimeQuotesBatch: getRealtimeQuotesBatchMock },
}));

vi.mock('../../../api/stocks', () => ({
  stocksApi: { getEngineSignals: vi.fn() },
}));

const t0WatchlistValue: string[] = [];
let t0CollapsedValue: boolean | null = null;

const quote = (over: Record<string, unknown> = {}) => ({
  stockCode: '600519',
  stockName: '贵州茅台',
  price: 1800.5,
  changePct: 1.2,
  prevClose: 1780,
  high: 1820,
  low: 1770,
  volumeRatio: 1.8,
  ...over,
});

describe('T0WatchlistPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    t0WatchlistValue.length = 0;
    t0CollapsedValue = null;
    quotesData.value = null;
    engineSignalsData.value = null;
  });

  it('renders nothing when the watchlist is empty', () => {
    const { container } = render(<T0WatchlistPanel onSelectStock={() => {}} />);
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
    expect(screen.getByText('1800.50')).toBeInTheDocument();
    expect(screen.getByText('✓ 已在个股栏')).toBeInTheDocument();
    expect(screen.getByText('未分析')).toBeInTheDocument();
    expect(screen.getAllByText(/放量 1.8/)).toHaveLength(2);
  });

  it('calls onSelectStock when a card is clicked', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    const onSelect = vi.fn();
    render(<T0WatchlistPanel onSelectStock={onSelect} />);

    fireEvent.click(screen.getByText('贵州茅台').closest('[role="button"]') ?? screen.getByText('贵州茅台'));
    expect(onSelect).toHaveBeenCalledWith('600519');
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

    expect(screen.getByText('72')).toBeInTheDocument();
    expect(screen.getByText('强买 · 看多')).toBeInTheDocument();
    expect(screen.getByText('周多')).toBeInTheDocument();
    // 中期（5 日口径）评分徽标
    expect(screen.getByText('中68')).toBeInTheDocument();
    expect(screen.getByLabelText('中期评分 68（5日权重校准 candle_bias+2）')).toBeInTheDocument();
  });

  it('hides the engine badge when the signal is unavailable', () => {
    t0WatchlistValue.push('600519');
    quotesData.value = { items: [quote()] };
    engineSignalsData.value = {
      items: [{ stock_code: '600519', available: false, score: null, error: '日线样本不足' }],
    };

    render(<T0WatchlistPanel onSelectStock={() => {}} />);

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
    expect(screen.queryByText('⚠ 数据延迟')).not.toBeInTheDocument();
  });
});
