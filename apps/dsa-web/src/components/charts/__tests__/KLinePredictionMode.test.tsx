import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MultiPeriodKLineChart } from '../MultiPeriodKLineChart';
import type { KLineData } from '../../../utils/quantCalculations';
import { MA5_MARKER_COLORS } from '../../../utils/klineChartShared';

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
    setVisibleLogicalRange: vi.fn(),
    getVisibleLogicalRange: vi.fn(() => null),
    timeToCoordinate: vi.fn(() => 100),
    coordinateToLogical: vi.fn(() => 1),
    logicalToCoordinate: vi.fn(() => 50),
    subscribeVisibleLogicalRangeChange: vi.fn(),
    unsubscribeVisibleLogicalRangeChange: vi.fn(),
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
    const mainChart = charts[0];
    expect(mainChart.addSeries).toHaveBeenCalled();
    expect(seriesList[0].setData).toHaveBeenCalled();
    // 数据更新后至少触发一次 markers 注入（含空列表）
    expect(createSeriesMarkersMock).toHaveBeenCalled();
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

  it('adds prediction turn-point markers to the predicted series', async () => {
    const pred = PRED.map((d, i) => (i === 1 ? { ...d, turnPoint: 'peak' } : d));
    renderPred({ predictedData: pred as unknown as KLineData[] });
    await flush();

    const markerCalls = createSeriesMarkersMock.mock.calls.filter(
      (c: unknown[]) => Array.isArray(c[1]) && (c[1] as Array<{ text: string }>).some((m) => m.text === '预测顶'),
    );
    expect(markerCalls.length).toBeGreaterThan(0);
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
    const handler = timeScale.subscribeVisibleLogicalRangeChange.mock.calls[0][0];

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

  it('toggles the MA legend tooltip on hover', async () => {
    renderPred();
    await flush();

    const info = document.querySelector('.cursor-help') as HTMLElement;
    fireEvent.mouseEnter(info);
    expect(screen.getByText('均线走势与趋势研判')).toBeInTheDocument();

    fireEvent.mouseLeave(info);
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
