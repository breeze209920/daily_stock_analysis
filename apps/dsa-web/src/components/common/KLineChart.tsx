import React, { useEffect, useRef, useState } from 'react';
import {
  createChart,
  ColorType,
  CandlestickSeries,
  HistogramSeries,
  LineSeries,
  AreaSeries,
} from 'lightweight-charts';
import type {
  IChartApi,
  HistogramData,
} from 'lightweight-charts';
import { useTheme } from 'next-themes';
import { Info } from 'lucide-react';

import {
  calcMA,
  calcMACD,
  calcRSI,
  calcKDJ,
  calcBOLL,
  type KLineData,
} from '../../utils/quantCalculations';
import { calcMA5Strategy, type BarSignal } from '../../utils/ma5Strategy';
import { calcTaoTSignals } from '../../utils/taoTSignals';
import { barDisplayKey } from '../../utils/klineNormalize';
import { createSeriesMarkers } from 'lightweight-charts';

/** 由预测数据构建置信漏斗数据（86% 主带 / 95% 宽带 / 可靠期限分界） */
function buildFunnelData(predictedData: any[]) {
  const upper: any[] = [];
  const lower: any[] = [];
  const upper95: any[] = [];
  const lower95: any[] = [];
  let reliableCount = predictedData.length;
  for (let i = 0; i < predictedData.length; i++) {
    const d = predictedData[i];
    if (d.upperBound !== undefined) upper.push({ time: d.time, value: d.upperBound });
    if (d.lowerBound !== undefined) lower.push({ time: d.time, value: d.lowerBound });
    if (d.upperBound95 !== undefined) upper95.push({ time: d.time, value: d.upperBound95 });
    if (d.lowerBound95 !== undefined) lower95.push({ time: d.time, value: d.lowerBound95 });
    if (d.reliableHorizon === false && reliableCount === predictedData.length) {
      reliableCount = i;
    }
  }
  return { upper, lower, upper95, lower95, reliableCount };
}

/** 预测拐点 markers（局部顶/底） */
function buildPredMarkers(predictedData: any[], colors: { up: string; down: string }) {
  return predictedData
    .filter((d: any) => d.turnPoint === 'peak' || d.turnPoint === 'trough')
    .map((d: any) => ({
      time: d.time,
      position: d.turnPoint === 'peak' ? ('aboveBar' as const) : ('belowBar' as const),
      shape: d.turnPoint === 'peak' ? ('arrowDown' as const) : ('arrowUp' as const),
      color: d.turnPoint === 'peak' ? colors.down : colors.up,
      text: d.turnPoint === 'peak' ? '预测顶' : '预测底',
      size: 1,
    }));
}

/**
 * 标记时间映射：将信号日期（bar.date 原始形态）映射到图表最终时间坐标。
 * 图表坐标以 bar.time 为准（PredictionPanel 已通过 normalizeKLineBars 归一化）：
 * 分钟线 time 为 Unix 秒时间戳，日线为 YYYY-MM-DD。
 * 兼容未归一化的原始数据（仅 date 字段）时回退到原样 date。
 * 历史缺陷：此前以 'day' 周期二次归一化，分钟线会被截断成日期导致标记错位/叠日。
 */
function buildMarkerTimeMap(data: any[]): Map<string, any> {
  return new Map(data.map((d) => [barDisplayKey(d), d.time ?? d.date]));
}

/**
 * 五大规则信号 markers（MA5 大阳线/买点/减仓/破位/清仓）。
 * 两个 effect（初始化建图 + 数据更新）共用同一构建路径，避免时间映射口径再次漂移。
 */
function buildMa5Markers(data: any[]): any[] {
  const strategy = calcMA5Strategy(data);
  if (!strategy || strategy.signals.length === 0) return [];
  const timeMap = buildMarkerTimeMap(data);
  const signalsByDate = new Map<string, BarSignal[]>();
  strategy.signals.forEach((s) => {
    if (!signalsByDate.has(s.date)) signalsByDate.set(s.date, []);
    signalsByDate.get(s.date)!.push(s);
  });
  return Array.from(signalsByDate.entries())
    .flatMap(([date, sigs]) =>
      sigs.map((s, idx) => ({
        time: (timeMap.get(date) ?? date) as any,
        position: (s.type === 'buy_point' || s.type === 'big_yang') ? 'belowBar' as const : 'aboveBar' as const,
        shape: SIGNAL_SHAPES[s.type] ?? ('circle' as const),
        color: SIGNAL_COLORS[s.type] ?? '#888',
        text: idx === 0 ? ({
          big_yang: 'B', buy_point: 'B', half_sell: 'S', break_ma5: 'S', clear_all: 'S',
        }[s.type] ?? '') : '',
        size: s.type === 'buy_point' || s.type === 'clear_all' ? 2 : 1.5,
      })),
    )
    .sort((a, b) => (String(a.time) < String(b.time) ? -1 : 1));
}

interface KLineChartProps {
  historicalData: KLineData[];
  predictedData?: KLineData[];
  height?: number;
  /** 是否使用 A 股配色（红涨绿跌）默认 true */
  cnColorMode?: boolean;
  /** 是否显示 MA 均线叠加 默认 true */
  showMA?: boolean;
  /** 是否显示成交量副图 默认 true（有数据时自动显示）*/
  showVolume?: boolean;
  /** 是否显示 MACD 副图 默认 false */
  showMACD?: boolean;
  /** 是否显示 RSI 副图 默认 false */
  showRSI?: boolean;
  /** 是否显示 KDJ 副图 默认 false */
  showKDJ?: boolean;
  /** 是否显示 BOLL 通道 默认 false */
  showBOLL?: boolean;
  /** 是否同步双图十字线 默认 true */
  showCrosshairSync?: boolean;
  /** 是否显示预测漏斗（置信区间） 默认 true */
  showFunnel?: boolean;
  /** 是否显示预测 K 线 默认 true */
  showPrediction?: boolean;
  /** 是否显示 做T 信号 默认 false */
  showTaoT?: boolean;
  /** 预测天数（用于显示正确的标题，不依赖实际K线根数） */
  predLen?: number;
  /** 当前选中的周期 */
  selectedPeriod?: string;
  /** 股票名称，用于水印显示 */
  stockName?: string;
}

/** A 股配色：红 = 上涨，绿 = 下跌 */
const CN_COLORS = {
  up:         '#E53935',   // 上涨实体：中国红
  down:       '#00897B',   // 下跌实体：青绿
  predUp:     '#EF9A9A',   // 预测上涨：浅红（区分历史，去紫色 AI 感）
  predDown:   '#80CBC4',   // 预测下跌：浅青绿
  volume:     '#546E7A',   // 历史成交量占位（颜色会被逐 K 线覆盖）
  predVolume: '#8CA0AB',   // 预测成交量：浅蓝灰
};

/** 国际配色（保留备用）*/
const INTL_COLORS = {
  up:         '#26A69A',
  down:       '#EF5350',
  predUp:     '#A5D6A7',
  predDown:   '#FFAB91',
  volume:     '#546E7A',
  predVolume: '#8CA0AB',
};

/** 深色主题图表配色 */
const DARK_CHART = {
  bg:        '#161B26',
  text:      '#C9CDD6',
  grid:      '#1F2636',
  border:    '#2A3344',
  crosshair: '#4A5568',
};

