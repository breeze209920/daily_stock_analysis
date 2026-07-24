/**
 * MultiPeriodKLineChart
 *
 * 个股多周期同屏 K 线图表组件
 * - 支持 N 个周期叠加（日/周/月/分钟线）
 * - 每个周期使用不同线型 + 不同颜色区分
 * - 历史 AI 分析分值节点标注，点击跳转报告
 * - MACD 子图面板
 * - 技术评分徽章展示
 *
 * 依赖：lightweight-charts v5（addSeries API）
 */

import type React from 'react';
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  createChart,
  ColorType,
  CrosshairMode,
  LineStyle,
  CandlestickSeries,
  LineSeries,
  HistogramSeries,
  createSeriesMarkers,
  type IChartApi,
  type ISeriesApi,
  type SeriesType,
  type Time,
  type MouseEventParams,
  type LogicalRange,
} from 'lightweight-charts';
import type { KLinePeriodData, KLinePeriod } from '../../api/kline';
import { Maximize, Minimize, Wand2, EyeOff } from 'lucide-react';

// ─── 周期样式配置 ────────────────────────────────────────────────────────────

interface PeriodStyle {
  label: string;
  upColor: string;
  downColor: string;
  maColor: string;
  lineStyle: LineStyle;
  lineWidth: 1 | 2 | 3;
}

const PERIOD_STYLES: Record<KLinePeriod, PeriodStyle> = {
  day:    { label: '日线',  upColor: '#26a69a', downColor: '#ef5350', maColor: '#2196F3', lineStyle: LineStyle.Solid,       lineWidth: 2 },
  week:   { label: '周线',  upColor: '#00bcd4', downColor: '#ff7043', maColor: '#9c27b0', lineStyle: LineStyle.Dashed,      lineWidth: 2 },
  month:  { label: '月线',  upColor: '#4caf50', downColor: '#e91e63', maColor: '#ff9800', lineStyle: LineStyle.Dotted,      lineWidth: 3 },
  '60min':{ label: '60分',  upColor: '#26a69a', downColor: '#ef5350', maColor: '#607d8b', lineStyle: LineStyle.LargeDashed,  lineWidth: 1 },
  '30min':{ label: '30分',  upColor: '#00bcd4', downColor: '#ff7043', maColor: '#795548', lineStyle: LineStyle.SparseDotted, lineWidth: 1 },
  '15min':{ label: '15分',  upColor: '#4caf50', downColor: '#e91e63', maColor: '#009688', lineStyle: LineStyle.Dotted,      lineWidth: 1 },
  '5min': { label: '5分',   upColor: '#8bc34a', downColor: '#ff5722', maColor: '#3f51b5', lineStyle: LineStyle.Dashed,      lineWidth: 1 },
};

function getSentimentColor(score: number): string {
  if (score >= 75) return '#22c55e';
  if (score >= 55) return '#84cc16';
  if (score >= 45) return '#eab308';
  if (score >= 25) return '#f97316';
  return '#ef4444';
}

// ─── Props ───────────────────────────────────────────────────────────────────

export interface MultiPeriodKLineChartProps {
  stockCode: string;
  stockName?: string;
  periods: KLinePeriodData[];
  activePeriod?: KLinePeriod;
  showMACD?: boolean;
  height?: number;
  onAnnotationClick?: (reportId: number) => void;
  isDark?: boolean;
  className?: string;
}

// ─── 组件 ────────────────────────────────────────────────────────────────────

