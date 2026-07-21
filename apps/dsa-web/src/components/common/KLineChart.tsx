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
  CandlestickData,
  HistogramData,
  LineData,
} from 'lightweight-charts';
import { useTheme } from 'next-themes';

export interface KLineData extends CandlestickData {
  time: string;
  volume?: number;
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
  /** 是否同步双图十字线 默认 true */
  showCrosshairSync?: boolean;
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

/** MA 均线配置 */
const MA_CONFIG = [
  { period: 5,  color: '#F59E0B', label: 'MA5'  },
  { period: 10, color: '#06B6D4', label: 'MA10' },
  { period: 20, color: '#8B5CF6', label: 'MA20' },
  { period: 60, color: '#EC4899', label: 'MA60' },
];

/** 计算指定周期的移动平均线数据 */

function calcEMA(data: KLineData[], period: number): number[] {
  const k = 2 / (period + 1);
  const ema: number[] = new Array(data.length).fill(NaN);
  let sum = 0;
  let count = 0;
  for (let i = 0; i < data.length; i++) {
    const val = Number((data[i] as CandlestickData).close ?? 0);
    if (i < period) {
      sum += val;
      count++;
      if (i === period - 1) {
        ema[i] = sum / count;
      }
    } else {
      ema[i] = val * k + ema[i - 1] * (1 - k);
    }
  }
  return ema;
}

function calcMACD(data: KLineData[]) {
  const ema12 = calcEMA(data, 12);
  const ema26 = calcEMA(data, 26);
  const dif: number[] = new Array(data.length).fill(NaN);
  for (let i = 25; i < data.length; i++) {
    dif[i] = ema12[i] - ema26[i];
  }
  
  const dea: number[] = new Array(data.length).fill(NaN);
  let sumDif = 0;
  const deaStartIdx = 25 + 8;
  for (let i = 25; i <= deaStartIdx && i < data.length; i++) {
    sumDif += dif[i];
    if (i === deaStartIdx) {
      dea[i] = sumDif / 9;
    }
  }
  
  const k9 = 2 / 10;
  for (let i = deaStartIdx + 1; i < data.length; i++) {
    dea[i] = dif[i] * k9 + dea[i - 1] * (1 - k9);
  }
  
  const resultDif: LineData[] = [];
  const resultDea: LineData[] = [];
  const resultMacd: HistogramData[] = [];
  for (let i = deaStartIdx; i < data.length; i++) {
    const time = data[i].time as string;
    resultDif.push({ time, value: parseFloat(dif[i].toFixed(4)) });
    resultDea.push({ time, value: parseFloat(dea[i].toFixed(4)) });
    const macdVal = (dif[i] - dea[i]) * 2;
    resultMacd.push({ 
      time, 
      value: parseFloat(macdVal.toFixed(4)), 
      color: macdVal >= 0 ? '#E5393599' : '#00897B99' 
    });
  }
  return { dif: resultDif, dea: resultDea, macd: resultMacd };
}

function calcRSI(data: KLineData[], period: number): LineData[] {
  const result: LineData[] = [];
  if (data.length <= period) return result;

  let avgUp = 0;
  let avgDown = 0;

  for (let i = 1; i <= period; i++) {
    const change = Number((data[i] as CandlestickData).close ?? 0) - Number((data[i - 1] as CandlestickData).close ?? 0);
    if (change > 0) avgUp += change;
    else avgDown -= change;
  }
  avgUp /= period;
  avgDown /= period;

  const firstRs = avgDown === 0 ? 100 : avgUp / avgDown;
  const firstRsi = avgDown === 0 ? 100 : 100 - (100 / (1 + firstRs));
  result.push({ time: data[period].time, value: parseFloat(firstRsi.toFixed(2)) });

  for (let i = period + 1; i < data.length; i++) {
    const change = Number((data[i] as CandlestickData).close ?? 0) - Number((data[i - 1] as CandlestickData).close ?? 0);
    let up = 0;
    let down = 0;
    if (change > 0) up = change;
    else down = -change;

    avgUp = (avgUp * (period - 1) + up) / period;
    avgDown = (avgDown * (period - 1) + down) / period;

    const rs = avgDown === 0 ? 100 : avgUp / avgDown;
    const rsi = avgDown === 0 ? 100 : 100 - (100 / (1 + rs));
    result.push({ time: data[i].time, value: parseFloat(rsi.toFixed(2)) });
  }
  return result;
}

function calcMA(data: KLineData[], period: number): LineData[] {
  const result: LineData[] = [];
  for (let i = period - 1; i < data.length; i++) {
    const slice = data.slice(i - period + 1, i + 1);
    const avg = slice.reduce((sum, d) => sum + Number((d as CandlestickData).close ?? 0), 0) / period;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    result.push({ time: data[i].time as any, value: parseFloat(avg.toFixed(4)) });
  }
  return result;
}

/** 成交量逐 K 线颜色（联动阳线/阴线） */
function buildVolumeData(
  data: KLineData[],
  upColor: string,
  downColor: string,
): HistogramData[] {
  return data
    .filter((d) => d.volume != null && d.volume > 0)
    .map((d) => {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const close = Number((d as any).close ?? 0);
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const open  = Number((d as any).open  ?? 0);
      return {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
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
  showCrosshairSync = true,
}) => {
  const mainRef   = useRef<HTMLDivElement>(null);
  const volumeRef = useRef<HTMLDivElement>(null);
  const macdRef   = useRef<HTMLDivElement>(null);
  const rsiRef    = useRef<HTMLDivElement>(null);
  const [isReady, setIsReady] = useState(false);
  const { resolvedTheme } = useTheme();

  const isDark     = resolvedTheme !== 'light';
  const colors     = cnColorMode ? CN_COLORS : INTL_COLORS;
  const chartTheme = isDark ? DARK_CHART : LIGHT_CHART;

  const hasVolume = showVolume && (
    historicalData.some((d) => d.volume != null && d.volume > 0) ||
    predictedData.some((d)  => d.volume != null && d.volume > 0)
  );

  const panesCount = (hasVolume ? 1 : 0) + (showMACD ? 1 : 0) + (showRSI ? 1 : 0);
  // 高度充足时，副图占比调小至 15%，大幅放大 K 线主图
  const PANE_RATIO = height >= 500 ? 0.15 : 0.20;
  const mainRatio = Math.max(0.4, 1 - panesCount * PANE_RATIO);
  const mainHeight   = Math.round(height * mainRatio);
  const paneHeight   = Math.round((height - mainHeight) / Math.max(1, panesCount));
  
  const volumeHeight = hasVolume ? paneHeight : 0;
  const macdHeight   = showMACD ? paneHeight : 0;
  const rsiHeight    = showRSI ? paneHeight : 0;

  // 预测K线边框：半透明叠加
  const predBorder = isDark ? 'rgba(255,255,255,0.18)' : 'rgba(0,0,0,0.12)';

  useEffect(() => {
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
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      histSeries.setData(historicalData as any);
    }

    // 预测 K 线（浅色半透明，自然区分，不用亮紫 AI 色）
    if (predictedData.length > 0) {
      const predSeries = chart.addSeries(CandlestickSeries, {
        upColor:       colors.predUp,
        downColor:     colors.predDown,
        borderVisible: true,
        borderColor:   predBorder,
        wickUpColor:   colors.predUp,
        wickDownColor: colors.predDown,
      });
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      predSeries.setData(predictedData as any);

      // 显示最近 80 根历史 + 全部预测，密度更合适
      if (predictedData[0]?.time) {
        chart.timeScale().setVisibleRange({
          // eslint-disable-next-line @typescript-eslint/no-explicit-any
          from: historicalData[Math.max(0, historicalData.length - 80)]?.time as any,
          // eslint-disable-next-line @typescript-eslint/no-explicit-any
          to:   predictedData[predictedData.length - 1]?.time as any,
        });
      }
    } else {
      chart.timeScale().fitContent();
    }

    // ── MA 均线叠加 ──────────────────────────────────────────────────
    if (showMA && historicalData.length > 0) {
      MA_CONFIG.forEach(({ period, color }) => {
        if (historicalData.length < period) return;
        const maData = calcMA(historicalData, period);
        if (maData.length === 0) return;
        const maSeries = chart.addSeries(LineSeries, {
          color,
          lineWidth:              1,
          priceLineVisible:       false,
          lastValueVisible:       false,
          crosshairMarkerVisible: false,
        });
        maSeries.setData(maData);
      });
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
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      if (histVolData.length) histVol.setData(histVolData as any);

      // 预测成交量
      if (predictedData.length) {
        const predVolData = buildVolumeData(predictedData, colors.predUp, colors.predDown);
        if (predVolData.length) {
          const predVol = volumeChart.addSeries(HistogramSeries, {
            color:       colors.predVolume,
            priceFormat: { type: 'volume' },
          });
          // eslint-disable-next-line @typescript-eslint/no-explicit-any
          predVol.setData(predVolData as any);
        }
      }

      volumeChart.timeScale().fitContent();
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
      
      macdChart.timeScale().fitContent();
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
      
      rsiChart.timeScale().fitContent();
    }

      const allCharts = [chart, volumeChart, macdChart, rsiChart].filter(Boolean) as IChartApi[];
      const totalDataPoints = historicalData.length + predictedData.length;
      const maxLogicalIndex = Math.max(0, totalDataPoints - 1);

      allCharts.forEach((c) => {
        c.timeScale().subscribeVisibleLogicalRangeChange((range) => {
          if (range) {
            let clampedRange = range;
            // 严格限制横向放大/拖拽的边界，始终将最新数据点作为右侧显示边界，防止未来日期空白区域被显示
            if (range.to > maxLogicalIndex) {
              clampedRange = {
                from: (maxLogicalIndex - (range.to - range.from)) as any,
                to: maxLogicalIndex as any,
              };
              try {
                // 如果是当前正在操作的图表，直接修正它的边界
                c.timeScale().setVisibleLogicalRange(clampedRange);
              } catch {
                // ignore
              }
            }

            if (showCrosshairSync) {
              allCharts.forEach((other) => {
                if (other !== c) {
                  try {
                    other.timeScale().setVisibleLogicalRange(clampedRange);
                  } catch {
                    // ignore sync errors
                  }
                }
              });
            }
          }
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
            } catch {
              // ignore applyOptions errors if chart removed
            }
          }, 100);
        }
      });
      resizeObserver.observe(mainRef.current);
    }

    // 图表准备完成，移除骨架屏
    requestAnimationFrame(() => setIsReady(true));

    return () => {
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      resizeObserver?.disconnect();
      chart.remove();
      volumeChart?.remove();
      macdChart?.remove();
      rsiChart?.remove();
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [historicalData, predictedData, height, cnColorMode, showMA, showVolume, showMACD, showRSI, showCrosshairSync, isDark]);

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

      {/* MA 均线图例 */}
      {showMA && historicalData.length > 0 && (
        <div
          style={{
            position:   'absolute',
            top:        8,
            left:       8,
            zIndex:     10,
            display:    'flex',
            gap:        '0.5rem',
            pointerEvents: 'none',
          }}
        >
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
              {label}
            </span>
          ))}
        </div>
      )}

      {/* 主图容器 */}
      <div ref={mainRef} style={{ width: '100%', height: mainHeight }} />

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
    </div>
  );
};
