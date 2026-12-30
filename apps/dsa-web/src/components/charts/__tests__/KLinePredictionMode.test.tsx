import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MultiPeriodKLineChart } from '../MultiPeriodKLineChart';
import type { KLineData } from '../../../utils/quantCalculations';
import { MA5_MARKER_COLORS } from '../../../utils/klineChartShared';
import { MA_CONFIG } from '../multiPeriodKLineChartModel';

const { createChartMock, createSeriesMarkersMock } = vi.hoisted(() => ({
  createChartMock: vi.fn(),
  createSeriesMarkersMock: vi.fn(),
}));

const { makeChart, charts, seriesList } = vi.hoisted(() => {
  const charts: any[] = [];
  const seriesList: any[] = [];
  const makeSeries = () => {
    const s = {
      setData: vi.fn(),
      update: vi.fn(),
      applyOptions: vi.fn(),
      setMarkers: vi.fn(),
      createPriceLine: vi.fn(),
      remove: vi.fn(),
      priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
    };
    seriesList.push(s);
    return s;
  };
  const makeTimeScale = () => ({
    fitContent: vi.fn(),
    applyOptions: vi.fn(),
    options: vi.fn(() => ({ barSpacing: 6 })),
    width: vi.fn(() => 400),
    setVisibleLogicalRange: vi.fn(),
    getVisibleLogicalRange: vi.fn(() => null),
    timeToCoordinate: vi.fn(() => 100),
    coordinateToLogical: vi.fn(() => 1),
    logicalToCoordinate: vi.fn(() => 50),
    subscribeVisibleLogicalRangeChange: vi.fn(),
    unsubscribeVisibleLogicalRangeChange: vi.fn(),
    subscribeVisibleTimeRangeChange: vi.fn(),
    unsubscribeVisibleTimeRangeChange: vi.fn(),
    subscribeSizeChange: vi.fn(),
    unsubscribeSizeChange: vi.fn(),
  });
  const makeChart = () => {
    const ts = makeTimeScale();
    const c = {
      addSeries: vi.fn(() => makeSeries()),
      addLineSeries: vi.fn(() => makeSeries()),
      addHistogramSeries: vi.fn(() => makeSeries()),
      removeSeries: vi.fn(),
      remove: vi.fn(),
      resize: vi.fn(),
      applyOptions: vi.fn(),
      priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
      timeScale: vi.fn(() => ts),
      subscribeCrosshairMove: vi.fn(),
      unsubscribeCrosshairMove: vi.fn(),
      setCrosshairPosition: vi.fn(),
      clearCrosshairPosition: vi.fn(),
    };
    charts.push(c);
    return c;
  };
  return { makeChart, makeSeries, charts, seriesList };
});

vi.mock('lightweight-charts', () => ({
  createChart: createChartMock,
  ColorType: { Solid: 'solid' },
  CandlestickSeries: { type: 'Candlestick' },
  HistogramSeries: { type: 'Histogram' },
  LineSeries: { type: 'Line' },
  AreaSeries: { type: 'Area' },
  CrosshairMode: { Normal: 0, Magnet: 1 },
  LineStyle: { Solid: 0, Dotted: 2 },
  createSeriesMarkers: createSeriesMarkersMock,
}));

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: (selector: any) => selector({ isT0: () => false }),
}));

vi.mock('../../../hooks', () => ({
  useRealtimeQuote: () => ({
    quote: null,
    isLoading: false,
    error: null,
    refresh: vi.fn(),
  }),
}));

const HIST: KLineData[] = Array.from({ length: 90 }, (_, i) => ({
  time: `2026-0${1 + Math.floor(i / 28)}-${String((i % 28) + 1).padStart(2, '0')}`,
  open: 10 + i * 0.1,
  high: 10.5 + i * 0.1,
  low: 9.8 + i * 0.1,
  close: 10.2 + i * 0.1,
  volume: 10000 + i * 100,
}));