/** 浅色主题图表配色 */
const LIGHT_CHART = {
  bg:        '#FAFBFC',
  text:      '#374151',
  grid:      '#EAECF0',
  border:    '#D1D5DB',
  crosshair: '#9CA3AF',
};

/** MA 均线配置 (仅保留5日生命线，按用户要求) */
const MA_CONFIG = [
  { period: 5,  color: '#F5A623', label: 'MA5 (生命线)'  }, // 黄色
];

const SIGNAL_SHAPES: Record<string, 'circle' | 'arrowUp' | 'arrowDown'> = {
  big_yang: 'circle',
  buy_point: 'arrowUp',
  half_sell: 'arrowDown',
  break_ma5: 'circle',
  clear_all: 'arrowDown',
};

const SIGNAL_COLORS: Record<string, string> = {
  big_yang: '#ef4444',     // 红色实心
  buy_point: '#22c55e',    // 绿色箭头
  half_sell: '#f59e0b',    // 橙色箭头
  break_ma5: '#f97316',    // 橘红警示
  clear_all: '#3b82f6',    // 蓝色离场
};



/** 成交量逐 K 线颜色（联动阳线/阴线） */
function buildVolumeData(
  data: KLineData[],
  upColor: string,
  downColor: string,
): HistogramData[] {
  return data
    .filter((d) => d.volume != null && d.volume > 0)
    .map((d) => {
       
      const close = Number((d as any).close ?? 0);
       
      const open  = Number((d as any).open  ?? 0);
      return {
         
        time:  d.time as any,
        value: d.volume!,
        color: close >= open ? upColor + '99' : downColor + '99', // 60% 透明度
      } as HistogramData & { color: string };
    });
}