export const MultiPeriodKLineChart: React.FC<MultiPeriodKLineChartProps> = ({
  periods,
  activePeriod: activePeriodProp,
  showMACD = true,
  height = 420,
  onAnnotationClick,
  isDark,
  className = '',
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const macdRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const macdChartRef = useRef<IChartApi | null>(null);
  const seriesMapRef = useRef<Map<string, ISeriesApi<SeriesType>>>(new Map());
  const maSeriesRef = useRef<ISeriesApi<SeriesType>[]>([]);
  const macdSeriesRef = useRef<{
    macd?: ISeriesApi<'Line'>;
    signal?: ISeriesApi<'Line'>;
    hist?: ISeriesApi<'Histogram'>;
  }>({});

  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isPredictionVisible, setIsPredictionVisible] = useState(false);
  const [predictionX, setPredictionX] = useState<number | null>(null);
  const predictionStartDateRef = useRef<string | null>(null);

  const activePeriod = activePeriodProp ?? (periods[0]?.period as KLinePeriod) ?? 'day';
  const [selectedPeriod, setSelectedPeriod] = useState<KLinePeriod>(activePeriod);
  const [tooltip, setTooltip] = useState<{
    date: string;
    info: string;
    score?: number;
    reportId?: number;
  } | null>(null);

  const dark = isDark ?? document.documentElement.classList.contains('dark');
  const bgColor = 'transparent';
  const textColor = dark ? '#d1d5db' : '#374151';
  const gridColor = dark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';

  const updatePredictionOverlay = useCallback(() => {
    if (!chartRef.current || !predictionStartDateRef.current) return;
    const x = chartRef.current.timeScale().timeToCoordinate(predictionStartDateRef.current as Time);
    setPredictionX(x);
  }, []);

  // ─── 主图初始化 ──────────────────────────────────────────────────────────
  useLayoutEffect(() => {
    if (!containerRef.current) return;
    const chart = createChart(containerRef.current, {
      layout: { background: { type: ColorType.Solid, color: bgColor }, textColor, fontSize: 11 },
      grid: { vertLines: { color: gridColor }, horzLines: { color: gridColor } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: gridColor, scaleMargins: { top: 0.08, bottom: 0.08 } },
      timeScale: { 
        borderColor: gridColor, 
        timeVisible: true, 
        secondsVisible: false,
        rightOffset: 0,
        fixRightEdge: true,
        shiftVisibleRangeOnNewBar: true,
        rightBarStaysOnScroll: true,
      },
      width: containerRef.current.clientWidth,
      height,
    });
    chartRef.current = chart;

    chart.subscribeCrosshairMove((param: MouseEventParams) => {
      if (!param.point || !param.time) { setTooltip(null); return; }
      const mainSeries = seriesMapRef.current.get(selectedPeriod);
      if (!mainSeries) return;
      const priceData = param.seriesData.get(mainSeries);
      if (!priceData) { setTooltip(null); return; }
      const dateStr = typeof param.time === 'string' ? param.time : String(param.time);
      const activePData = periods.find((p) => p.period === selectedPeriod);
      const annotatedBar = activePData?.bars.find((b) => b.date === dateStr);
      const score = annotatedBar?.sentimentScore;
      const reportId = annotatedBar?.reportId;

      let info = dateStr;
      if ('open' in priceData) {
        const b = priceData as { open: number; high: number; low: number; close: number };
        info = `O:${b.open}  H:${b.high}  L:${b.low}  C:${b.close}`;
      } else if ('value' in priceData) {
        info = `${(priceData as { value: number }).value}`;
      }
      setTooltip({ date: dateStr, info, score, reportId });
    });

    let resizeTimer: ReturnType<typeof setTimeout> | null = null;
    let currentWidth = 0;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const w = Math.floor(entry.contentRect.width);
      if (w > 0 && Math.abs(w - currentWidth) > 1) {
        currentWidth = w;
        if (resizeTimer !== null) clearTimeout(resizeTimer);
        resizeTimer = setTimeout(() => {
          try {
            chart.applyOptions({ width: w });
          } catch { /* ignore: chart may already be removed when resize fires */ }
        }, 100);
      }
    });
    observer.observe(containerRef.current);

    chart.timeScale().subscribeVisibleTimeRangeChange(updatePredictionOverlay);
    chart.timeScale().subscribeSizeChange(updatePredictionOverlay);

    // 捕获 ref 当前值，避免 cleanup 时 ref 已变更
    const seriesMap = seriesMapRef.current;
    const maSeriesArr = maSeriesRef;

    return () => {
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      observer.disconnect();
      chart.remove();
      chartRef.current = null;
      seriesMap.clear();
      maSeriesArr.current = [];
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dark]);

  // ─── MACD 子图初始化 ─────────────────────────────────────────────────────
  useLayoutEffect(() => {
    if (!showMACD || !macdRef.current) return;
    const chart = createChart(macdRef.current, {
      layout: { background: { type: ColorType.Solid, color: bgColor }, textColor, fontSize: 10 },
      grid: { vertLines: { color: gridColor }, horzLines: { color: gridColor } },
      rightPriceScale: { borderColor: gridColor, scaleMargins: { top: 0.1, bottom: 0.1 } },
      timeScale: { 
        borderColor: gridColor, 
        timeVisible: true, 
        secondsVisible: false,
        rightOffset: 0,
        fixRightEdge: true,
        shiftVisibleRangeOnNewBar: true,
        rightBarStaysOnScroll: true,
      },
      crosshair: { mode: CrosshairMode.Normal },
      width: macdRef.current.clientWidth,
      height: 120,
    });
    macdChartRef.current = chart;

    // lightweight-charts v5: 使用 addSeries(SeriesConstructor, options)
    macdSeriesRef.current.macd = chart.addSeries(LineSeries, {
      color: '#2196F3', lineWidth: 1, title: 'DIF',
    });
    macdSeriesRef.current.signal = chart.addSeries(LineSeries, {
      color: '#FF9800', lineWidth: 1, title: 'DEA',
    });
    macdSeriesRef.current.hist = chart.addSeries(HistogramSeries, {
      color: '#26a69a',
      priceFormat: { type: 'price', precision: 4, minMove: 0.0001 },
      title: 'MACD',
    });

    let macdResizeTimer: ReturnType<typeof setTimeout> | null = null;
    let macdCurrentWidth = 0;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const w = Math.floor(entry.contentRect.width);
      if (w > 0 && Math.abs(w - macdCurrentWidth) > 1) {
        macdCurrentWidth = w;
        if (macdResizeTimer !== null) clearTimeout(macdResizeTimer);
        macdResizeTimer = setTimeout(() => {
          try {
            chart.applyOptions({ width: w });
          } catch { /* ignore: chart may already be removed when resize fires */ }
        }, 100);
      }
    });
    observer.observe(macdRef.current);

    return () => {
      if (macdResizeTimer !== null) clearTimeout(macdResizeTimer);
      observer.disconnect();
      chart.remove();
      macdChartRef.current = null;
      macdSeriesRef.current = {};
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showMACD, dark]);

  // ─── 数据渲染 ────────────────────────────────────────────────────────────
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || periods.length === 0) return;

    const activePData = periods.find((p) => p.period === selectedPeriod);
    if (!activePData || activePData.bars.length === 0) return;

    const style = PERIOD_STYLES[selectedPeriod] ?? PERIOD_STYLES.day;

    // 清除旧 series
    seriesMapRef.current.forEach((s) => { try { chart.removeSeries(s); } catch { /* ignore */ } });
    seriesMapRef.current.clear();
    maSeriesRef.current.forEach((s) => { try { chart.removeSeries(s); } catch { /* ignore */ } });
    maSeriesRef.current = [];

    // 主 K 线 series（v5 API）
    const mainSeries = chart.addSeries(CandlestickSeries, {
      upColor: style.upColor,
      downColor: style.downColor,
      borderUpColor: style.upColor,
      borderDownColor: style.downColor,
      wickUpColor: style.upColor,
      wickDownColor: style.downColor,
    });
    seriesMapRef.current.set(selectedPeriod, mainSeries);

    const candles = activePData.bars
      .filter((b) => b.open != null && b.high != null && b.low != null && b.close != null)
      .map((b) => ({
        time: b.date as Time,
        open: b.open!,
        high: b.high!,
        low: b.low!,
        close: b.close!,
      }));

    // Generate fake prediction data (5 days) for demonstration
    const PREDICTION_DAYS = 5;
    if (candles.length > 0) {
      const lastCandle = candles[candles.length - 1];
      const lastDate = new Date(lastCandle.time as string);
      let currentPrice = lastCandle.close;
      
      for (let i = 1; i <= PREDICTION_DAYS; i++) {
        lastDate.setDate(lastDate.getDate() + 1);
        if (lastDate.getDay() === 0 || lastDate.getDay() === 6) {
           i--;
           continue;
        }
        if (i === 1) {
          predictionStartDateRef.current = lastDate.toISOString().split('T')[0];
        }
        const open = currentPrice;
        const change = currentPrice * (Math.random() * 0.04 - 0.015);
        const close = currentPrice + change;
        const high = Math.max(open, close) + currentPrice * Math.random() * 0.02;
        const low = Math.min(open, close) - currentPrice * Math.random() * 0.02;
        
        candles.push({
          time: lastDate.toISOString().split('T')[0] as Time,
          open, high, low, close,
        });
        currentPrice = close;
      }
    }

    mainSeries.setData(candles);

    // MA 线
    const maColors = ['#2196F3', '#FF9800', '#9C27B0'];
    (['ma5', 'ma10', 'ma20'] as const).forEach((key, idx) => {
      const maData = activePData.bars
        .filter((b) => b[key] != null)
        .map((b) => ({ time: b.date as Time, value: b[key]! }));
      if (maData.length === 0) return;
      const s = chart.addSeries(LineSeries, {
        color: maColors[idx],
        lineWidth: 1,
        lineStyle: LineStyle.Solid,
        priceLineVisible: false,
        lastValueVisible: false,
        title: key.toUpperCase(),
      });
      s.setData(maData);
      maSeriesRef.current.push(s);
    });

    // 分值气泡 markers
    const markers = activePData.bars
      .filter((b) => b.sentimentScore != null && b.reportId != null)
      .map((b) => ({
        time: b.date as Time,
        position: 'aboveBar' as const,
        shape: 'circle' as const,
        color: getSentimentColor(b.sentimentScore!),
        text: String(b.sentimentScore),
        size: 1.5,
      }));
    if (markers.length > 0) {
      try {
        // lightweight-charts v5: createSeriesMarkers
        createSeriesMarkers(mainSeries, markers);
      } catch {
        // 如果不支持，静默失败
      }
    }

    // 叠加其他周期折线
    periods
      .filter((p) => p.period !== selectedPeriod && p.bars.length > 0)
      .forEach((pd) => {
        const ps = PERIOD_STYLES[pd.period as KLinePeriod] ?? PERIOD_STYLES.day;
        const lineData = pd.bars
          .filter((b) => b.close != null)
          .map((b) => ({ time: b.date as Time, value: b.close! }));
        if (lineData.length === 0) return;
        const ls = chart.addSeries(LineSeries, {
          color: ps.maColor,
          lineWidth: ps.lineWidth,
          lineStyle: ps.lineStyle,
          priceLineVisible: false,
          lastValueVisible: true,
          title: ps.label,
        });
        ls.setData(lineData);
        seriesMapRef.current.set(pd.period, ls);
      });

    // 默认缩放至最近 60 根 K 线
    const totalLen = candles.length;
    const visibleBars = 60;
    const hardRight = totalLen;
    const applyInitialZoom = () => {
      try {
        chart.timeScale().setVisibleLogicalRange({
          from: Math.max(0, totalLen - visibleBars) as unknown as number,
          to: totalLen as unknown as number,
        } as LogicalRange);
      } catch { /* ignore */ }
    };
    applyInitialZoom();
    setTimeout(applyInitialZoom, 60);

    let isSyncing = false;
    const allCharts = [chart, macdChartRef.current].filter(Boolean) as import('lightweight-charts').IChartApi[];
    allCharts.forEach((c) => {
      c.timeScale().subscribeVisibleLogicalRangeChange((range) => {
        if (!range || isSyncing) return;
        isSyncing = true;

        const span = range.to - range.from;
        let newTo = Math.min(range.to, hardRight);
        let newFrom = newTo - span;
        if (newFrom < -1) { newFrom = -1; newTo = newFrom + span; }

        const clamped = { from: newFrom as any, to: newTo as any };
        const needsFix = Math.abs(range.to - newTo) > 0.5 || Math.abs(range.from - newFrom) > 0.5;
        if (needsFix) {
          try { c.timeScale().setVisibleLogicalRange(clamped); } catch { /* ignore */ }
        }
        
        // Sync with other chart
        allCharts.forEach((other) => {
          if (other !== c) {
            try { other.timeScale().setVisibleLogicalRange(clamped); } catch { /* ignore */ }
          }
        });

        requestAnimationFrame(() => { isSyncing = false; });
      });
    });

    // 强制更新遮罩位置
    setTimeout(updatePredictionOverlay, 50);

    // MACD 子图数据
    if (showMACD && macdChartRef.current && macdSeriesRef.current.macd) {
      const macdData = activePData.bars
        .filter((b) => b.macd != null)
        .map((b) => ({ time: b.date as Time, value: b.macd! }));
      const signalData = activePData.bars
        .filter((b) => b.macdSignal != null)
        .map((b) => ({ time: b.date as Time, value: b.macdSignal! }));
      const histData = activePData.bars
        .filter((b) => b.macdHist != null)
        .map((b) => ({
          time: b.date as Time,
          value: b.macdHist!,
          color: (b.macdHist ?? 0) >= 0 ? '#26a69a' : '#ef5350',
        }));
      macdSeriesRef.current.macd.setData(macdData);
      macdSeriesRef.current.signal?.setData(signalData);
      macdSeriesRef.current.hist?.setData(histData as Parameters<typeof macdSeriesRef.current.hist.setData>[0]);
      const applyMacdZoom = () => {
        try {
          macdChartRef.current?.timeScale().setVisibleLogicalRange({
            from: Math.max(0, totalLen - visibleBars) as unknown as number,
            to: totalLen as unknown as number,
          } as import('lightweight-charts').LogicalRange);
        } catch { /* ignore */ }
      };
      applyMacdZoom();
      setTimeout(applyMacdZoom, 60);
    }
  }, [periods, selectedPeriod, showMACD, updatePredictionOverlay]);

  // 同步外部 activePeriod
  useEffect(() => {
    if (activePeriodProp && activePeriodProp !== selectedPeriod) {
      setSelectedPeriod(activePeriodProp);
    }
  }, [activePeriodProp, selectedPeriod]);

  const activeTechScore = useMemo(
    () => periods.find((p) => p.period === selectedPeriod)?.technicalScore,
    [periods, selectedPeriod],
  );

  const handleTooltipClick = useCallback(() => {
    if (tooltip?.reportId && onAnnotationClick) {
      onAnnotationClick(tooltip.reportId);
    }
  }, [tooltip, onAnnotationClick]);

  const toggleFullscreen = () => {
    setIsFullscreen(!isFullscreen);
  };

  return (
    <div className={`flex flex-col gap-1 ${isFullscreen ? 'fixed inset-0 z-50 bg-background p-4 h-screen w-screen' : className}`}>
      {/* 工具栏 */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-1">
        {/* 周期切换 */}
        <div className="flex flex-wrap items-center gap-1">
          {periods.map((p) => {
            const ps = PERIOD_STYLES[p.period as KLinePeriod] ?? PERIOD_STYLES.day;
            const isActive = p.period === selectedPeriod;
            return (
              <button
                key={p.period}
                type="button"
                onClick={() => setSelectedPeriod(p.period as KLinePeriod)}
                className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition-all ${
                  isActive
                    ? 'bg-primary/15 text-primary ring-1 ring-primary/40'
                    : 'text-secondary-text hover:bg-hover hover:text-foreground'
                }`}
              >
                <span
                  className="inline-block h-0.5 w-4 rounded-full"
                  style={{ backgroundColor: ps.upColor, opacity: isActive ? 1 : 0.5 }}
                />
                {p.periodLabel || ps.label}
                {p.error && <span className="ml-1 text-red-400">!</span>}
              </button>
            );
          })}
        </div>

        {/* 技术评分徽章 */}
        {activeTechScore && (
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            {activeTechScore.compositeScore != null && (
              <span
                className="rounded-full px-2 py-0.5 font-semibold ring-1"
                style={{
                  backgroundColor: `${getSentimentColor(activeTechScore.compositeScore)}22`,
                  color: getSentimentColor(activeTechScore.compositeScore),
                }}
              >
                综合 {activeTechScore.compositeScore}
              </span>
            )}
            {activeTechScore.maAlignment && (
              <span className={`rounded-full px-2 py-0.5 ring-1 ${
                activeTechScore.maAlignment === 'bullish'
                  ? 'bg-green-500/10 text-green-400 ring-green-500/30'
                  : activeTechScore.maAlignment === 'bearish'
                  ? 'bg-red-500/10 text-red-400 ring-red-500/30'
                  : 'bg-yellow-500/10 text-yellow-400 ring-yellow-500/30'
              }`}>
                {activeTechScore.maAlignment === 'bullish' ? '多头排列' : activeTechScore.maAlignment === 'bearish' ? '空头排列' : '均线交叉'}
              </span>
            )}
            {activeTechScore.macdStatus && activeTechScore.macdStatus !== 'neutral' && (
              <span className="rounded-full bg-blue-500/10 px-2 py-0.5 text-blue-400 ring-1 ring-blue-500/30">
                {activeTechScore.macdStatus === 'golden_cross' ? 'MACD 金叉'
                  : activeTechScore.macdStatus === 'death_cross' ? 'MACD 死叉'
                  : activeTechScore.macdStatus === 'bullish_diverge' ? 'MACD 多头'
                  : 'MACD 空头'}
              </span>
            )}
          </div>
        )}

        {/* 右侧操作按钮 */}
        <div className="flex flex-wrap items-center gap-2 ml-auto">
          <button
            type="button"
            onClick={() => setIsPredictionVisible(!isPredictionVisible)}
            className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition-all ${
              isPredictionVisible
                ? 'bg-purple-500/15 text-purple-500 ring-1 ring-purple-500/40'
                : 'bg-secondary text-secondary-text hover:bg-hover hover:text-foreground'
            }`}
          >
            <Wand2 className="h-3.5 w-3.5" />
            预测 5 天
          </button>

          <button
            type="button"
            onClick={toggleFullscreen}
            className="flex items-center gap-1.5 rounded-lg bg-secondary px-2.5 py-1 text-xs font-medium text-secondary-text transition-all hover:bg-hover hover:text-foreground"
          >
            {isFullscreen ? <Minimize className="h-3.5 w-3.5" /> : <Maximize className="h-3.5 w-3.5" />}
            {isFullscreen ? '退出全屏' : '全屏'}
          </button>
        </div>
      </div>

      {/* 主图容器 */}
      <div className={`relative overflow-hidden rounded-xl border border-border/50 ${isFullscreen ? 'flex-1' : ''}`}>
        <div ref={containerRef} style={{ height: isFullscreen ? '100%' : height }} />

        {/* 预测虚化遮罩 */}
        {predictionX !== null && predictionX > 0 && !isPredictionVisible && (
          <div 
            className="absolute top-0 bottom-0 right-0 z-10 backdrop-blur-[6px] bg-background/40 transition-all flex items-center justify-center border-l border-border/50"
            style={{ left: predictionX }}
          >
            <div className="flex flex-col items-center justify-center opacity-70">
              <EyeOff className="mb-2 h-6 w-6 text-foreground/50" />
              <span className="text-xs font-semibold text-foreground/60">预测区域已隐藏</span>
            </div>
          </div>
        )}

        {/* Tooltip */}
        {tooltip && (
          <div
            className={`absolute left-2 top-2 z-10 rounded-lg border border-border/60 bg-card/90 px-3 py-2 text-xs backdrop-blur-sm ${
              tooltip.reportId && onAnnotationClick ? 'cursor-pointer' : ''
            }`}
            onClick={handleTooltipClick}
          >
            <div className="font-mono text-secondary-text">{tooltip.date}</div>
            <div className="mt-0.5 font-mono text-foreground">{tooltip.info}</div>
            {tooltip.score != null && (
              <div
                className="mt-1 inline-flex items-center gap-1 rounded-full px-2 py-0.5"
                style={{
                  backgroundColor: `${getSentimentColor(tooltip.score)}22`,
                  color: getSentimentColor(tooltip.score),
                }}
              >
                <span className="font-semibold">AI 分值 {tooltip.score}</span>
                {tooltip.reportId && onAnnotationClick && (
                  <span className="opacity-70">↗ 查看报告</span>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      {/* MACD 子图 */}
      {showMACD && (
        <div className="overflow-hidden rounded-xl border border-border/50">
          <div className="flex items-center gap-3 px-3 py-1 text-xs text-secondary-text">
            <span className="flex items-center gap-1"><span className="inline-block h-0.5 w-4 rounded-full bg-blue-400" /> DIF</span>
            <span className="flex items-center gap-1"><span className="inline-block h-0.5 w-4 rounded-full bg-orange-400" /> DEA</span>
            <span className="flex items-center gap-1"><span className="inline-block h-2 w-3 rounded-sm bg-teal-400 opacity-70" /> HIST</span>
          </div>
          <div ref={macdRef} />
        </div>
      )}
    </div>
  );
};

export default MultiPeriodKLineChart;