const PRED = [
  { time: '2026-06-01', open: 19, high: 20, low: 18.5, close: 19.6, volume: 8000, upperBound: 21, lowerBound: 18, upperBound95: 22, lower95Bound: 17 },
  { time: '2026-06-02', open: 19.6, high: 20.2, low: 19.1, close: 20, volume: 9000, upperBound: 21.5, lowerBound: 18.5, upperBound95: 23, lower95Bound: 17.5, reliableHorizon: false },
] as unknown as KLineData[];

function renderPred(props: Record<string, unknown> = {}) {
  return render(
    <MultiPeriodKLineChart
      stockCode="600519"
      periods={[]}
      historicalData={HIST}
      {...(props as any)}
    />,
  );
}

async function flush() {
  // 触发 rAF（predReady）与各数据更新 setTimeout
  await act(async () => {
    await vi.advanceTimersByTimeAsync(100);
  });
}

describe('MultiPeriodKLineChart 预测模式（KLineChart 合并）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    charts.length = 0;
    seriesList.length = 0;
    createChartMock.mockImplementation(() => makeChart());
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('creates charts and plots historical candles with markers', async () => {
    renderPred();
    await flush();

    expect(createChartMock).toHaveBeenCalled();
    expect(createChartMock.mock.calls.every((call: any[]) => call[1].layout?.attributionLogo === false)).toBe(true);
    const mainChart = charts[0];
    expect(mainChart.addSeries).toHaveBeenCalled();
    expect(seriesList[0].setData).toHaveBeenCalled();
    // 数据更新后至少触发一次 markers 注入（含空列表）
    expect(createSeriesMarkersMock).toHaveBeenCalled();
  });

  it('keeps the stock name visible in prediction mode', async () => {
    renderPred({ stockName: '贵州茅台' });
    await flush();

    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
  });

  it('plots MA5 / MA10 / MA20 in prediction mode', async () => {
    renderPred();
    await flush();

    // 色值统一来自色板令牌（MA_CONFIG），断言不再绑定具体 hex 字面量
    const maColors = MA_CONFIG.map((item) => item.color);
    const maSeriesOptions = charts[0].addSeries.mock.calls
      .map((call: any[]) => call[1])
      .filter((options: any) => options && maColors.includes(options.color));

    expect(maSeriesOptions).toHaveLength(3);
    expect(maSeriesOptions.find((options: any) => options.color === MA_CONFIG[0].color)?.lineWidth).toBe(2);
    expect(maSeriesOptions.find((options: any) => options.color === MA_CONFIG[1].color)?.lineWidth).toBe(1);
    expect(maSeriesOptions.find((options: any) => options.color === MA_CONFIG[2].color)?.lineWidth).toBe(1);
    expect(maSeriesOptions.every((options: any) => options.title === undefined)).toBe(true);
  });

  it('renders with predicted candles, funnel bands and baseline', async () => {
    renderPred({ predictedData: PRED });
    await flush();

    expect(charts.length).toBeGreaterThan(0);
    // 预测系列 + 漏斗上下带 + 基准线
    const predSeries = seriesList.find((s) => s.setData.mock.calls.some((c: any) => Array.isArray(c[0]) && c[0].length === 2 && c[0][0]?.time === '2026-06-01'));
    expect(predSeries).toBeDefined();
    expect(createSeriesMarkersMock).toHaveBeenCalled();
  });

  it('builds volume / MACD / RSI / KDJ panes when enabled', async () => {
    renderPred({ showVolume: true, showMACD: true, showRSI: true, showKDJ: true });
    await flush();

    // 主图 + 成交量 + MACD + RSI + KDJ 共 5 张 chart
    expect(charts.length).toBe(5);
    // MACD DIF/DEA/Hist、RSI 三线、KDJ 三线均创建 series
    expect(seriesList.length).toBeGreaterThan(10);
  });

  it('adds BOLL series when showBOLL is enabled', async () => {
    renderPred({ showBOLL: true, showMA: false });
    await flush();
    expect(seriesList.length).toBeGreaterThan(3);
    expect(createChartMock).toHaveBeenCalled();
  });

  it('handles crosshair move by updating the hover tooltip', async () => {
    renderPred();
    await flush();

    const mainChart = charts[0];
    const handler = mainChart.subscribeCrosshairMove.mock.calls[0][0];
    const maSeries = seriesList.find((s) => s.setData.mock.calls.some((c: any) => Array.isArray(c[0]) && c[0].length > 0 && typeof c[0][0]?.value === 'number'));

    act(() => {
      handler({
        point: { x: 10, y: 10 },
        time: '2026-01-01',
        seriesData: new Map([
          [maSeries, { value: 12.5 }],
          [seriesList[0], { open: 10, high: 11, low: 9.5, close: 10.8, volume: 12345 }],
        ]),
      });
    });

    // 十字光标取自历史数据 OHLC（2026-01-01: close 10.2 / volume 10000）
    expect(screen.getByText('10.20')).toBeInTheDocument();
    expect(screen.getByText('10000')).toBeInTheDocument();
  });

  it('clears hover state on empty crosshair params', async () => {
    renderPred();
    await flush();
    const mainChart = charts[0];
    const handler = mainChart.subscribeCrosshairMove.mock.calls[0][0];

    act(() => {
      handler({ point: { x: -1, y: -1 }, time: undefined });
    });
    expect(screen.queryByText('10.20')).not.toBeInTheDocument();
  });

  it('disposes charts on unmount', async () => {
    const { unmount } = renderPred();
    await flush();
    unmount();
    expect(charts[0].remove).toHaveBeenCalled();
  });

  it('renders empty state when no data is provided', async () => {
    render(
      <MultiPeriodKLineChart stockCode="600519" periods={[]} historicalData={[]} />,
    );
    await flush();
    expect(createChartMock).toHaveBeenCalled();
  });

  it('plots MA5 break markers when history contains strategy signals', async () => {
    const hist = HIST.map((d, i) => ({
      ...d,
      date: d.time,
      ma5: i >= HIST.length - 3 ? d.close + 0.5 : d.close - 0.5,
    })) as unknown as KLineData[];
    render(
      <MultiPeriodKLineChart stockCode="600519" periods={[]} historicalData={hist} />,
    );
    await flush();

    const markerCalls = createSeriesMarkersMock.mock.calls.filter(
      (c: unknown[]) => Array.isArray(c[1]) && c[1].length > 0,
    );
    expect(markerCalls.length).toBeGreaterThan(0);
    const colors = markerCalls.flatMap((c: unknown[]) => (c[1] as Array<{ color: string }>).map((m) => m.color));
    expect(colors).toContain(MA5_MARKER_COLORS.break_ma5);
    expect(colors).toContain(MA5_MARKER_COLORS.clear_all);
  });

  it('maps MA5 strategy markers to intraday seconds timestamps（分钟线不错位）', async () => {
    // 分钟线：date 为原始时间串，time 为归一化后的 +08:00 Unix 秒时间戳
    const startTs = Date.UTC(2026, 7, 4, 1, 30, 0) / 1000; // 2026-08-04 09:30:00 +08:00
    const closes = [10.2, 10.1, 9.9, 9.8, 9.7, 9.7, 9.7, 9.7, 9.7, 9.7];
    const hist = closes.map((c, i) => {
      const ts = startTs + i * 300;
      const iso = new Date(ts * 1000).toISOString();
      return {
        date: `${iso.slice(0, 10)} ${iso.slice(11, 19)}`,
        time: ts,
        open: c,
        high: c + 0.05,
        low: c - 0.05,
        close: c,
        volume: 1000,
        ma5: 10, // 固定 MA5：第 3 根起收盘跌破 → break_ma5 / clear_all
      };
    }) as unknown as KLineData[];

    render(
      <MultiPeriodKLineChart stockCode="600519" periods={[]} activePeriod="5min" historicalData={hist} />,
    );
    await flush();

    const markerCalls = createSeriesMarkersMock.mock.calls.filter(
      (c: unknown[]) => Array.isArray(c[1]) && c[1].length > 0,
    );
    const times = markerCalls.flatMap((c: unknown[]) =>
      (c[1] as Array<{ time: unknown; color?: string }>)
        .filter((m) => m.color === MA5_MARKER_COLORS.break_ma5 || m.color === MA5_MARKER_COLORS.clear_all)
        .map((m) => m.time),
    );
    expect(times.length).toBeGreaterThan(0);
    // 标记时间必须落在分钟级秒时间戳上，而不是被截断成 YYYY-MM-DD
    for (const t of times) {
      expect(typeof t).toBe('number');
      expect(Number(t)).toBeGreaterThanOrEqual(startTs + 2 * 300);
    }
  });

  it('hides prediction turn-point text labels from the chart', async () => {
    const pred = PRED.map((d, i) => (i === 1 ? { ...d, turnPoint: 'peak' } : d));
    renderPred({ predictedData: pred as unknown as KLineData[] });
    await flush();

    const predictionLabelCalls = createSeriesMarkersMock.mock.calls.filter(
      (c: unknown[]) => Array.isArray(c[1])
        && (c[1] as Array<{ text?: string }>).some((m) => m.text === '预测顶' || m.text === '预测底'),
    );
    expect(predictionLabelCalls).toHaveLength(0);
  });

  it('renders T+0 entry markers when showTaoT is enabled', async () => {
    const closes: number[] = [];
    for (let i = 0; i < 20; i++) closes.push(10 + i * 0.02);
    for (let i = 0; i < 15; i++) closes.push(10.38 + i * 0.08 + i * i * 0.002);
    const hist = closes.map((c, i) => ({
      time: `2026-08-${String(4 + i).padStart(2, '0')}`,
      open: c,
      high: c,
      low: c,
      close: c,
      volume: 1000,
    }));
    render(
      <MultiPeriodKLineChart stockCode="600519" periods={[]} historicalData={hist as unknown as KLineData[]} showTaoT />,
    );
    await flush();

    const markerCalls = createSeriesMarkersMock.mock.calls.filter(
      (c: unknown[]) => Array.isArray(c[1]) && (c[1] as Array<{ shape: string }>).some((m) => m.shape === 'arrowUp'),
    );
    expect(markerCalls.length).toBeGreaterThan(0);
  });

  it('clamps crosshair sync ranges to the hard right boundary', async () => {
    renderPred();
    await flush();

    const mainChart = charts[0];
    const timeScale = mainChart.timeScale();
    const handler = timeScale.subscribeVisibleLogicalRangeChange.mock.calls.at(-1)?.[0];

    act(() => {
      handler({ from: 80, to: 200 });
    });

    expect(timeScale.setVisibleLogicalRange).toHaveBeenCalledWith(
      expect.objectContaining({ from: -1 }),
    );
  });

  it('分时：均价线在数据到达前即创建，数据到达后渲染真实分钟线并适配视图', async () => {
    const { rerender } = render(
      <MultiPeriodKLineChart stockCode="600519" periods={[]} activePeriod="1min" historicalData={[]} />,
    );
    await flush();

    const mainChart = charts[0];
    const ts = mainChart.timeScale();

    // 直接切分时（数据异步未到）：区域分时线 + 均价线 + 左侧标尺 Series 均已创建
    expect(seriesList.length).toBe(3);
    // 初始视图：锁 {-0.5, 240.5} 让空白尾部铺满全天（09:30-15:00）
    expect(ts.setVisibleLogicalRange).toHaveBeenCalledWith(
      expect.objectContaining({ from: -0.5, to: 240.5 }),
    );

    // 模拟分时数据异步到达（30 根分钟线，从 09:30 起）
    const dayStart = Math.floor(1755300000 / 86400) * 86400; // 任意交易日 00:00（+08:00 口径）
    const t0 = dayStart + (9 * 60 + 30) * 60; // 09:30
    const intraday = Array.from({ length: 30 }, (_, i) => ({
      time: t0 + i * 60,
      open: 10 + i * 0.01,
      high: 10 + i * 0.02,
      low: 10 - i * 0.01,
      close: 10 + i * 0.01,
      volume: 1000 + i,
    }));
    rerender(
      <MultiPeriodKLineChart stockCode="600519" periods={[]} activePeriod="1min" historicalData={intraday as unknown as KLineData[]} />,
    );
    await flush();

    // 面积线：30 根真实分钟K线 + 211 个全天空白槽位（铺满 09:30-15:00）
    const areaCalls = seriesList[0].setData.mock.calls.flatMap((c: unknown[]) => (Array.isArray(c[0]) ? c[0] : []));
    const lastArea = areaCalls[areaCalls.length - 1] as any;
    expect(areaCalls.length).toBe(241);
    // 最后一根真实K线（09:59）之后全部为无 value 的空白槽位，末尾贴 15:00
    expect(areaCalls[29]).toEqual(expect.objectContaining({ time: t0 + 29 * 60, value: 10.29 }));
    expect(lastArea.value).toBeUndefined();
    expect(Number(lastArea.time)).toBe(dayStart + 15 * 60 * 60);
    // 均价线 VWAP：真实分钟计算 + 同样铺满全天空白槽位
    const vwapCalls = seriesList[1].setData.mock.calls.flatMap((c: unknown[]) => (Array.isArray(c[0]) ? c[0] : []));
    expect(vwapCalls.length).toBe(241);
    expect(vwapCalls[0]).toEqual(expect.objectContaining({ time: t0, value: 10 }));
  });

  it('renders MA lines without legend labels over the chart', async () => {
    renderPred();
    await flush();

    expect(screen.queryByText('MA5')).not.toBeInTheDocument();
    expect(screen.queryByText('MA10')).not.toBeInTheDocument();
    expect(screen.queryByText('MA20')).not.toBeInTheDocument();
    expect(screen.queryByText('均线走势与趋势研判')).not.toBeInTheDocument();
  });

  it('renders the prediction overlay once funnel coordinates resolve', async () => {
    const { container } = renderPred({ predictedData: PRED, isDark: true });
    await flush();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });

    // 深色主题下预测区域使用暖色半透明背景
    expect(container.innerHTML).toContain('rgba(60, 30, 20, 0.28)');
  });

  it('aligns the prediction overlay and background to the real predicted candles only', async () => {
    const { container } = renderPred({ predictedData: PRED });
    await flush();

    const mainChart = charts[0];
    const timeScale = mainChart.timeScale();
    timeScale.timeToCoordinate.mockImplementation((time: string) => {
      if (time === '2026-06-01') return 105;
      if (time === '2026-06-02') return 125;
      return 90;
    });
    timeScale.options.mockReturnValue({ barSpacing: 10 });

    const overlayHandler = timeScale.subscribeVisibleLogicalRangeChange.mock.calls[0][0];
    act(() => {
      overlayHandler({ from: 80, to: 95 });
    });

    const overlay = Array.from(container.querySelectorAll<HTMLElement>('div')).find((element) =>
      element.style.position === 'absolute'
      && element.style.height === '100%'
      && element.style.borderLeft.includes('dashed'),
    );

    expect(overlay).toHaveStyle({ left: '100px', width: '30px' });
    expect(screen.queryByText('06-01→06-02')).not.toBeInTheDocument();
    expect(screen.queryByText(/2日预测/)).not.toBeInTheDocument();

    timeScale.timeToCoordinate.mockImplementation((time: string) => {
      if (time === '2026-06-01') return 205;
      if (time === '2026-06-02') return 245;
      return 90;
    });
    timeScale.width.mockReturnValue(600);
    const timeRangeHandler = timeScale.subscribeVisibleTimeRangeChange.mock.calls[0][0];
    act(() => {
      timeRangeHandler({ from: '2026-06-01', to: '2026-06-02' });
    });

    expect(overlay).toHaveStyle({ left: '200px', width: '50px' });

    const backgroundTimes = seriesList
      .flatMap((series) => series.setData.mock.calls)
      .map((call) => call[0])
      .filter((data) =>
        Array.isArray(data)
        && data.length > 0
        && data.some((point: any) => point.time === '2026-06-01' || point.time === '2026-06-02')
        && data.every((point: any) => point.value === 100),
      )
      .flatMap((data) => data.map((point: any) => point.time));

    expect(backgroundTimes).toContain('2026-06-01');
    expect(backgroundTimes).toContain('2026-06-02');
    expect(backgroundTimes).not.toContain(HIST[HIST.length - 1].time);
  });

  it('预测未返回时按 predLen 预留未来槽位，右边界扩展到当天+N', async () => {
    const hist = HIST.slice(0, 20);
    renderPred({ historicalData: hist, predictedData: [], predLen: 3 });
    await flush();

    // 图表创建时即预留 3 根未来槽位并放开右边缘吸附
    const opts = createChartMock.mock.calls[0][1] as any;
    expect(opts.timeScale.rightOffset).toBe(3);
    expect(opts.timeScale.fixRightEdge).toBe(false);

    // 初始视窗 to = 历史 20 + 预留 3
    const mainTs = charts[0].timeScale();
    expect(mainTs.setVisibleLogicalRange).toHaveBeenCalledWith(
      expect.objectContaining({ from: 0, to: 23 }),
    );
    // 不应退化为 fitContent（那会让右边界停在当天）
    expect(mainTs.fitContent).not.toHaveBeenCalled();
  });

  it('纯占位未来 K 线同样驱动视窗扩展到当天+N', async () => {
    const hist = HIST.slice(0, 20);
    const placeholders = [
      { time: '2026-06-01' },
      { time: '2026-06-02' },
      { time: '2026-06-03' },
    ];
    renderPred({ historicalData: hist, predictedData: placeholders, predLen: 3 });
    await flush();

    const mainTs = charts[0].timeScale();
    expect(mainTs.setVisibleLogicalRange).toHaveBeenCalledWith(
      expect.objectContaining({ from: 0, to: 23 }),
    );
  });

  it('预测到达后收回预留槽位，右边缘恢复吸附', async () => {
    const hist = HIST.slice(0, 20);
    const { rerender } = render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={[]}
        historicalData={hist}
        predictedData={[]}
        predLen={3}
      />,
    );
    await flush();

    const real = [
      { time: '2026-06-01', open: 19, high: 20, low: 18.5, close: 19.6, volume: 8000 },
      { time: '2026-06-02', open: 19.6, high: 20.2, low: 19.1, close: 20, volume: 9000 },
      { time: '2026-06-03', open: 20, high: 20.5, low: 19.8, close: 20.3, volume: 9500 },
    ];

    await act(async () => {
      rerender(
        <MultiPeriodKLineChart
          stockCode="600519"
          periods={[]}
          historicalData={hist}
          predictedData={real as any}
          predLen={3}
        />,
      );
    });
    await flush();

    // applyOptions 中被同步为 rightOffset: 0 / fixRightEdge: true
    const mainChart = charts[0];
    const synced = mainChart.applyOptions.mock.calls
      .map((c: any) => c[0]?.timeScale)
      .filter(Boolean);
    expect(synced.some((ts: any) => ts.rightOffset === 0 && ts.fixRightEdge === true)).toBe(true);
  });

  it('keeps sync and overlay subscriptions alive across data updates', async () => {
    const { rerender } = renderPred();
    await flush();
    rerender(
      <MultiPeriodKLineChart stockCode="600519" periods={[]} historicalData={HIST} predictedData={PRED} />,
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });

    expect(createChartMock).toHaveBeenCalled();
    expect(charts.length).toBeGreaterThan(0);
  });
});
