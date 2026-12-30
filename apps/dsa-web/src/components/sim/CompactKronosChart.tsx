import React, { useEffect, useMemo, useRef } from 'react';
import {
  AreaSeries,
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  LineStyle,
  createChart,
  type AutoscaleInfo,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type SeriesType,
  type Time,
} from 'lightweight-charts';
import type { JiayiDynamicForecast, JiayiPrediction } from '../../api/jiayiScore';
import type { KLineBar } from '../../api/kline';
import type { MonitorChartPeriod } from '../../stores/multiStockMonitorStore';
import { normalizeKLineTime } from '../../utils/klineNormalize';
import { buildOhlcRangeLines, mergeOhlcRangeIntoPriceRange } from './compactKronosChartLines';
import {
  mergeLiveIntoBars,
  sliceBarsForPeriod,
  type ChartBar,
  type LiveQuoteSlice,
} from './compactKronosLive';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

interface CompactKronosChartProps {
  stockCode: string;
  bars: KLineBar[];
  prediction?: JiayiPrediction | null;
  intradayForecast?: JiayiDynamicForecast | null;
  /** 实时行情，用于增量刷新最后一根 K 线（不传则只跟随 SWR 快照） */
  liveQuote?: LiveQuoteSlice | null;
  period: MonitorChartPeriod;
  height: number;
  loading?: boolean;
  error?: string | null;
}

const cssColor = (name: string, fallback: string): string => {
  if (typeof window === 'undefined') return fallback;
  const value = window.getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  if (!value) return fallback;
  // 设计 token 多为裸 HSL 三元组（如暗色主题的 "210 33% 98%"），
  // 直接交给图表库会解析失败并回退成黑色，导致暗色主题下坐标轴文字看不见。
  return /^[\d.]/.test(value) ? `hsl(${value})` : value;
};

const finite = (value: unknown): number | null => {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
};