export const KLineChart: React.FC<KLineChartProps> = ({
  historicalData,
  predictedData    = [],
  height           = 460,
  cnColorMode      = true,
  showMA           = true,
  showVolume       = true,
  showMACD         = true,
  showRSI          = true,
  showKDJ          = false,
  showBOLL         = false,
  showCrosshairSync= true,
  showFunnel       = true,
  showPrediction   = true,
  showTaoT         = false,
  predLen          = 0,
  selectedPeriod   = 'day',
  stockName,
}: KLineChartProps) => {
  const mainRef   = useRef<HTMLDivElement>(null);
  const volumeRef = useRef<HTMLDivElement>(null);
  const macdRef   = useRef<HTMLDivElement>(null);
  const rsiRef    = useRef<HTMLDivElement>(null);
  const kdjRef    = useRef<HTMLDivElement>(null);
  const [isReady, setIsReady] = useState(false);
  const [predOverlay, setPredOverlay] = useState({ left: 0, width: 0, visible: false });
  const [hoveredMAValues, setHoveredMAValues] = useState<Record<number, number | null>>({});
  const [showMAInfo, setShowMAInfo] = useState(false);
  const [hoveredBar, setHoveredBar] = useState<{
    time: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume?: number;
    changePct?: number;
    isUp: boolean;
  } | null>(null);

  const formatVolume = (v: number) => {
    if (v > 100000000) return (v / 100000000).toFixed(2) + '亿';
    if (v > 10000) return (v / 10000).toFixed(2) + '万';
    return v.toString();
  };

  const { resolvedTheme } = useTheme();

  const isDark     = resolvedTheme !== 'light';
  const colors     = cnColorMode ? CN_COLORS : INTL_COLORS;
  const chartTheme = isDark ? DARK_CHART : LIGHT_CHART;

  const { textUpColor, textDownColor } = React.useMemo(() => {
    if (cnColorMode) {
      return {
        textUpColor: '#E53935',
        textDownColor: '#00897B',
      };
    } else {
      return {
        textUpColor: '#26A69A',
        textDownColor: '#EF5350',
      };
    }
  }, [cnColorMode]);

  const hasVolume = React.useMemo(
    () => showVolume && (
      historicalData.some((d) => d.volume != null && d.volume > 0) ||
      predictedData.some((d) => d.volume != null && d.volume > 0)
    ),
    [showVolume, historicalData, predictedData],
  );

  const panesCount = (hasVolume ? 1 : 0) + (showMACD ? 1 : 0) + (showRSI ? 1 : 0) + (showKDJ ? 1 : 0);
  // 高度充足时，副图占比调小至 15%，大幅放大 K 线主图
  const PANE_RATIO = height >= 500 ? 0.15 : 0.20;
  const mainRatio = Math.max(0.35, 1 - panesCount * PANE_RATIO);
  const mainHeight   = Math.round(height * mainRatio);
  const paneHeight   = Math.round((height - mainHeight) / Math.max(1, panesCount));
  
  const volumeHeight = hasVolume ? paneHeight : 0;
  const macdHeight   = showMACD ? paneHeight : 0;
  const rsiHeight    = showRSI ? paneHeight : 0;
  const kdjHeight    = showKDJ ? paneHeight : 0;

  // 同花顺风格：半透明毛玻璃实心K线
  const predUpFill = 'rgba(239,83,80,0.5)';
  const predDownFill = 'rgba(38,166,154,0.5)';

  // Refs: 缓存 Lightweight Charts 所有 Series 引用，防止高频 Tick 刷新导致销毁 Chart 闪烁
  const histSeriesRef = useRef<any>(null);
  const predSeriesRef = useRef<any>(null);
  const upperSeriesRef = useRef<any>(null);
  const lowerSeriesRef = useRef<any>(null);
  const upper95SeriesRef = useRef<any>(null);
  const lower95SeriesRef = useRef<any>(null);
  const bgSeriesRef = useRef<any>(null);
  const bgUncertainSeriesRef = useRef<any>(null);
  const baselineSeriesRef = useRef<any>(null);
  const maSeriesMapRef = useRef<Record<number, any>>({});
  const vwapSeriesRef = useRef<any>(null);
  const bollMidSeriesRef = useRef<any>(null);
  const bollUpSeriesRef = useRef<any>(null);
  const bollDownSeriesRef = useRef<any>(null);
  const volSeriesRef = useRef<any>(null);
  const predVolSeriesRef = useRef<any>(null);
  const macdDifSeriesRef = useRef<any>(null);
  const macdDeaSeriesRef = useRef<any>(null);
  const macdHistSeriesRef = useRef<any>(null);
  const rsi6SeriesRef = useRef<any>(null);
  const rsi12SeriesRef = useRef<any>(null);
  const rsi24SeriesRef = useRef<any>(null);
  const kdjKSeriesRef = useRef<any>(null);
  const kdjDSeriesRef = useRef<any>(null);
  const kdjJSeriesRef = useRef<any>(null);

  // 1. 大 useEffect: 仅在组件挂载、高度、主题及各种展示开关改变时重建 Chart，不再监听 K 线数据本身的跳动
  useEffect(() => {
    let isDisposed = false;
    const timeouts: ReturnType<typeof setTimeout>[] = [];
    const pushTimeout = (fn: () => void, ms: number) => {
      timeouts.push(setTimeout(() => { if (!isDisposed) fn(); }, ms));
    };

    if (!mainRef.current) return;

    // 显示骨架屏，图表准备好后移除
    setIsReady(false);

    // ── 主图 ───────────────────────────────────────────────────────────
    const chart = createChart(mainRef.current, {
      width:  mainRef.current.clientWidth,
      height: mainHeight,
      layout: {
        background: { type: ColorType.Solid, color: chartTheme.bg },
        textColor:  chartTheme.text,
        fontSize:   12,
      },
      grid: {
        vertLines: { color: chartTheme.grid },
        horzLines: { color: chartTheme.grid },
      },
      rightPriceScale: {
        borderColor:  chartTheme.border,
        scaleMargins: { top: 0.08, bottom: 0.08 },
      },
      leftPriceScale: {
        visible: false,
        autoScale: false,
      },
      timeScale: {
        borderColor:           chartTheme.border,
        timeVisible:           !hasVolume && !showMACD && !showRSI,
        secondsVisible:        false,
        fixRightEdge:          true,
        rightOffset:           0,
        shiftVisibleRangeOnNewBar: true,
        rightBarStaysOnScroll: true,
      },
      handleScroll: { vertTouchDrag: false },
      crosshair: {
        mode: 1,
        vertLine: {
          color:                chartTheme.crosshair,
          labelBackgroundColor: chartTheme.crosshair,
        },
        horzLine: {
          color:                chartTheme.crosshair,
          labelBackgroundColor: chartTheme.crosshair,
        },
      },
    });

    // 历史 K 线
    let histSeries: any;
    
    if (selectedPeriod === '1min') {
      histSeries = chart.addSeries(AreaSeries, {
        lineColor: '#2196f3',
        topColor: 'rgba(33, 150, 243, 0.4)',
        bottomColor: 'rgba(33, 150, 243, 0.0)',
        lineWidth: 2,
        priceLineVisible: true,
      });
      histSeriesRef.current = histSeries;

      if (historicalData.length > 0) {
        const areaData = historicalData.map(d => ({ time: d.time, value: d.close }));
        histSeries.setData(areaData as any);
        
        // 均价线计算 (VWAP)
        const vwapSeries = chart.addSeries(LineSeries, {
          color: '#FF9800',
          lineWidth: 2,
          lineStyle: 1, // Solid
          priceLineVisible: false,
          lastValueVisible: true,
          title: '均价',
        });
        vwapSeriesRef.current = vwapSeries;
        
        let cumVol = 0;
        let cumAmount = 0;
        const vwapData = historicalData.map((b: any) => {
          const vol = b.volume || 0;
          cumVol += vol;
          cumAmount += (b.close || 0) * vol;
          return {
            time: b.time,
            value: cumVol > 0 ? cumAmount / cumVol : b.close
          };
        });
        vwapSeries.setData(vwapData);
      }
    } else {
      histSeries = chart.addSeries(CandlestickSeries, {
        upColor:       colors.up,
        downColor:     colors.down,
        borderVisible: false,
        wickUpColor:   colors.up,
        wickDownColor: colors.down,
      });
      histSeriesRef.current = histSeries;

      if (historicalData.length > 0) {
        histSeries.setData(historicalData as any);
        
        // 五大规则信号标记
        const markers = buildMa5Markers(historicalData);
        if (markers.length > 0) {
          try { createSeriesMarkers(histSeries, markers); } catch { /**/ }
        }
      }
    }

    // 预测 K 线（同花顺高级半透明风格）
    let predSeries: any = null;
    if (predictedData.length > 0 && showPrediction !== false) {
      predSeries = chart.addSeries(CandlestickSeries, {
        upColor:       predUpFill,
        downColor:     predDownFill,
        borderVisible: false,
        wickUpColor:   colors.predUp,
        wickDownColor: colors.predDown,
      });
      predSeriesRef.current = predSeries;
      predSeries.setData(predictedData as any);
      
      // 绘制预测置信区间漏斗 (Confidence Interval Funnel)
      if (showFunnel !== false) {
        const { upper, lower, upper95, lower95 } = buildFunnelData(predictedData);

        // 95% 宽带（最外层，更淡虚线）
        if (upper95.length > 0) {
          const upper95Series = chart.addSeries(LineSeries, {
            color: isDark ? 'rgba(255, 255, 255, 0.18)' : 'rgba(0, 0, 0, 0.18)',
            lineWidth: 1,
            lineStyle: 2,
            crosshairMarkerVisible: false,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          upper95SeriesRef.current = upper95Series;
          upper95Series.setData(upper95);
        }
        if (lower95.length > 0) {
          const lower95Series = chart.addSeries(LineSeries, {
            color: isDark ? 'rgba(255, 255, 255, 0.18)' : 'rgba(0, 0, 0, 0.18)',
            lineWidth: 1,
            lineStyle: 2,
            crosshairMarkerVisible: false,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          lower95SeriesRef.current = lower95Series;
          lower95Series.setData(lower95);
        }

        if (upper.length > 0) {
          const upperSeries = chart.addSeries(LineSeries, {
            color: isDark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
            lineWidth: 1,
            lineStyle: 2, // Dashed
            crosshairMarkerVisible: false,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          upperSeriesRef.current = upperSeries;
          upperSeries.setData(upper);
        }

        if (lower.length > 0) {
          const lowerSeries = chart.addSeries(LineSeries, {
            color: isDark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
            lineWidth: 1,
            lineStyle: 2, // Dashed
            crosshairMarkerVisible: false,
            priceLineVisible: false,
            lastValueVisible: false,
          });
          lowerSeriesRef.current = lowerSeries;
          lowerSeries.setData(lower);
        }
      }

      // 预测拐点标注（局部顶/底）
      if (predSeries && colors.up && colors.down) {
        const predMarkers = buildPredMarkers(predictedData, colors);
        if (predMarkers.length > 0) {
          try { createSeriesMarkers(predSeries, predMarkers); } catch { /**/ }
        }
      }
      
      // 同花顺风格：预测区域背景高亮色块（可靠期限前/后两段，越界更淡）
      if (historicalData.length > 0) {
        const lastHist = historicalData[historicalData.length - 1];
        const predChange = predictedData[predictedData.length - 1].close - lastHist.close;
        const isUp = predChange >= 0;
        const bgColor = isUp 
          ? (isDark ? 'rgba(239, 83, 80, 0.08)' : 'rgba(239, 83, 80, 0.06)')
          : (isDark ? 'rgba(38, 166, 154, 0.08)' : 'rgba(38, 166, 154, 0.06)');
          
        const bgSeries = chart.addSeries(HistogramSeries, {
          priceScaleId: 'left',
          color: bgColor,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        bgSeriesRef.current = bgSeries;
        chart.priceScale('left').applyOptions({
          scaleMargins: { top: 0, bottom: 0 },
        });
        
        const { reliableCount } = buildFunnelData(predictedData);
        const reliableBars = predictedData.slice(0, reliableCount);
        const uncertainBars = predictedData.slice(reliableCount);
        const bgData = [
          { time: lastHist.time, value: 100 },
          ...reliableBars.map(d => ({ time: d.time, value: 100 }))
        ];
        bgSeries.setData(bgData as any);

        if (uncertainBars.length > 0) {
          const bgUncertain = chart.addSeries(HistogramSeries, {
            priceScaleId: 'left',
            color: isDark ? 'rgba(128, 128, 128, 0.04)' : 'rgba(128, 128, 128, 0.03)',
            priceLineVisible: false,
            lastValueVisible: false,
          });
          bgUncertainSeriesRef.current = bgUncertain;
          const bgUncertainData = [
            { time: reliableBars[reliableBars.length - 1]?.time ?? lastHist.time, value: 100 },
            ...uncertainBars.map(d => ({ time: d.time, value: 100 })),
          ];
          bgUncertain.setData(bgUncertainData as any);
        }
      }
      
      // 同花顺风格：量化平行基准线
      if (historicalData.length > 0) {
        const lastHist = historicalData[historicalData.length - 1];
        const basePrice = lastHist.close;
        const baselineData = [
          { time: lastHist.time, value: basePrice },
          ...predictedData.map(d => ({ time: d.time, value: basePrice }))
        ];
        const baselineSeries = chart.addSeries(LineSeries, {
          color: isDark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
          lineWidth: 1,
          lineStyle: 2, // 2 = Dashed
          crosshairMarkerVisible: false,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        baselineSeriesRef.current = baselineSeries;
        baselineSeries.setData(baselineData as any);
      }

      if (historicalData.length > 0) {
        const setInitialZoom = () => {
          if (selectedPeriod === '1min') {
            chart.timeScale().fitContent();
          } else {
            const histCount = historicalData.length;
            chart.timeScale().setVisibleLogicalRange({
              from: Math.max(0, histCount - 45),
              to: histCount + Math.min(predictedData.length, 5)
            });
          }
        };
        setInitialZoom();
        pushTimeout(setInitialZoom, 50);
      }
    } else {
      chart.timeScale().fitContent();
    }
    
    // 跟踪坐标点以渲染虚化背景 Overlay
    if (predictedData.length > 0 && historicalData.length > 0) {
      const updateOverlay = () => {
        if (isDisposed) return;
        const lastHistTime = historicalData[historicalData.length - 1].time as any;
        const lastPredTime = predictedData[predictedData.length - 1].time as any;
        
        const x1 = chart.timeScale().timeToCoordinate(lastHistTime);
        const x2 = chart.timeScale().timeToCoordinate(lastPredTime);
        
        if (x1 !== null && x2 !== null) {
          setPredOverlay({
            left: x1,
            width: Math.max(0, x2 - x1 + 10),
            visible: true,
          });
        } else {
          setPredOverlay(prev => ({ ...prev, visible: false }));
        }
      };
      
      chart.timeScale().subscribeVisibleLogicalRangeChange(updateOverlay);
      chart.timeScale().subscribeSizeChange(updateOverlay);
      pushTimeout(updateOverlay, 50);
      pushTimeout(updateOverlay, 200);
    }

    // ── MA / BOLL 均线叠加 (贯穿历史与未来) ──────────────────────────────────
    const fullData = [...historicalData, ...predictedData];
    const maSeriesMap: Record<number, any> = {};
    
    if (showMA && fullData.length > 0 && !showBOLL && selectedPeriod !== '1min') {
      MA_CONFIG.forEach(({ period, color }) => {
        if (fullData.length < period) return;
        const maData = calcMA(fullData, period);
        if (maData.length === 0) return;
        const maSeries = chart.addSeries(LineSeries, {
          color,
          lineWidth:              period === 5 ? 2 : 1, // MA5加粗
          priceLineVisible:       false,
          lastValueVisible:       false,
          crosshairMarkerVisible: false,
        });
        maSeries.setData(maData);
        maSeriesMap[period] = maSeries;
      });
      maSeriesMapRef.current = maSeriesMap;
    } else if (showBOLL && fullData.length > 0 && selectedPeriod !== '1min') {
      const bollData = calcBOLL(fullData, 20);
      const bollMid = chart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false });
      bollMid.setData(bollData.mid);
      bollMidSeriesRef.current = bollMid;

      const bollUp = chart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false });
      bollUp.setData(bollData.up);
      bollUpSeriesRef.current = bollUp;

      const bollDown = chart.addSeries(LineSeries, { color: '#8B5CF6', lineWidth: 1, crosshairMarkerVisible: false });
      bollDown.setData(bollData.down);
      bollDownSeriesRef.current = bollDown;
    }

    // ── 成交量副图 ───────────────────────────────────────────────────
    let volumeChart: IChartApi | null = null;

    if (hasVolume && volumeRef.current) {
      volumeChart = createChart(volumeRef.current, {
        width:  volumeRef.current.clientWidth,
        height: volumeHeight,
        layout: {
          background: { type: ColorType.Solid, color: chartTheme.bg },
          textColor:  chartTheme.text,
          fontSize:   11,
        },
        grid: {
          vertLines: { color: chartTheme.grid },
          horzLines: { color: 'transparent' },
        },
        rightPriceScale: {
          borderColor:  chartTheme.border,
          scaleMargins: { top: 0.1, bottom: 0 },
        },
        timeScale: {
          borderColor:    chartTheme.border,
          timeVisible:    !showMACD && !showRSI,
          secondsVisible: false,
          fixRightEdge:   true,
          rightOffset:    0,
          shiftVisibleRangeOnNewBar: true,
          rightBarStaysOnScroll: true,
        },
        crosshair: { mode: 1 },
        handleScroll: { vertTouchDrag: false },
        handleScale:  false,
      });

      // 历史成交量：颜色跟随 K 线
      const histVol = volumeChart.addSeries(HistogramSeries, {
        priceFormat: { type: 'volume' },
        color:       colors.up + '99',
      });
      volSeriesRef.current = histVol;
      const histVolData = buildVolumeData(historicalData, colors.up, colors.down);
      if (histVolData.length) histVol.setData(histVolData as any);

      // 预测成交量
      if (predictedData.length) {
        const predVolData = buildVolumeData(predictedData, colors.predUp, colors.predDown);
        if (predVolData.length) {
          const predVol = volumeChart.addSeries(HistogramSeries, {
            color:       colors.predVolume,
            priceFormat: { type: 'volume' },
          });
          predVolSeriesRef.current = predVol;
          predVol.setData(predVolData as any);
        }
      }

      const hcV = historicalData.length;
      const pcV = predictedData.length;
      const volFrom = Math.max(0, hcV - 30);
      const volTo   = hcV + pcV + 1;
      const applyVolZoom = () => {
        try { volumeChart?.timeScale().setVisibleLogicalRange({ from: volFrom, to: volTo }); }
        catch { /* ignore */ }
      };
      applyVolZoom();
      pushTimeout(applyVolZoom, 60);
    }

    // ── MACD 副图 ───────────────────────────────────────────────────
    let macdChart: IChartApi | null = null;
    if (showMACD && macdRef.current && historicalData.length > 0) {
      macdChart = createChart(macdRef.current, {
        width: macdRef.current.clientWidth,
        height: macdHeight,
        layout: { background: { type: ColorType.Solid, color: chartTheme.bg }, textColor: chartTheme.text, fontSize: 11 },
        grid: { vertLines: { color: chartTheme.grid }, horzLines: { color: chartTheme.grid } },
        rightPriceScale: { borderColor: chartTheme.border },
        timeScale: { 
          borderColor: chartTheme.border, 
          timeVisible: !showRSI, 
          secondsVisible: false,
          fixRightEdge: true,
          rightOffset: 0,
          shiftVisibleRangeOnNewBar: true,
          rightBarStaysOnScroll: true 
        },
        crosshair: { mode: 1 },
        handleScroll: { vertTouchDrag: false },
        handleScale: false,
      });
      const macdData = calcMACD(historicalData);
      
      const difSeries = macdChart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false });
      difSeries.setData(macdData.dif);
      macdDifSeriesRef.current = difSeries;
      
      const deaSeries = macdChart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false });
      deaSeries.setData(macdData.dea);
      macdDeaSeriesRef.current = deaSeries;
      
      const histSeriesForMacd = macdChart.addSeries(HistogramSeries, { color: '#26A69A' });
      histSeriesForMacd.setData(macdData.macd as HistogramData[]);
      macdHistSeriesRef.current = histSeriesForMacd;
      
      const hcM = historicalData.length;
      const applyMacdZoom = () => {
        try { macdChart?.timeScale().setVisibleLogicalRange({ from: Math.max(0, hcM - 30), to: hcM + 1 }); }
        catch { /* ignore */ }
      };
      applyMacdZoom();
      pushTimeout(applyMacdZoom, 60);
    }

    // ── RSI 副图 ───────────────────────────────────────────────────
    let rsiChart: IChartApi | null = null;
    if (showRSI && rsiRef.current && historicalData.length > 0) {
      rsiChart = createChart(rsiRef.current, {
        width: rsiRef.current.clientWidth,
        height: rsiHeight,
        layout: { background: { type: ColorType.Solid, color: chartTheme.bg }, textColor: chartTheme.text, fontSize: 11 },
        grid: { vertLines: { color: chartTheme.grid }, horzLines: { color: chartTheme.grid } },
        rightPriceScale: { borderColor: chartTheme.border },
        timeScale: { 
          borderColor: chartTheme.border, 
          timeVisible: true, 
          secondsVisible: false,
          fixRightEdge: true,
          rightOffset: 0,
          shiftVisibleRangeOnNewBar: true,
          rightBarStaysOnScroll: true
        },
        crosshair: { mode: 1 },
        handleScroll: { vertTouchDrag: false },
        handleScale: false,
      });
      
      const rsi6Data = calcRSI(historicalData, 6);
      const rsi12Data = calcRSI(historicalData, 12);
      const rsi24Data = calcRSI(historicalData, 24);
      
      const rsi6Series = rsiChart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false });
      rsi6Series.setData(rsi6Data);
      rsi6SeriesRef.current = rsi6Series;

      const rsi12Series = rsiChart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false });
      rsi12Series.setData(rsi12Data);
      rsi12SeriesRef.current = rsi12Series;

      const rsi24Series = rsiChart.addSeries(LineSeries, { color: '#8B5CF6', lineWidth: 1, crosshairMarkerVisible: false });
      rsi24Series.setData(rsi24Data);
      rsi24SeriesRef.current = rsi24Series;
      
      const hcR = historicalData.length;
      const applyRsiZoom = () => {
        try { rsiChart?.timeScale().setVisibleLogicalRange({ from: Math.max(0, hcR - 30), to: hcR + 1 }); }
        catch { /* ignore */ }
      };
      applyRsiZoom();
      pushTimeout(applyRsiZoom, 60);
    }

    // ── KDJ 副图 ───────────────────────────────────────────────────
    let kdjChart: IChartApi | null = null;
    if (showKDJ && kdjRef.current && historicalData.length > 0) {
      kdjChart = createChart(kdjRef.current, {
        width: kdjRef.current.clientWidth,
        height: kdjHeight,
        layout: { background: { type: ColorType.Solid, color: chartTheme.bg }, textColor: chartTheme.text, fontSize: 11 },
        grid: { vertLines: { color: chartTheme.grid }, horzLines: { color: chartTheme.grid } },
        rightPriceScale: { borderColor: chartTheme.border },
        timeScale: { 
          borderColor: chartTheme.border, 
          timeVisible: true, 
          secondsVisible: false,
          fixRightEdge: true,
          rightOffset: 0,
          shiftVisibleRangeOnNewBar: true,
          rightBarStaysOnScroll: true
        },
        crosshair: { mode: 1 },
        handleScroll: { vertTouchDrag: false },
        handleScale: false,
      });
      
      const kdjData = calcKDJ(historicalData);
      
      const kSeries = kdjChart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false });
      kSeries.setData(kdjData.k);
      kdjKSeriesRef.current = kSeries;

      const dSeries = kdjChart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false });
      dSeries.setData(kdjData.d);
      kdjDSeriesRef.current = dSeries;

      const jSeries = kdjChart.addSeries(LineSeries, { color: '#8B5CF6', lineWidth: 1, crosshairMarkerVisible: false });
      jSeries.setData(kdjData.j);
      kdjJSeriesRef.current = jSeries;
      
      const hcK = historicalData.length;
      const applyKdjZoom = () => {
        try { kdjChart?.timeScale().setVisibleLogicalRange({ from: Math.max(0, hcK - 30), to: hcK + 1 }); }
        catch { /* ignore */ }
      };
      applyKdjZoom();
      pushTimeout(applyKdjZoom, 60);
    }

    // sync + hard right-boundary clamp
    const allCharts = [chart, volumeChart, macdChart, rsiChart, kdjChart].filter(Boolean) as IChartApi[];
    const hardRight  = historicalData.length + predictedData.length - 1 + 1; // +1 breathing room
    let isSyncing = false;

    allCharts.forEach((c) => {
      c.timeScale().subscribeVisibleLogicalRangeChange((range) => {
        if (isDisposed || !range || isSyncing) return;
        isSyncing = true;

        const span   = range.to - range.from;
        let newTo    = Math.min(range.to, hardRight);
        let newFrom  = newTo - span;
        if (newFrom < -1) { newFrom = -1; newTo = newFrom + span; }

        const clamped = { from: newFrom as any, to: newTo as any };
        const needsFix = Math.abs(range.to - newTo) > 0.5 || Math.abs(range.from - newFrom) > 0.5;
        if (needsFix) {
          try { c.timeScale().setVisibleLogicalRange(clamped); } catch { /* ignore */ }
        }

        if (showCrosshairSync) {
          allCharts.forEach((other) => {
            if (other !== c) {
              try { other.timeScale().setVisibleLogicalRange(clamped); } catch { /* ignore */ }
            }
          });
        }

        requestAnimationFrame(() => { if (!isDisposed) isSyncing = false; });
      });
    });


    // ── ResizeObserver 精确响应 ───────────────────────────────────────
    let resizeObserver: ResizeObserver | null = null;
    let resizeTimer: ReturnType<typeof setTimeout> | null = null;
    let currentWidth = 0;

    if (mainRef.current) {
      resizeObserver = new ResizeObserver((entries) => {
        const entry = entries[0];
        if (!entry) return;
        const w = Math.floor(entry.contentRect.width);
        if (w > 0 && Math.abs(w - currentWidth) > 1) { // 增加容差，防止 1px 抖动
          currentWidth = w;
          if (resizeTimer !== null) clearTimeout(resizeTimer);
          resizeTimer = setTimeout(() => {
            try {
              chart.applyOptions({ width: w });
              volumeChart?.applyOptions({ width: w });
              macdChart?.applyOptions({ width: w });
              rsiChart?.applyOptions({ width: w });
              kdjChart?.applyOptions({ width: w });
            } catch {
              // ignore applyOptions errors if chart removed
            }
          }, 100);
        }
      });
      resizeObserver.observe(mainRef.current);
    }

    // ── 十字光标跟随提取 MA 和 K 线数据 ──────────────────────────────────────
    const crosshairHandler = (param: any) => {
      if (isDisposed || !param || param.point === undefined || !param.time || param.point.x < 0 || param.point.y < 0) {
        setHoveredMAValues({});
        setHoveredBar(null);
        return;
      }
      
      // 提取 MA
      const values: Record<number, number | null> = {};
      Object.entries(maSeriesMap).forEach(([periodStr, series]) => {
        const period = Number(periodStr);
        const data = param.seriesData.get(series) as any;
        values[period] = data?.value ?? null;
      });
      setHoveredMAValues(values);

      // 提取 K 线 OHLC 和 Volume
      const timeStr = typeof param.time === 'object' ? `${param.time.year}-${String(param.time.month).padStart(2, '0')}-${String(param.time.day).padStart(2, '0')}` : String(param.time);
      const allData = [...historicalData, ...predictedData];
      const barIdx = allData.findIndex(d => String(d.time) === timeStr);
      
      if (barIdx >= 0) {
        const bar = allData[barIdx];
        const prevBar = barIdx > 0 ? allData[barIdx - 1] : null;
        const refPrice = prevBar ? Number(prevBar.close) : Number(bar.open);
        const closePrice = Number(bar.close);
        const changePct = refPrice > 0 ? ((closePrice - refPrice) / refPrice) * 100 : 0;
        
        setHoveredBar({
          time: barDisplayKey(bar as any),
          open: Number(bar.open),
          high: Number(bar.high),
          low: Number(bar.low),
          close: closePrice,
          volume: bar.volume,
          changePct,
          isUp: closePrice >= refPrice
        });
      } else {
        setHoveredBar(null);
      }
    };
    chart.subscribeCrosshairMove(crosshairHandler);

    // 图表准备完成，移除骨架屏
    requestAnimationFrame(() => { if (!isDisposed) setIsReady(true); });

    return () => {
      isDisposed = true;
      timeouts.forEach(clearTimeout);
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      resizeObserver?.disconnect();
      try { chart.unsubscribeCrosshairMove(crosshairHandler); } catch { /* ignore */ }
      try { chart.remove(); } catch { /* ignore */ }
      try { volumeChart?.remove(); } catch { /* ignore */ }
      try { macdChart?.remove(); } catch { /* ignore */ }
      try { rsiChart?.remove(); } catch { /* ignore */ }
      try { kdjChart?.remove(); } catch { /* ignore */ }

      // 卸载时彻底重置 Refs，防止内存泄露
      histSeriesRef.current = null;
      predSeriesRef.current = null;
      upperSeriesRef.current = null;
      lowerSeriesRef.current = null;
      bgSeriesRef.current = null;
      baselineSeriesRef.current = null;
      maSeriesMapRef.current = {};
      bollMidSeriesRef.current = null;
      bollUpSeriesRef.current = null;
      bollDownSeriesRef.current = null;
      volSeriesRef.current = null;
      predVolSeriesRef.current = null;
      macdDifSeriesRef.current = null;
      macdDeaSeriesRef.current = null;
      macdHistSeriesRef.current = null;
      rsi6SeriesRef.current = null;
      rsi12SeriesRef.current = null;
      rsi24SeriesRef.current = null;
      kdjKSeriesRef.current = null;
      kdjDSeriesRef.current = null;
      kdjJSeriesRef.current = null;
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [height, cnColorMode, showMA, showVolume, showMACD, showRSI, showKDJ, showBOLL, showCrosshairSync, showFunnel, showPrediction, showTaoT, isDark, selectedPeriod]);

  // 2. 独立数据更新副作用：仅响应报价和预测的注入，不重建 Canvas，确保缩放、十字光标的完美高可用
  useEffect(() => {
    if (!isReady || !histSeriesRef.current) return;

    try {
      // (1) 历史 K 线与动能信号重新注入
      if (historicalData.length > 0) {
        if (selectedPeriod === '1min') {
          const areaData = historicalData.map(d => ({ time: d.time, value: d.close }));
          histSeriesRef.current.setData(areaData as any);
          
          if (vwapSeriesRef.current) {
            let cumVol = 0;
            let cumAmount = 0;
            const vwapData = historicalData.map((b: any) => {
              const vol = b.volume || 0;
              cumVol += vol;
              cumAmount += (b.close || 0) * vol;
              return {
                time: b.time,
                value: cumVol > 0 ? cumAmount / cumVol : b.close
              };
            });
            vwapSeriesRef.current.setData(vwapData);
          }
        } else {
          histSeriesRef.current.setData(historicalData as any);
        }
        
        const allMarkers: any[] = [];
        
        if (selectedPeriod !== '1min') {
          allMarkers.push(...buildMa5Markers(historicalData));
        }

        if (showTaoT) {
          const taoTSigs = calcTaoTSignals(historicalData as any);
          const TAOT_ENTRY_COLOR = '#10d9a0';
          const TAOT_EXIT_COLOR = '#ff6b6b';
          const timeMap = buildMarkerTimeMap(historicalData);
          
          taoTSigs.forEach((sig) => {
            allMarkers.push({
              time: (timeMap.get(sig.date) ?? sig.date) as any,
              position: sig.type === 'taot_entry' ? 'belowBar' : 'aboveBar',
              shape: sig.type === 'taot_entry' ? 'arrowUp' : 'arrowDown',
              color: sig.type === 'taot_entry' ? TAOT_ENTRY_COLOR : TAOT_EXIT_COLOR,
              text: sig.type === 'taot_entry' ? 'B' : 'S',
              size: sig.rule === 'open_up' || sig.rule === 'open_down' ? 2.2 : 1.8,
            });
          });
        }

        if (allMarkers.length > 0) {
          // lightweight-charts 要求 markers 按时间升序，且同一时间不能有多个 marker
          const uniqueMarkers = new Map<string, any>();
          allMarkers.forEach(m => {
            const t = String(m.time);
            if (uniqueMarkers.has(t)) {
              const existing = uniqueMarkers.get(t);
              // 如果已有标记，合并文本
              if (m.text && existing.text && !existing.text.includes(m.text)) {
                existing.text = existing.text + '/' + m.text;
              } else if (m.text) {
                existing.text = m.text;
              }
              // 优先使用 做T 信号的形状和颜色（做T使用的是 arrowUp/arrowDown）
              if (m.shape === 'arrowUp' || m.shape === 'arrowDown') {
                existing.shape = m.shape;
                existing.color = m.color;
                existing.position = m.position;
                existing.size = Math.max(existing.size || 1, m.size || 1);
              }
            } else {
              uniqueMarkers.set(t, { ...m });
            }
          });
          
          const finalMarkers = Array.from(uniqueMarkers.values());
          finalMarkers.sort((a, b) => String(a.time) < String(b.time) ? -1 : 1);
          
          try { createSeriesMarkers(histSeriesRef.current, finalMarkers); } catch (e) { console.warn('createSeriesMarkers error:', e); }
        } else {
          try { createSeriesMarkers(histSeriesRef.current, []); } catch { /**/ }
        }
      }

      // (2) 预测 K 线与漏斗平铺
      if (predictedData.length > 0 && showPrediction !== false && predSeriesRef.current) {
        predSeriesRef.current.setData(predictedData as any);

        if (showFunnel !== false) {
          const { upper, lower, upper95, lower95 } = buildFunnelData(predictedData);
          upper95SeriesRef.current?.setData(upper95);
          lower95SeriesRef.current?.setData(lower95);
          upperSeriesRef.current?.setData(upper);
          lowerSeriesRef.current?.setData(lower);
        }

        // 预测拐点标注
        if (colors.up && colors.down) {
          const predMarkers = buildPredMarkers(predictedData, colors);
          try { createSeriesMarkers(predSeriesRef.current, predMarkers); } catch { /**/ }
        }

        if (historicalData.length > 0 && bgSeriesRef.current) {
          const lastHist = historicalData[historicalData.length - 1];
          const { reliableCount } = buildFunnelData(predictedData);
          const reliableBars = predictedData.slice(0, reliableCount);
          const uncertainBars = predictedData.slice(reliableCount);
          const bgData = [
            { time: lastHist.time, value: 100 },
            ...reliableBars.map(d => ({ time: d.time, value: 100 }))
          ];
          bgSeriesRef.current.setData(bgData as any);
          if (bgUncertainSeriesRef.current) {
            bgUncertainSeriesRef.current.setData([
              { time: reliableBars[reliableBars.length - 1]?.time ?? lastHist.time, value: 100 },
              ...uncertainBars.map(d => ({ time: d.time, value: 100 })),
            ] as any);
          }
        }

        if (historicalData.length > 0 && baselineSeriesRef.current) {
          const lastHist = historicalData[historicalData.length - 1];
          const basePrice = lastHist.close;
          const baselineData = [
            { time: lastHist.time, value: basePrice },
            ...predictedData.map(d => ({ time: d.time, value: basePrice }))
          ];
          baselineSeriesRef.current.setData(baselineData as any);
        }
      }

      // (3) 主图叠加指标实时重新弯折 (MA / BOLL)
      const fullData = [...historicalData, ...predictedData];
      if (fullData.length > 0) {
        if (showMA && !showBOLL) {
          Object.entries(maSeriesMapRef.current).forEach(([periodStr, series]) => {
            const period = Number(periodStr);
            if (fullData.length >= period) {
              const maData = calcMA(fullData, period);
              series.setData(maData);
            }
          });
        } else if (showBOLL) {
          const bollData = calcBOLL(fullData, 20);
          bollMidSeriesRef.current?.setData(bollData.mid);
          bollUpSeriesRef.current?.setData(bollData.up);
          bollDownSeriesRef.current?.setData(bollData.down);
        }
      }

      // (4) 历史与预测成交量
      if (hasVolume && volSeriesRef.current) {
        volSeriesRef.current.setData(buildVolumeData(historicalData, colors.up, colors.down));
      }
      if (predictedData.length && predVolSeriesRef.current) {
        predVolSeriesRef.current.setData(buildVolumeData(predictedData, colors.predUp, colors.predDown));
      }

      // (5) 副图 MACD
      if (showMACD && macdDifSeriesRef.current && historicalData.length > 0) {
        const macdData = calcMACD(historicalData);
        macdDifSeriesRef.current.setData(macdData.dif);
        macdDeaSeriesRef.current.setData(macdData.dea);
        macdHistSeriesRef.current.setData(macdData.macd as HistogramData[]);
      }

      // (6) 副图 RSI
      if (showRSI && rsi6SeriesRef.current && historicalData.length > 0) {
        rsi6SeriesRef.current.setData(calcRSI(historicalData, 6));
        rsi12SeriesRef.current?.setData(calcRSI(historicalData, 12));
        rsi24SeriesRef.current?.setData(calcRSI(historicalData, 24));
      }

      // (7) 副图 KDJ
      if (showKDJ && kdjKSeriesRef.current && historicalData.length > 0) {
        const kdjData = calcKDJ(historicalData);
        kdjKSeriesRef.current.setData(kdjData.k);
        kdjDSeriesRef.current?.setData(kdjData.d);
        kdjJSeriesRef.current?.setData(kdjData.j);
      }

    } catch (err) {
      console.warn('Realtime update to series failed silently', err);
    }
  }, [historicalData, predictedData, isReady, showMA, showBOLL, showMACD, showRSI, showKDJ, showPrediction, showFunnel, showTaoT, hasVolume, colors.up, colors.down, colors.predUp, colors.predDown, colors.predVolume]);

  return (
    <div style={{ width: '100%', position: 'relative' }}>
      {/* 骨架屏：数据加载期间展示 */}
      {!isReady && historicalData.length === 0 && (
        <div
          className="kline-skeleton"
          style={{ width: '100%', height: mainHeight }}
          aria-hidden="true"
        />
      )}

      {/* 顶部信息栏：OHLC 和 MA 均线图例 */}
      <div
        style={{
          position:   'absolute',
          top:        8,
          left:       8,
          zIndex:     20,
          display:    'flex',
          flexDirection: 'column',
          gap:        '4px',
          pointerEvents: 'none',
        }}
      >
        {/* OHLC 悬浮信息 */}
        {hoveredBar && (
          <div className="flex items-center gap-2.5 text-[11px] font-mono tracking-tight bg-card/60 px-2 py-0.5 rounded shadow-sm backdrop-blur-md border border-border/50">
            <span className="font-semibold text-foreground">{hoveredBar.time}</span>
            <span>
              <span className="text-secondary-text mr-0.5">开</span>
              <span style={{ color: hoveredBar.isUp ? textUpColor : textDownColor }}>{hoveredBar.open.toFixed(2)}</span>
            </span>
            <span>
              <span className="text-secondary-text mr-0.5">高</span>
              <span style={{ color: hoveredBar.isUp ? textUpColor : textDownColor }}>{hoveredBar.high.toFixed(2)}</span>
            </span>
            <span>
              <span className="text-secondary-text mr-0.5">低</span>
              <span style={{ color: hoveredBar.isUp ? textUpColor : textDownColor }}>{hoveredBar.low.toFixed(2)}</span>
            </span>
            <span>
              <span className="text-secondary-text mr-0.5">收</span>
              <span className="font-bold" style={{ color: hoveredBar.isUp ? textUpColor : textDownColor }}>{hoveredBar.close.toFixed(2)}</span>
            </span>
            {hoveredBar.changePct !== undefined && (
              <span style={{ color: hoveredBar.isUp ? textUpColor : textDownColor }}>
                {hoveredBar.isUp ? '+' : ''}{hoveredBar.changePct.toFixed(2)}%
              </span>
            )}
            {hoveredBar.volume !== undefined && hoveredBar.volume > 0 && (
              <span>
                <span className="text-secondary-text mr-0.5">量</span>
                <span className="text-foreground">{formatVolume(hoveredBar.volume)}</span>
              </span>
            )}
          </div>
        )}

        {/* MA 均线 */}
        {showMA && historicalData.length > 0 && (
          <div className="flex items-center gap-2">
          {MA_CONFIG.filter(({ period }) => historicalData.length >= period).map(({ period, color, label }) => (
            <span
              key={period}
              style={{
                display:    'flex',
                alignItems: 'center',
                gap:        '3px',
                fontSize:   '10px',
                color:      color,
                fontFamily: 'monospace',
                opacity:    0.9,
              }}
            >
              <span
                style={{
                  display:         'inline-block',
                  width:           '14px',
                  height:          '2px',
                  backgroundColor: color,
                  borderRadius:    '1px',
                }}
              />
              {label} {hoveredMAValues[period] !== undefined && hoveredMAValues[period] !== null ? hoveredMAValues[period]?.toFixed(2) : ''}
            </span>
          ))}

          {/* 交互式图例说明提示框 */}
          <div
            className="relative pointer-events-auto cursor-help ml-2 text-muted-text hover:text-foreground transition-colors"
            onMouseEnter={() => setShowMAInfo(true)}
            onMouseLeave={() => setShowMAInfo(false)}
          >
            <Info size={14} />
            {showMAInfo && (
              <div
                className="absolute top-full left-0 mt-2 w-72 sm:w-80 p-3 sm:p-4 rounded-xl shadow-xl bg-card/95 backdrop-blur-md border border-border text-left"
                style={{ zIndex: 100 }}
              >
                <div className="text-xs sm:text-sm font-semibold mb-2 flex items-center gap-1.5 text-foreground">
                  <Info size={14} className="text-primary" />
                  均线走势与趋势研判
                </div>
                <div className="space-y-3 text-[10px] sm:text-xs text-muted-text leading-relaxed">
                  <div className="flex gap-2 items-start">
                    <span className="w-2 h-2 rounded-full bg-[#F5A623] shrink-0 mt-1"></span>
                    <p><strong className="text-foreground">MA5 (黄色 - 短期)：</strong>对价格最敏感，极短线生命线。K线站上表明做多意愿强。</p>
                  </div>
                  <div className="flex gap-2 items-start">
                    <span className="w-2 h-2 rounded-full bg-[#00B8D9] shrink-0 mt-1"></span>
                    <p><strong className="text-foreground">MA10 (蓝色 - 中期)：</strong>短线与中线的过渡。MA5上穿MA10(金叉)常视为短线买入信号。</p>
                  </div>
                  <div className="flex gap-2 items-start">
                    <span className="w-2 h-2 rounded-full bg-[#8A2BE2] shrink-0 mt-1"></span>
                    <p><strong className="text-foreground">MA20 (紫色 - 长期)：</strong>牛熊分界线。向上发散表明大趋势向好，是波段防守底线。</p>
                  </div>
                  <div className="mt-3 pt-3 border-t border-border/50">
                    <div className="font-semibold text-foreground mb-1">AI 综合趋势判定：</div>
                    <ul className="space-y-1 list-disc list-inside">
                      <li><span className="font-medium" style={{ color: textUpColor }}>看涨 (多头排列)</span>：MA5 &gt; MA10 &gt; MA20，上行阻力小。</li>
                      <li><span className="font-medium" style={{ color: textDownColor }}>看跌 (空头排列)</span>：MA20 &gt; MA10 &gt; MA5，市场抛压重。</li>
                    </ul>
                  </div>
                </div>
              </div>
            )}
          </div>
          </div>
        )}
      </div>

      {/* 同花顺风格：顶部预测标识与标尺 */}
      {predictedData.length > 0 && historicalData.length > 0 && (() => {
        const lastHist = historicalData[historicalData.length - 1];
        const lastPred = predictedData[predictedData.length - 1];
        const diff = lastPred.close - lastHist.close;
        const isUp = diff >= 0;
        
        return (
          <div className="absolute top-2 left-0 w-full px-4 flex flex-col gap-2 pointer-events-none z-10">
            {/* 标题已移除，避免与外部浮云徽章重叠 */}

            {/* 标尺线 */}
            <div className="flex items-center text-[10px] sm:text-xs text-muted-text/80 mt-1 opacity-70">
              <div className="w-1/2 flex items-center">
                <div className="w-2 border-l border-muted-text/50 h-2"></div>
                <div className="flex-1 border-t border-muted-text/50"></div>
                <span className="px-2 whitespace-nowrap">对比周期{Math.min(20, historicalData.length)}日</span>
                <div className="flex-1 border-t border-muted-text/50"></div>
              </div>
              <div className="w-1/2 flex items-center" style={{ color: isUp ? textUpColor : textDownColor }}>
                <div className="w-2 border-l border-current/50 h-2"></div>
                <div className="flex-1 border-t border-current/50"></div>
                <span className="px-2 whitespace-nowrap">{predLen ?? predictedData.length}日</span>
                <div className="flex-1 border-t border-current/50"></div>
                <div className="w-2 border-r border-current/50 h-2"></div>
              </div>
            </div>
          </div>
        );
      })()}

      {/* 主图容器 */}
      <div className="relative">
        <div ref={mainRef} style={{ width: '100%', height: mainHeight }} />
        
        {/* 股票名称水印，位于产标 (TV Logo) 右侧 */}
        {stockName && (
          <div 
            className="absolute bottom-[32px] left-[65px] pointer-events-none z-10 text-muted-text/30 font-bold text-base sm:text-lg select-none uppercase tracking-wider"
          >
            {stockName}
          </div>
        )}

        {/* 同花顺风格：预测区域背景色块 — 仅背景半透明，不虚化K线内容 */}
        {predOverlay.visible && selectedPeriod !== '1min' && (
          <div
            style={{
              position: 'absolute',
              top: 0,
              left: predOverlay.left,
              width: predOverlay.width,
              height: '100%',
              // 同花顺：预测区域用纯色半透明背景，绝不使用 blur 虚化K线数据
              backgroundColor: isDark
                ? 'rgba(60, 30, 20, 0.28)'
                : 'rgba(200, 160, 140, 0.15)',
              pointerEvents: 'none',
              zIndex: 5,
              borderLeft: isDark
                ? '1px dashed rgba(255,200,180,0.35)'
                : '1px dashed rgba(180,100,80,0.35)',
              transition: 'background-color 0.3s ease',
            }}
          />        
        )}
      </div>

      {/* 成交量副图容器 */}
      <div
        ref={volumeRef}
        style={{
          width:     '100%',
          height:    hasVolume ? volumeHeight : 0,
          marginTop: hasVolume ? 1 : 0,
          overflow:  'hidden',
        }}
      />
      
      {/* MACD副图容器 */}
      <div
        ref={macdRef}
        style={{
          width:     '100%',
          height:    showMACD ? macdHeight : 0,
          marginTop: showMACD ? 1 : 0,
          overflow:  'hidden',
        }}
      />

      {/* RSI副图容器 */}
      <div
        ref={rsiRef}
        style={{
          width:     '100%',
          height:    showRSI ? rsiHeight : 0,
          marginTop: showRSI ? 1 : 0,
          overflow:  'hidden',
        }}
      />
      
      {/* KDJ副图容器 */}
      <div
        ref={kdjRef}
        style={{
          width:     '100%',
          height:    showKDJ ? kdjHeight : 0,
          marginTop: showKDJ ? 1 : 0,
          overflow:  'hidden',
        }}
      />
    </div>
  );
};
