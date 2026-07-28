import React, { useEffect, useRef, useState } from 'react';
import {
  createChart,
  ColorType,
  CandlestickSeries,
  HistogramSeries,
  LineSeries,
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
import { createSeriesMarkers } from 'lightweight-charts';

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
  /** 预测天数（用于显示正确的标题，不依赖实际K线根数） */
  predLen?: number;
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
  predLen          = 0,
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

  const hasVolume = showVolume && (
    historicalData.some((d) => d.volume != null && d.volume > 0) ||
    predictedData.some((d)  => d.volume != null && d.volume > 0)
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
    const histSeries = chart.addSeries(CandlestickSeries, {
      upColor:       colors.up,
      downColor:     colors.down,
      borderVisible: false,
      wickUpColor:   colors.up,
      wickDownColor: colors.down,
    });
    if (historicalData.length > 0) {
      histSeries.setData(historicalData as any);
      
      // 五大规则信号标记
      const strategy = calcMA5Strategy(historicalData as any);
      if (strategy && strategy.signals.length > 0) {
        const signalsByDate = new Map<string, BarSignal[]>();
        strategy.signals.forEach((s) => {
          if (!signalsByDate.has(s.date)) signalsByDate.set(s.date, []);
          signalsByDate.get(s.date)!.push(s);
        });

        const markers = Array.from(signalsByDate.entries()).flatMap(([date, sigs]) =>
          sigs.map((s, idx) => ({
            time: date as any,
            position: (s.type === 'buy_point' || s.type === 'big_yang') ? 'belowBar' as const : 'aboveBar' as const,
            shape: SIGNAL_SHAPES[s.type] ?? ('circle' as const),
            color: SIGNAL_COLORS[s.type] ?? '#888',
            text: idx === 0 ? ({
              big_yang: '阳', buy_point: '买', half_sell: '减', break_ma5: '警', clear_all: '清',
            }[s.type] ?? '') : '',
            size: s.type === 'buy_point' || s.type === 'clear_all' ? 2 : 1.5,
          }))
        ).sort((a, b) => String(a.time) < String(b.time) ? -1 : 1);

        try { createSeriesMarkers(histSeries, markers); } catch { /**/ }
      }
    }

    // 预测 K 线（同花顺高级半透明风格）
    if (predictedData.length > 0 && showPrediction !== false) {
      const predSeries = chart.addSeries(CandlestickSeries, {
        upColor:       predUpFill,
        downColor:     predDownFill,
        borderVisible: false,
        wickUpColor:   colors.predUp,
        wickDownColor: colors.predDown,
      });
       
      predSeries.setData(predictedData as any);
      
      // 绘制预测置信区间漏斗 (Confidence Interval Funnel)
      if (showFunnel !== false) {
        const upperData = predictedData
          .filter(d => (d as any).upperBound !== undefined)
          .map(d => ({ time: d.time as any, value: (d as any).upperBound! }));
        
        const lowerData = predictedData
          .filter(d => (d as any).lowerBound !== undefined)
          .map(d => ({ time: d.time as any, value: (d as any).lowerBound! }));

        if (upperData.length > 0) {
          const upperSeries = chart.addSeries(LineSeries, {
            color: isDark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
            lineWidth: 1,
            lineStyle: 2, // Dashed
            crosshairMarkerVisible: false,
          });
          upperSeries.setData(upperData);
        }

        if (lowerData.length > 0) {
          const lowerSeries = chart.addSeries(LineSeries, {
            color: isDark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
            lineWidth: 1,
            lineStyle: 2, // Dashed
            crosshairMarkerVisible: false,
          });
          lowerSeries.setData(lowerData);
        }
      }
      
      // 同花顺风格：预测区域背景高亮色块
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
        chart.priceScale('left').applyOptions({
          scaleMargins: { top: 0, bottom: 0 },
        });
        
        // 我们从历史最后一根（或预测第一根）填到最后一根预测
        const bgData = [
          { time: lastHist.time, value: 100 },
          ...predictedData.map(d => ({ time: d.time, value: 100 }))
        ];
         
        bgSeries.setData(bgData as any);
      }
      
      // 同花顺风格：量化平行基准线 (从最后一根实际K线的收盘价向右平铺)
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
         
        baselineSeries.setData(baselineData as any);
      }

      // 初始化时：将“当天最后的数据日期（历史最后一日）”作为视觉锚点锁定在图表可视区
      if (historicalData.length > 0) {
        const setInitialZoom = () => {
          const histCount = historicalData.length;
          chart.timeScale().setVisibleLogicalRange({
            from: Math.max(0, histCount - 45), // 往左看 45 根，实现“放大这个程度”
            to: histCount + Math.min(predictedData.length, 5) // 往右看 5 根，保持右侧留白并露出预测开头
          });
        };
        // 立即执行一次
        setInitialZoom();
        // 延迟执行一次，防止父容器宽度未完全就绪导致 range 被重置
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
            width: Math.max(0, x2 - x1 + 10), // 加一点 padding 包住最后一根 K 线
            visible: true,
          });
        } else {
          setPredOverlay(prev => ({ ...prev, visible: false }));
        }
      };
      
      chart.timeScale().subscribeVisibleLogicalRangeChange(updateOverlay);
      chart.timeScale().subscribeSizeChange(updateOverlay);
      // 图表内部动画或初始渲染需要一点延迟获取准确坐标
      pushTimeout(updateOverlay, 50);
      pushTimeout(updateOverlay, 200);
    }

    // ── MA / BOLL 均线叠加 (贯穿历史与未来) ──────────────────────────────────
    const fullData = [...historicalData, ...predictedData];
    const maSeriesMap: Record<number, any> = {};
    
    if (showMA && fullData.length > 0 && !showBOLL) {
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
    } else if (showBOLL && fullData.length > 0) {
      const bollData = calcBOLL(fullData, 20);
      chart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false }).setData(bollData.mid);
      chart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false }).setData(bollData.up);
      chart.addSeries(LineSeries, { color: '#8B5CF6', lineWidth: 1, crosshairMarkerVisible: false }).setData(bollData.down);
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
           
          predVol.setData(predVolData as any);
        }
      }

      // sync volume to same initial range as main chart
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
      
      const deaSeries = macdChart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false });
      deaSeries.setData(macdData.dea);
      
      const histSeries = macdChart.addSeries(HistogramSeries, { color: '#26A69A' });
      histSeries.setData(macdData.macd as HistogramData[]);
      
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
      
      rsiChart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false }).setData(rsi6Data);
      rsiChart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false }).setData(rsi12Data);
      rsiChart.addSeries(LineSeries, { color: '#8B5CF6', lineWidth: 1, crosshairMarkerVisible: false }).setData(rsi24Data);
      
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
      
      kdjChart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false }).setData(kdjData.k);
      kdjChart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false }).setData(kdjData.d);
      kdjChart.addSeries(LineSeries, { color: '#8B5CF6', lineWidth: 1, crosshairMarkerVisible: false }).setData(kdjData.j);
      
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
          time: (bar as any).date || bar.time,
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
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [historicalData, predictedData, height, cnColorMode, showMA, showVolume, showMACD, showRSI, showKDJ, showBOLL, showCrosshairSync, showFunnel, showPrediction, isDark]);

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
              <span className={hoveredBar.open >= (hoveredBar.close - (hoveredBar.close * (hoveredBar.changePct || 0) / 100)) ? 'text-red-500' : 'text-green-500'}>{hoveredBar.open.toFixed(2)}</span>
            </span>
            <span>
              <span className="text-secondary-text mr-0.5">高</span>
              <span className={hoveredBar.high >= (hoveredBar.close - (hoveredBar.close * (hoveredBar.changePct || 0) / 100)) ? 'text-red-500' : 'text-green-500'}>{hoveredBar.high.toFixed(2)}</span>
            </span>
            <span>
              <span className="text-secondary-text mr-0.5">低</span>
              <span className={hoveredBar.low >= (hoveredBar.close - (hoveredBar.close * (hoveredBar.changePct || 0) / 100)) ? 'text-red-500' : 'text-green-500'}>{hoveredBar.low.toFixed(2)}</span>
            </span>
            <span>
              <span className="text-secondary-text mr-0.5">收</span>
              <span className={hoveredBar.isUp ? 'text-red-500' : 'text-green-500 font-bold'}>{hoveredBar.close.toFixed(2)}</span>
            </span>
            {hoveredBar.changePct !== undefined && (
              <span className={hoveredBar.isUp ? 'text-red-500' : 'text-green-500'}>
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
                      <li><span className="text-red-500 font-medium">看涨 (多头排列)</span>：MA5 &gt; MA10 &gt; MA20，上行阻力小。</li>
                      <li><span className="text-green-500 font-medium">看跌 (空头排列)</span>：MA20 &gt; MA10 &gt; MA5，市场抛压重。</li>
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
        const pct = (diff / lastHist.close) * 100;
        const isUp = diff >= 0;
        const colorClass = isUp ? 'text-red-500' : 'text-green-500';
        
        return (
          <div className="absolute top-2 left-0 w-full px-4 flex flex-col gap-2 pointer-events-none z-10">
            {/* 标题 */}
            <div className="flex items-baseline gap-2">
              <span className="text-base sm:text-lg font-semibold text-foreground">
                未来{predLen ?? predictedData.length}日走势预测
              </span>
              <span className={`text-sm sm:text-base font-bold ${colorClass}`}>
                {isUp ? '+' : ''}{pct.toFixed(2)}%
              </span>
            </div>
            
            {/* 标尺线 */}
            <div className="flex items-center text-[10px] sm:text-xs text-muted-text/80 mt-1 opacity-70">
              <div className="w-1/2 flex items-center">
                <div className="w-2 border-l border-muted-text/50 h-2"></div>
                <div className="flex-1 border-t border-muted-text/50"></div>
                <span className="px-2 whitespace-nowrap">对比周期{Math.min(20, historicalData.length)}日</span>
                <div className="flex-1 border-t border-muted-text/50"></div>
              </div>
              <div className="w-1/2 flex items-center" style={{ color: isUp ? '#ef5350' : '#26a69a' }}>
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
        
        {/* 同花顺风格：预测区域背景色块 — 仅背景半透明，不虚化K线内容 */}
        {predOverlay.visible && (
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