export const CompactKronosChart: React.FC<CompactKronosChartProps> = ({
  stockCode,
  bars,
  prediction,
  intradayForecast,
  liveQuote = null,
  period,
  height,
  loading = false,
  error = null,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const predictionSeriesRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const intradayLineRefs = useRef<IPriceLine[]>([]);
  const colorsRef = useRef<{
    text: string;
    grid: string;
    up: string;
    down: string;
  } | null>(null);
  /** 上一次写入 series 的数据指纹，用于判断能否走增量 update */
  const dataSignatureRef = useRef<{
    length: number;
    firstTime: string;
    lastTime: string;
  } | null>(null);
  const fittedRef = useRef(false);

  const history = useMemo(() => {
    const seen = new Set<string>();
    const normalized = sliceBarsForPeriod(bars, period)
      .map((bar): ChartBar | null => {
        const time = normalizeKLineTime(bar.date, period);
        const open = finite(bar.open);
        const high = finite(bar.high);
        const low = finite(bar.low);
        const close = finite(bar.close);
        if (
          !time
          || seen.has(String(time))
          || open == null
          || high == null
          || low == null
          || close == null
        ) {
          return null;
        }
        seen.add(String(time));
        return { time, open, high, low, close, rawDate: bar.date };
      })
      .filter((bar): bar is ChartBar => Boolean(bar));
    // 实时行情并入尾巴：同引用返回时说明没有变化，不触发下游重绘
    return mergeLiveIntoBars(normalized, period === '1min' ? '1min' : 'day', liveQuote);
  }, [bars, period, liveQuote]);

  const predictionCandle = useMemo(() => {
    const open = finite(prediction?.open);
    const high = finite(prediction?.high);
    const low = finite(prediction?.low);
    const close = finite(prediction?.close);
    const targetDate = String(prediction?.targetDate || '').slice(0, 10);
    const targetTime = normalizeKLineTime(targetDate, 'day');
    const last = history.at(-1);
    if (
      !last
      || !targetTime
      || String(targetTime) <= String(last.time)
      || open == null
      || high == null
      || low == null
      || close == null
    ) {
      return null;
    }
    return {
      time: targetTime as Time,
      open,
      high,
      low,
      close,
      previousClose: finite(prediction?.prevClose) ?? last.close,
    };
  }, [history, prediction]);

  /** 分时颜色跟随当日涨跌方向（红涨绿跌），与日线蜡烛保持同一套醒目红绿 */
  const intradayRising = useMemo(() => {
    const last = history.at(-1);
    const base = finite(prediction?.prevClose) ?? history[0]?.open ?? null;
    if (!last || base == null || base <= 0) return true;
    return last.close >= base;
  }, [history, prediction]);

  // ── 创建 / 销毁：只在周期变化时重建，数据更新走增量 ──────────────────
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return undefined;

    const text = cssColor('--foreground', palette('blue-47'));
    const grid = cssColor('--border', palette('blue-21'));
    const up = cssColor('--kline-up', palette('red-20'));
    const down = cssColor('--kline-down', palette('green-01'));
    colorsRef.current = { text, grid, up, down };
    const intradayColor = up;

    const chart = createChart(container, {
      autoSize: true,
      height,
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: text,
        fontSize: 10,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: grid, visible: false },
        horzLines: { color: grid, visible: true },
      },
      rightPriceScale: {
        borderVisible: false,
        scaleMargins: { top: 0.12, bottom: 0.08 },
      },
      timeScale: {
        borderVisible: false,
        rightOffset: 2,
        barSpacing: period === '1min' ? 2.2 : 5,
        minBarSpacing: 2,
        timeVisible: period === '1min',
        secondsVisible: false,
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { labelVisible: true, style: LineStyle.Dotted },
        horzLine: { labelVisible: true, style: LineStyle.Dotted },
      },
      localization: {
        priceFormatter: (value: number) => value.toFixed(2),
      },
      handleScroll: {
        mouseWheel: false,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: {
        axisPressedMouseMove: true,
        mouseWheel: false,
        pinch: true,
      },
    });
    chartRef.current = chart;

    const candles = period === '1min'
      ? chart.addSeries(AreaSeries, {
          lineColor: intradayColor,
          topColor: `${intradayColor}35`,
          bottomColor: `${intradayColor}02`,
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerRadius: 3,
        })
      : chart.addSeries(CandlestickSeries, {
          upColor: up,
          downColor: down,
          borderVisible: false,
          wickUpColor: up,
          wickDownColor: down,
          priceLineVisible: false,
          lastValueVisible: false,
        });
    candleRef.current = candles;
    predictionSeriesRef.current = period === 'day'
      ? chart.addSeries(CandlestickSeries, {
          upColor: `${up}99`,
          downColor: `${down}99`,
          borderVisible: false,
          wickUpColor: `${up}99`,
          wickDownColor: `${down}99`,
          priceLineVisible: false,
          lastValueVisible: true,
        })
      : null;
    // 新建 series 后旧的指纹与视野状态失效，等数据 effect 重新写入
    dataSignatureRef.current = null;
    fittedRef.current = false;

    return () => {
      intradayLineRefs.current = [];
      candleRef.current = null;
      predictionSeriesRef.current = null;
      chartRef.current = null;
      dataSignatureRef.current = null;
      chart.remove();
    };
  }, [height, period]);

  // ── 分时线颜色：跟随当日涨跌方向 ────────────────────────────────────
  useEffect(() => {
    const series = candleRef.current;
    const colors = colorsRef.current;
    if (!series || !colors || period !== '1min') return;
    const line = intradayRising ? colors.up : colors.down;
    series.applyOptions({
      lineColor: line,
      topColor: `${line}35`,
      bottomColor: `${line}02`,
    } as never);
  }, [intradayRising, period]);

  // ── 数据写入：同长度同末根时间走 update，其余才 setData ───────────────
  useEffect(() => {
    const series = candleRef.current;
    const chart = chartRef.current;
    if (!series || !chart) return;

    if (history.length === 0) {
      series.setData([]);
      dataSignatureRef.current = null;
      return;
    }

    const payload = period === '1min'
      ? history.map((bar) => ({ time: bar.time as Time, value: bar.close }))
      : history.map((bar) => ({
          time: bar.time as Time,
          open: bar.open,
          high: bar.high,
          low: bar.low,
          close: bar.close,
        }));

    const firstTime = String(payload[0].time);
    const lastTime = String(payload[payload.length - 1].time);
    const signature = { length: payload.length, firstTime, lastTime };
    const prev = dataSignatureRef.current;

    const appended = Boolean(
      prev
      && payload.length === prev.length + 1
      && prev.firstTime === firstTime
      && String(payload[payload.length - 2].time) === prev.lastTime,
    );
    const tailOnly = Boolean(
      prev
      && payload.length === prev.length
      && prev.firstTime === firstTime
      && prev.lastTime === lastTime,
    );

    if (appended || tailOnly) {
      // 增量：用户当前缩放位置保持不变，只推最后一根
      series.update(payload[payload.length - 1] as never);
      if (appended) chart.timeScale().scrollToRealTime();
    } else {
      const range = prev ? chart.timeScale().getVisibleLogicalRange() : null;
      series.setData(payload as never);
      if (range) {
        chart.timeScale().setVisibleLogicalRange(range);
      } else if (!fittedRef.current) {
        chart.timeScale().fitContent();
        fittedRef.current = true;
      }
    }
    dataSignatureRef.current = signature;
  }, [history, period]);

  // ── 次日预测蜡烛（仅日线） ──────────────────────────────────────────
  useEffect(() => {
    const series = predictionSeriesRef.current;
    if (!series) return;
    if (!predictionCandle) {
      series.setData([]);
      return;
    }
    series.setData([
      {
        time: predictionCandle.time,
        open: predictionCandle.open,
        high: predictionCandle.high,
        low: predictionCandle.low,
        close: predictionCandle.close,
      },
    ]);
    if (!fittedRef.current) {
      chartRef.current?.timeScale().fitContent();
      fittedRef.current = true;
    }
  }, [predictionCandle]);

  // ── H/L 阈值虚线 ────────────────────────────────────────────────────
  useEffect(() => {
    const series = candleRef.current;
    if (!series) return;
    for (const line of intradayLineRefs.current) {
      series.removePriceLine(line);
    }
    intradayLineRefs.current = [];
    // H/L 虚线以固定预测四价为准，与卡片上方「Kronos 预测 OHLC」保持同一口径
    const rangeSource = prediction ?? intradayForecast;
    const rangeLines = buildOhlcRangeLines(rangeSource);
    for (const line of rangeLines) {
      intradayLineRefs.current.push(
        series.createPriceLine({
          price: line.price,
          color: line.key === 'high'
            ? cssColor('--kline-up', palette('red-20'))
            : cssColor('--kline-down', palette('green-01')),
          lineWidth: 2,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: line.label,
        }),
      );
    }
    // 价格轴必须容纳 H/L：否则预测高低点越界时虚线会被挤出可视区。
    // 越界时让图表压缩蜡烛/分时的垂直跨度（收紧显示），而不是裁掉 H/L。
    series.applyOptions({
      autoscaleInfoProvider: rangeLines.length > 0
        ? (original: () => AutoscaleInfo | null): AutoscaleInfo | null => {
            const info = original();
            const priceRange = mergeOhlcRangeIntoPriceRange(
              info?.priceRange ?? null,
              rangeSource,
            );
            return priceRange ? { priceRange } : info;
          }
        : undefined,
    });
  }, [period, prediction, intradayForecast]);

  return (
    <div
      className="@container relative overflow-hidden rounded-md border border-border/45 bg-background/30"
      data-testid={`compact-kronos-chart-${stockCode}`}
    >
      <div className="pointer-events-none absolute left-2 right-2 top-1.5 z-10 flex min-w-0 flex-nowrap items-center gap-1.5 overflow-hidden text-microToken font-medium text-muted-text">
        <span className="shrink-0 rounded bg-background/75 px-1.5 py-0.5">
          {period === '1min' ? uiText('auto.components.410') : uiText('auto.components.2058')}
        </span>
        {predictionCandle ? (
          <span className="hidden shrink-0 rounded border border-cyan/25 bg-cyan/10 px-1.5 py-0.5 text-cyan @[190px]:inline">
            Kronos · {String(prediction?.targetDate || '').slice(5, 10)}
          </span>
        ) : null}
        {intradayForecast ? (
          <span className="hidden shrink-0 rounded border border-warning/25 bg-warning/10 px-1.5 py-0.5 text-warning @[260px]:inline">
            {uiText('auto.components.2059')}
          </span>
        ) : null}
      </div>
      <div ref={containerRef} style={{ height }} className="w-full" />
      {loading && history.length === 0 ? (
        <div className="absolute inset-0 flex items-center justify-center bg-background/55 text-xs text-muted-text">
          {uiText('auto.components.2060')}
        </div>
      ) : null}
      {!loading && history.length === 0 ? (
        <div className="absolute inset-0 flex items-center justify-center px-4 text-center text-xs text-muted-text">
          {error || uiText('auto.components.2061')}
        </div>
      ) : null}
    </div>
  );
};

export default CompactKronosChart;
