import type React from 'react';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  createChart, ColorType, CrosshairMode, LineStyle,
  CandlestickSeries, LineSeries, AreaSeries, HistogramSeries, createSeriesMarkers,
  type IChartApi, type ISeriesApi, type SeriesType, type Time, type MouseEventParams,
  type SeriesMarker,
} from 'lightweight-charts';
import type { KLinePeriodData, KLinePeriod, ChipDistributionInfo } from '../../api/kline';
import { calcMA5Strategy, type BarSignal } from '../../utils/ma5Strategy';
import { calcTaoTSignals } from '../../utils/taoTSignals';
import { calcCES } from '../../utils/compositeSignal';
import { calcT0Signals, type T0StrategyResult } from '../../utils/t0Strategy';
import { useT0Store } from '../../stores/t0Store';
import { useRealtimeQuote } from '../../hooks';
import { isMinutePeriod, normalizeKLineTime } from '../../utils/klineNormalize';
import { Maximize, Minimize, Eye, EyeOff, Bell, BellOff, AlertTriangle, TrendingUp, X, ChevronDown, ChevronUp } from 'lucide-react';

function getCSSColor(varName: string, defaultColor: string): string {
  if (typeof window === 'undefined') return defaultColor;
  try {
    const val = window.getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
    return val || defaultColor;
  } catch {
    return defaultColor;
  }
}

const PERIOD_LABELS: Record<string, string> = {
  day: '日线', week: '周线', month: '月线',
  '60min': '60分', '30min': '30分', '15min': '15分', '5min': '5分', '1min': '分时'
};

/**
 * K 线时间适配：统一走 klineNormalize 归一化管道（与 PredictionPanel 图表同口径）。
 * - 分钟线 → +08:00 下的 Unix 秒时间戳（历史缺陷：此处按 UTC 解析导致时间轴偏移 8 小时）
 * - 日/周/月线 → YYYY-MM-DD
 */
function toChartTime(dateStr: string, isMinute: boolean): Time {
  return normalizeKLineTime(dateStr, isMinute ? '5min' : 'day') as Time;
}

function fmtVol(v: number): string {
  if (v >= 1e8) return (v / 1e8).toFixed(2) + '亿';
  if (v >= 1e4) return (v / 1e4).toFixed(2) + '万';
  return String(v);
}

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
  /** 筹码分布数据，如果提供则在 K 线图右侧叠加筹码价格线 */
  chip?: ChipDistributionInfo;
  /** AI 最新操作建议（buy/sell/hold 等），用于统一信号显示 */
  latestAction?: string;
  /** 预测改变的警告 **/
  predictionAlert?: {
    message: string;
    level: 'info' | 'warning' | 'critical';
  };
  /** 持仓买入价（成本线），所有周期显示 */
  costPrice?: number | null;
}

const SIGNAL_COLORS: Record<string, string> = {
  big_yang: '#ff4d4f',
  buy_point: '#52c41a',
  half_sell: '#faad14',
  break_ma5: '#ff7a00',
  clear_all: '#cf1322',
};

const SIGNAL_SHAPES: Record<string, 'arrowUp' | 'arrowDown' | 'circle'> = {
  big_yang: 'circle',
  buy_point: 'arrowUp',
  half_sell: 'arrowDown',
  break_ma5: 'arrowDown',
  clear_all: 'arrowDown',
};

export const MultiPeriodKLineChart: React.FC<MultiPeriodKLineChartProps> = ({
  stockCode, stockName, periods, activePeriod: activePeriodProp, height = 420,
  onAnnotationClick, isDark, className = '', chip, latestAction, predictionAlert, costPrice
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const volContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const volChartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const vwapRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const ma5Ref = useRef<ISeriesApi<SeriesType> | null>(null);
  const ma10Ref = useRef<ISeriesApi<SeriesType> | null>(null);
  const ma20Ref = useRef<ISeriesApi<SeriesType> | null>(null);
  const volSeriesRef = useRef<ISeriesApi<SeriesType> | null>(null);

  const [isFullscreen, setIsFullscreen] = useState(false);
  const [showMA10, setShowMA10] = useState(false);
  const [showMA20, setShowMA20] = useState(false);
  const [showVolume, setShowVolume] = useState(true);
  const [alertPrice, setAlertPrice] = useState('');
  const [showAlertInput, setShowAlertInput] = useState(false);
  const [alertLines, setAlertLines] = useState<Array<{ price: number; id: string }>>([]);
  const [showTaoT, setShowTaoT] = useState(false);
  const activePeriod = activePeriodProp ?? (periods[0]?.period as KLinePeriod) ?? 'day';
  const [selectedPeriod, setSelectedPeriod] = useState<KLinePeriod>(activePeriod);
  const [tooltip, setTooltip] = useState<{
    date: string;
    open: number;
    high: number;
    low: number;
    close: number;
    changePct: number;
    isUp: boolean;
    volume?: number;
    volumeRatio?: number;
    amount?: number;
  } | null>(null);

  const isT0Enabled = useT0Store(s => s.isT0(stockCode));
  const [t0Result, setT0Result] = useState<T0StrategyResult | null>(null);


  const dark = isDark ?? document.documentElement.classList.contains('dark');
  const bgColor = 'transparent';
  const textColor = dark ? '#d1d5db' : '#374151';
  const gridColor = dark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';

  const { upColor, downColor } = useMemo(() => {
    const isUSOrHK = /^[A-Z]+$/.test(stockCode) || stockCode.toLowerCase().endsWith('.hk') || stockCode.toLowerCase().startsWith('hk');
    const defaultUp = isUSOrHK ? '#26a69a' : '#ef5350';
    const defaultDown = isUSOrHK ? '#ef5350' : '#26a69a';
    const up = getCSSColor('--home-price-up', defaultUp);
    const down = getCSSColor('--home-price-down', defaultDown);
    return { upColor: up, downColor: down };
  }, [stockCode, dark]);

  const activePData = useMemo(() => periods.find((p) => p.period === selectedPeriod), [periods, selectedPeriod]);
  const strategy = useMemo(() => activePData ? calcMA5Strategy(activePData.bars) : null, [activePData]);

  const activePDataRef = useRef(activePData);
  const selectedPeriodRef = useRef(selectedPeriod);
  useEffect(() => {
    activePDataRef.current = activePData;
    selectedPeriodRef.current = selectedPeriod;
  }, [activePData, selectedPeriod]);

  // 引入实时行情
  const { quote } = useRealtimeQuote(stockCode, { enabled: true });

  // 初始化图表
  useLayoutEffect(() => {
    if (!containerRef.current) return;
    const chart = createChart(containerRef.current, {
      layout: { background: { type: ColorType.Solid, color: bgColor }, textColor, fontSize: 11 },
      grid: { vertLines: { color: gridColor, style: LineStyle.SparseDotted }, horzLines: { color: gridColor, style: LineStyle.SparseDotted } },
      crosshair: { 
        mode: CrosshairMode.Normal,
        vertLine: { width: 1, color: dark ? '#555' : '#aaa', style: LineStyle.Dashed, labelBackgroundColor: dark ? '#333' : '#666' },
        horzLine: { width: 1, color: dark ? '#555' : '#aaa', style: LineStyle.Dashed, labelBackgroundColor: dark ? '#333' : '#666' }
      },
      rightPriceScale: { borderColor: gridColor, scaleMargins: { top: 0.1, bottom: 0.1 } },
      timeScale: { borderColor: gridColor, timeVisible: true, secondsVisible: false, rightOffset: 0, fixRightEdge: true },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: { time: true, price: true } },
      width: containerRef.current.clientWidth, height,
    });
    chartRef.current = chart;

    chart.subscribeCrosshairMove((param: MouseEventParams) => {
      if (!param.point || !param.time || !candleRef.current) { setTooltip(null); return; }
      const pData = activePDataRef.current;
      
      let dateStr = '';
      if (typeof param.time === 'number') {
         const d = new Date(param.time * 1000);
         const yr = d.getUTCFullYear();
         const mo = String(d.getUTCMonth() + 1).padStart(2, '0');
         const da = String(d.getUTCDate()).padStart(2, '0');
         const hr = String(d.getUTCHours()).padStart(2, '0');
         const mi = String(d.getUTCMinutes()).padStart(2, '0');
         dateStr = `${yr}-${mo}-${da} ${hr}:${mi}`;
      } else if (typeof param.time === 'object') {
         dateStr = `${param.time.year}-${String(param.time.month).padStart(2, '0')}-${String(param.time.day).padStart(2, '0')}`;
      } else {
         dateStr = String(param.time);
      }
      
      const rawBar = pData?.bars.find((b) => b.date === dateStr || b.date.startsWith(dateStr));
      if (rawBar && rawBar.open != null && rawBar.close != null) {
        const changePct = ((rawBar.close - rawBar.open) / rawBar.open) * 100;
        setTooltip({
          date: rawBar.date,
          open: rawBar.open,
          high: rawBar.high || rawBar.close,
          low: rawBar.low || rawBar.close,
          close: rawBar.close,
          changePct,
          isUp: rawBar.close >= rawBar.open,
          volume: rawBar.volume,
          volumeRatio: rawBar.volumeRatio,
          amount: rawBar.amount,
        });
      } else {
        setTooltip(null);
      }
    });
    // 同步成交量图十字线
    if (volChartRef.current) {
      chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
        if (range) try { volChartRef.current?.timeScale().setVisibleLogicalRange(range); } catch {/**/}
      });
    }

    let timeoutId: ReturnType<typeof setTimeout>;
    const observer = new ResizeObserver((entries: any) => {
      clearTimeout(timeoutId);
      timeoutId = setTimeout(() => {
        if (!chartRef.current) return;
        const w = Math.floor(entries[0]?.contentRect.width ?? 0);
        if (w > 0) { try { chart.applyOptions({ width: w }); } catch { /**/ } }
      }, 150);
    });
    observer.observe(containerRef.current);

    return () => { 
      observer.disconnect(); 
      if (chartRef.current) {
        try { chartRef.current.remove(); } catch { /**/ }
        chartRef.current = null;
      }
      candleRef.current = null;
      vwapRef.current = null;
      ma5Ref.current = null;
      ma10Ref.current = null;
      ma20Ref.current = null;
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dark]);

  // 渲染数据
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !activePData || activePData.bars.length === 0) return;

    // 清除旧系列
    [candleRef, vwapRef, ma5Ref, ma10Ref, ma20Ref].forEach((r) => {
      if (r.current) { try { chart.removeSeries(r.current); } catch { /**/ } r.current = null; }
    });

    const validBars = activePData.bars.filter((b) => b.open != null && b.close != null);
    
    // 如果是分时线 (1min)，则渲染为主线图 + 均价线
    if (selectedPeriod === '1min') {
      const areaSeries = chart.addSeries(AreaSeries, {
        lineColor: '#2196f3',
        topColor: 'rgba(33, 150, 243, 0.4)',
        bottomColor: 'rgba(33, 150, 243, 0.0)',
        lineWidth: 2,
        priceLineVisible: true,
      });
      candleRef.current = areaSeries;
      const areaData = validBars.map((b) => ({ time: toChartTime(b.date, true), value: b.close! }));
      areaSeries.setData(areaData);
      
      // 均价线计算 (VWAP: sum(close*volume)/sum(volume))
      const vwapSeries = chart.addSeries(LineSeries, {
        color: '#FFD700',
        lineWidth: 1,
        lineStyle: LineStyle.Solid,
        priceLineVisible: false,
        lastValueVisible: true,
        title: '均价',
      });
      vwapRef.current = vwapSeries;
      let cumVol = 0;
      let cumAmount = 0;
      const vwapData = validBars.map((b) => {
        const vol = b.volume || 0;
        cumVol += vol;
        cumAmount += (b.close || 0) * vol;
        return {
          time: toChartTime(b.date, true),
          value: cumVol > 0 ? cumAmount / cumVol : b.close!
        };
      });
      vwapSeries.setData(vwapData);
      
      // 昨收基准线 (用第一个K线的开盘价作为近似昨收)
      if (validBars.length > 0) {
        const basePrice = validBars[0].open!;
        
        if (isT0Enabled) {
          const res = calcT0Signals(validBars, basePrice, 0.005);
          setT0Result(res);
        } else {
          setT0Result(null);
        }

        areaSeries.createPriceLine({
          price: basePrice,
          color: dark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: false,
        });
      }

      // 买入成本线（持仓盯盘，所有周期显示）
      if (costPrice && costPrice > 0) {
        try {
          areaSeries.createPriceLine({
            price: costPrice,
            color: '#F59E0B',
            lineWidth: 2,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: `买入 ${costPrice.toFixed(2)}`,
          });
        } catch {/**/}
      }
    } else {
      // 蜡烛图
      const candle = chart.addSeries(CandlestickSeries, {
        upColor: upColor, downColor: downColor,
        borderUpColor: upColor, borderDownColor: downColor,
        wickUpColor: upColor, wickDownColor: downColor,
      });
      candleRef.current = candle;
      const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
      const candles = validBars.map((b) => ({ time: toChartTime(b.date, isMinute), open: b.open!, high: b.high!, low: b.low!, close: b.close! }));
      candle.setData(candles);

      // 贴价预警线
      for (const al of alertLines) {
        try {
          candle.createPriceLine({
            price: al.price,
            color: '#faad14',
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: `预警 ${al.price}`,
          });
        } catch {/**/}
      }

      // 买入成本线（持仓盯盘，所有周期显示）
      if (costPrice && costPrice > 0) {
        try {
          candle.createPriceLine({
            price: costPrice,
            color: '#F59E0B',
            lineWidth: 2,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: `买入 ${costPrice.toFixed(2)}`,
          });
        } catch {/**/}
      }
    }

    // MA均线：仅在非分时线下显示
    if (selectedPeriod !== '1min') {
      // MA5（主力均线，始终显示，橙色加粗）
      const ma5Series = chart.addSeries(LineSeries, {
        color: '#f97316', lineWidth: 2, lineStyle: LineStyle.Solid,
        priceLineVisible: false, lastValueVisible: true, title: 'MA5',
      });
      ma5Ref.current = ma5Series;
      // MA 线与蜡烛共用同一时间坐标：分钟图必须使用秒时间戳，否则全部折叠到同一天
      const maIsMinute = isMinutePeriod(selectedPeriod);
      const ma5Data = activePData.bars.filter((b) => b.ma5 != null).map((b) => ({ time: toChartTime(b.date, maIsMinute), value: b.ma5! }));
      ma5Series.setData(ma5Data);

      // MA10（可选）
      const ma10Series = chart.addSeries(LineSeries, {
        color: '#8b5cf6', lineWidth: 1, lineStyle: LineStyle.Dashed,
        priceLineVisible: false, lastValueVisible: false, title: 'MA10', visible: showMA10,
      });
      ma10Ref.current = ma10Series;
      const ma10Data = activePData.bars.filter((b) => b.ma10 != null).map((b) => ({ time: toChartTime(b.date, maIsMinute), value: b.ma10! }));
      ma10Series.setData(ma10Data);

      // MA20（可选）
      const ma20Series = chart.addSeries(LineSeries, {
        color: '#06b6d4', lineWidth: 1, lineStyle: LineStyle.Dotted,
        priceLineVisible: false, lastValueVisible: false, title: 'MA20', visible: showMA20,
      });
      ma20Ref.current = ma20Series;
      const ma20Data = activePData.bars.filter((b) => b.ma20 != null).map((b) => ({ time: toChartTime(b.date, maIsMinute), value: b.ma20! }));
      ma20Series.setData(ma20Data);
    }

    // ── 信号标记（五大规则 + 做T口诀，合并后一次渲染）──
    const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
    const allMarkers: SeriesMarker<Time>[] = [];

    // 五大规则信号
    if (strategy && strategy.signals.length > 0) {
      const signalsByDate = new Map<string, BarSignal[]>();
      strategy.signals.forEach((s) => {
        if (!signalsByDate.has(s.date)) signalsByDate.set(s.date, []);
        signalsByDate.get(s.date)!.push(s);
      });
      Array.from(signalsByDate.entries()).forEach(([date, sigs]) => {
        sigs.forEach((s, idx) => {
          allMarkers.push({
            time: toChartTime(date, isMinute),
            position: (s.type === 'buy_point' || s.type === 'big_yang') ? 'belowBar' : 'aboveBar',
            shape: SIGNAL_SHAPES[s.type] ?? 'circle',
            color: SIGNAL_COLORS[s.type] ?? '#888',
            text: idx === 0 ? ({
              big_yang: 'B', buy_point: 'B', half_sell: 'S', break_ma5: 'S', clear_all: 'S',
            }[s.type] ?? '') : '',
            size: s.type === 'buy_point' || s.type === 'clear_all' ? 2 : 1.5,
          });
        });
      });
    }

    // 做T口诀信号（仅在 showTaoT 开启时显示）
    if (showTaoT && activePData) {
      const taoTSigs = calcTaoTSignals(activePData.bars);
      // 做T入场：翠绿色向上箭头，位于 K 线下方
      // 做T离场：橙红色向下箭头，位于 K 线上方
      const TAOT_ENTRY_COLOR = '#10d9a0'; // 亮翠绿
      const TAOT_EXIT_COLOR  = '#ff6b6b'; // 柔红
      taoTSigs.forEach((sig) => {
        allMarkers.push({
          time: toChartTime(sig.date, isMinute),
          position: sig.type === 'taot_entry' ? 'belowBar' : 'aboveBar',
          shape: sig.type === 'taot_entry' ? 'arrowUp' : 'arrowDown',
          color: sig.type === 'taot_entry' ? TAOT_ENTRY_COLOR : TAOT_EXIT_COLOR,
          text: sig.type === 'taot_entry' ? 'B' : 'S',
          size: sig.rule === 'open_up' || sig.rule === 'open_down' ? 2.2 : 1.8,
        });
      });
    }

    // ── T+0 智能决策标记（仅1分钟且开启T0）──
    if (isT0Enabled && t0Result && isMinute) {
      t0Result.signals.forEach((sig) => {
        let color = '#888';
        let shape: 'circle' | 'arrowUp' | 'arrowDown' = 'circle';
        let text = '';
        if (sig.type === 'SELL_T') { color = '#ef4444'; shape = 'arrowDown'; text = 'S'; }
        if (sig.type === 'BUY_T') { color = '#10b981'; shape = 'arrowUp'; text = 'B'; }
        if (sig.type === 'WATCH_SPIKE') { color = '#f59e0b'; shape = 'circle'; text = 'S'; }
        if (sig.type === 'BACK_VWAP') { color = '#3b82f6'; shape = 'circle'; text = 'B'; }
        
        if (text) {
          allMarkers.push({
            time: toChartTime(sig.date, true),
            position: shape === 'arrowDown' ? 'aboveBar' : 'belowBar',
            shape, color, text, size: 2
          });
        }
      });
    }

    if (candleRef.current && allMarkers.length > 0) {
      // lightweight-charts 要求 markers 按时间升序，且同一时间不能有多个 marker
      const uniqueMarkers = new Map<string, any>();
      allMarkers.forEach(m => {
        const t = String(m.time);
        if (uniqueMarkers.has(t)) {
          const existing = uniqueMarkers.get(t);
          if (m.text && existing.text && !existing.text.includes(m.text)) {
            existing.text = existing.text + '/' + m.text;
          } else if (m.text) {
            existing.text = m.text;
          }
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
      finalMarkers.sort((a, b) => (String(a.time) < String(b.time) ? -1 : 1));
      try { createSeriesMarkers(candleRef.current, finalMarkers); } catch (e) { console.warn('createSeriesMarkers error:', e); }
    } else if (candleRef.current) {
      try { createSeriesMarkers(candleRef.current, []); } catch { /**/ }
    }

    // ── 筹码价格线（仅在日线/周线/月线下显示） ──
    const isNonMinutePeriod = selectedPeriod === 'day' || selectedPeriod === 'week' || selectedPeriod === 'month';
    if (chip && candleRef.current && isNonMinutePeriod) {
      const series = candleRef.current;
      // 平均成本线（金色粗实线）
      if (chip.avgCost && chip.avgCost > 0) {
        try {
          series.createPriceLine({
            price: chip.avgCost,
            color: '#F59E0B',
            lineWidth: 2,
            lineStyle: LineStyle.Solid,
            axisLabelVisible: true,
            title: `均成本 ${chip.avgCost.toFixed(2)}`,
          });
        } catch {/**/}
      }
      // 90% 筹码上限（红色虚线 = 压力区）
      if (chip.cost90High && chip.cost90High > 0) {
        try {
          series.createPriceLine({
            price: chip.cost90High,
            color: '#EF4444',
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: `压力 ${chip.cost90High.toFixed(2)}`,
          });
        } catch {/**/}
      }
      // 90% 筹码下限（绿色虚线 = 支撑区）
      if (chip.cost90Low && chip.cost90Low > 0) {
        try {
          series.createPriceLine({
            price: chip.cost90Low,
            color: '#10B981',
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: `支撑 ${chip.cost90Low.toFixed(2)}`,
          });
        } catch {/**/}
      }
    }

    // 显示最近60根，分时图默认显示一天(240根)
    const total = validBars.length;
    const from = Math.max(0, total - (selectedPeriod === '1min' ? 240 : 60));
    const timeoutId = setTimeout(() => {
      if (!chartRef.current) return;
      try { chart.timeScale().setVisibleLogicalRange({ from: from as any, to: total as any }); } catch { /**/ }
    }, 60);

    return () => clearTimeout(timeoutId);
  }, [activePData, strategy, showMA10, showMA20, selectedPeriod, dark, alertLines, stockCode, stockName, chip, showTaoT, costPrice]);

  // 实时更新最后一个K线
  useEffect(() => {
    if (!quote || !activePData || activePData.bars.length === 0) return;
    const lastBar = activePData.bars[activePData.bars.length - 1];
    
    // 如果日期匹配（如果是日K，日期匹配；如果是分钟，我们简单将当前价格合并到最后一个bar。严格来说分钟需匹配时间，这里先做粗略覆盖，保证视觉上跳动）
    if (selectedPeriod === 'day' && quote.updatedAt && !lastBar.date.startsWith(quote.updatedAt.split('T')[0])) return;

    const newClose = quote.price ?? lastBar.close ?? 0;
    const newHigh = Math.max(lastBar.high || newClose, newClose);
    const newLow = Math.min(lastBar.low || newClose, newClose);

    try {
      const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
      if (selectedPeriod === '1min' && candleRef.current) {
        candleRef.current.update({ time: toChartTime(lastBar.date, true), value: newClose });
      } else if (candleRef.current) {
        candleRef.current.update({ time: toChartTime(lastBar.date, isMinute), open: lastBar.open!, high: newHigh, low: newLow, close: newClose });
      }
      
      // 更新成交量
      if (volSeriesRef.current && quote.volume != null) {
        const isUp = newClose >= lastBar.open!;
        volSeriesRef.current.update({
          time: toChartTime(lastBar.date, isMinute),
          value: Math.max(lastBar.volume || 0, quote.volume),
          color: isUp ? `${upColor}b0` : `${downColor}b0`,
        });
      }
    } catch {/**/}
  }, [quote, activePData, selectedPeriod]);

  // 成交量副图渲染
  useEffect(() => {
    if (!volContainerRef.current || !showVolume) return;
    
    const existingChart = volChartRef.current;
    if (existingChart) { try { existingChart.remove(); } catch {/**/} volChartRef.current = null; }
    if (volSeriesRef.current) volSeriesRef.current = null;
    if (!activePData || activePData.bars.length === 0) return;

    const textColor = dark ? '#d1d5db' : '#374151';
    const gridColor = dark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
    const vc = createChart(volContainerRef.current, {
      layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor, fontSize: 10 },
      grid: { vertLines: { color: 'transparent' }, horzLines: { color: gridColor } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: gridColor, scaleMargins: { top: 0.1, bottom: 0 } },
      timeScale: { borderColor: gridColor, timeVisible: true, secondsVisible: false, rightOffset: 0, fixRightEdge: true },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: { time: true, price: true } },
      width: volContainerRef.current.clientWidth,
      height: 80,
    });
    volChartRef.current = vc;

    const volBars = activePData.bars.filter((b) => b.volume != null && b.open != null && b.close != null);
    const volSeries = vc.addSeries(HistogramSeries, { priceFormat: { type: 'volume' }, color: '#26a69a' });
    volSeriesRef.current = volSeries;
    const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
    volSeries.setData(volBars.map((b) => ({
      time: toChartTime(b.date, isMinute),
      value: b.volume!,
      color: (b.close! >= b.open!) ? `${upColor}b0` : `${downColor}b0`,
    })));

    // 同步主图时间轴
    if (chartRef.current) {
      const range = chartRef.current.timeScale().getVisibleLogicalRange();
      if (range) try { vc.timeScale().setVisibleLogicalRange(range); } catch {/**/}
      chartRef.current.timeScale().subscribeVisibleLogicalRangeChange((r) => {
        if (r) try { vc.timeScale().setVisibleLogicalRange(r); } catch {/**/}
      });
    }

    const obs = new ResizeObserver((entries) => {
      const w = Math.floor(entries[0]?.contentRect.width ?? 0);
      if (w > 0) try { vc.applyOptions({ width: w }); } catch {/**/}
    });
    obs.observe(volContainerRef.current);
    return () => { obs.disconnect(); try { vc.remove(); } catch {/**/} volChartRef.current = null; };
  }, [activePData, showVolume, selectedPeriod, dark]);

  // 同步外部 activePeriod
  useEffect(() => {
    if (activePeriodProp && activePeriodProp !== selectedPeriod) setSelectedPeriod(activePeriodProp);
  }, [activePeriodProp, selectedPeriod]);

  const handleTooltipClick = useCallback(() => {
    if (tooltip && onAnnotationClick) {
      const bar = activePData?.bars.find((b) => b.date === tooltip.date);
      if (bar?.reportId) onAnnotationClick(bar.reportId);
    }
  }, [tooltip, onAnnotationClick, activePData]);

  // ── CES 综合入场评分 ──────────────────────────────────────────────
  const ces = calcCES({
    action: latestAction,
    reportTime: undefined,
    strategy,
    currentPrice: quote?.price ?? activePData?.bars.at(-1)?.close,
    changePct: quote?.changePct,
    volumeRatio: quote?.volumeRatio,
    chip,
  });

  const sigStatusIcon = (status: 'positive' | 'neutral' | 'negative') =>
    status === 'positive' ? '✅' : status === 'negative' ? '🔴' : '⚪';

  return (
    <div className={`flex flex-col gap-2 ${isFullscreen ? 'fixed inset-0 z-50 bg-background p-4' : className}`}>
      {/* T+0 智能决策横幅 */}
      {isT0Enabled && selectedPeriod === '1min' && t0Result && (
        <div className={`relative overflow-hidden rounded-xl border px-4 py-2.5 flex items-center gap-3 transition-all duration-300 ${
          t0Result.currentStatus === 'HOLD' ? 'bg-secondary/10 border-border/50 text-secondary-text' :
          t0Result.currentStatus === 'WATCH_SPIKE' ? 'bg-orange-500/10 border-orange-500/30 text-orange-500 shadow-[0_0_15px_rgba(249,115,22,0.1)]' :
          t0Result.currentStatus === 'SELL_T' ? 'bg-red-500/10 border-red-500/40 text-red-500 shadow-[0_0_15px_rgba(239,68,68,0.2)] animate-pulse' :
          'bg-green-500/10 border-green-500/40 text-green-500 shadow-[0_0_15px_rgba(34,197,94,0.2)] animate-pulse'
        }`}>
          <div className="relative flex items-center justify-center shrink-0">
            {t0Result.currentStatus !== 'HOLD' && (
              <span className={`absolute w-3 h-3 rounded-full animate-ping opacity-75 ${
                t0Result.currentStatus === 'WATCH_SPIKE' ? 'bg-orange-500' :
                t0Result.currentStatus === 'SELL_T' ? 'bg-red-500' : 'bg-green-500'
              }`}></span>
            )}
            <AlertTriangle className={`h-4 w-4 relative z-10 ${t0Result.currentStatus === 'HOLD' ? 'opacity-60' : ''}`} />
          </div>
          <div className="flex flex-col min-w-0 relative z-10">
            <span className="text-[10px] uppercase tracking-wider opacity-60 font-bold mb-0.5">T+0 监控雷达</span>
            <span className="text-sm font-bold tracking-wide truncate">{t0Result.currentDesc}</span>
          </div>
        </div>
      )}

      {/* 预测警报提示横幅 */}
      {predictionAlert && (
        <div className={`rounded-xl border px-3 py-2 flex items-center gap-2 ${
          predictionAlert.level === 'critical' ? 'bg-red-500/10 border-red-500/30 text-red-500' :
          predictionAlert.level === 'warning' ? 'bg-orange-500/10 border-orange-500/30 text-orange-500' :
          'bg-blue-500/10 border-blue-500/30 text-blue-500'
        }`}>
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span className="text-sm font-medium">{predictionAlert.message}</span>
        </div>
      )}

      {/* CES 综合评分横幅 */}
      {(strategy || latestAction) && (
        <div
          className="rounded-xl border px-3 py-2.5 flex flex-col gap-1.5"
          style={{ borderColor: `${ces.color}40`, background: `${ces.color}0D` }}
        >
          {/* 第1行：主结论 + 分数 + 风险 + 置信度 */}
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-bold text-sm" style={{ color: ces.color }}>{ces.verdictLabel}</span>
            <span
              className="text-xs font-mono font-bold px-1.5 py-0.5 rounded-md"
              style={{ color: ces.color, background: `${ces.color}20`, border: `1px solid ${ces.color}40` }}
            >{ces.score}<span className="opacity-60">/100</span></span>
            <span
              className="text-[10px] px-1.5 py-0.5 rounded-full font-medium"
              style={{
                color: ces.riskLevel === 'low' ? '#10b981' : ces.riskLevel === 'high' ? '#ef4444' : '#f59e0b',
                background: ces.riskLevel === 'low' ? '#10b98118' : ces.riskLevel === 'high' ? '#ef444418' : '#f59e0b18',
                border: `1px solid ${ces.riskLevel === 'low' ? '#10b98140' : ces.riskLevel === 'high' ? '#ef444440' : '#f59e0b40'}`,
              }}
            >{ces.riskLabel}</span>
            <span className="text-[10px] text-secondary-text opacity-70 ml-auto">{ces.confidenceLabel}</span>
          </div>
          {/* 第2行：入场时机建议 */}
          <div className="text-xs opacity-80" style={{ color: ces.color }}>
            📍 {ces.timingAdvice}
          </div>
          {/* 第3行：4维信号速览 */}
          <div className="flex flex-wrap gap-x-3 gap-y-0.5">
            {ces.signals.map((sig) => (
              <span key={sig.label} className="text-[10px] text-secondary-text flex items-center gap-0.5">
                <span>{sigStatusIcon(sig.status)}</span>
                <span className="font-medium"
                  style={{ color: sig.status === 'positive' ? '#10b981' : sig.status === 'negative' ? '#f87171' : undefined }}
                >{sig.label}</span>
                <span className="opacity-50 hidden sm:inline">({sig.score}/{sig.maxScore})</span>
              </span>
            ))}
          </div>
        </div>
      )}

      {/* 工具栏 */}
      <div className="flex items-center justify-between gap-2 px-1 overflow-x-auto whitespace-nowrap scrollbar-hide sm:flex-wrap">
        {/* 周期切换 */}
        <div className="flex items-center gap-1 shrink-0 py-1">
          {periods.map((p) => {
            const isActive = p.period === selectedPeriod;
            return (
              <button
                key={p.period} type="button"
                onClick={() => setSelectedPeriod(p.period as KLinePeriod)}
                className={`rounded-lg px-2.5 py-1 text-xs font-medium transition-all ${
                  isActive ? 'bg-primary/15 text-primary ring-1 ring-primary/40' : 'text-secondary-text hover:bg-hover hover:text-foreground'
                }`}
              >
                {p.periodLabel || PERIOD_LABELS[p.period] || p.period}
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-1.5 shrink-0 py-1">
          {/* MA开关（仅非分时） */}
          {selectedPeriod !== '1min' && (
            <>
              <span className="hidden sm:inline text-xs text-secondary-text">均线:</span>
              <span className="hidden sm:inline-flex items-center gap-1 rounded-full bg-orange-500/10 px-2 py-0.5 text-xs font-bold text-orange-400 ring-1 ring-orange-500/30">MA5</span>
              <button type="button" onClick={() => setShowMA10(!showMA10)}
                className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
                  showMA10 ? 'bg-purple-500/10 text-purple-400 ring-purple-500/30' : 'text-secondary-text ring-border/40 hover:ring-border'
                }`}>
                {showMA10 ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />} <span className="hidden sm:inline">MA10</span>
              </button>
              <button type="button" onClick={() => setShowMA20(!showMA20)}
                className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
                  showMA20 ? 'bg-cyan-500/10 text-cyan-400 ring-cyan-500/30' : 'text-secondary-text ring-border/40 hover:ring-border'
                }`}>
                {showMA20 ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />} <span className="hidden sm:inline">MA20</span>
              </button>
            </>
          )}

          {/* 成交量开关 */}
          <button type="button" onClick={() => setShowVolume(!showVolume)}
            className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
              showVolume ? 'bg-blue-500/10 text-blue-400 ring-blue-500/30' : 'text-secondary-text ring-border/40'
            }`}>
            {showVolume ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
            成交量
          </button>

          {/* 预警设置 */}
          <div className="relative">
            <button type="button" onClick={() => setShowAlertInput(!showAlertInput)}
              className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
                alertLines.length > 0 ? 'bg-yellow-500/10 text-yellow-400 ring-yellow-500/30' : 'text-secondary-text ring-border/40 hover:ring-border'
              }`}>
              {alertLines.length > 0 ? <Bell className="h-3 w-3" /> : <BellOff className="h-3 w-3" />}
              <span className="hidden sm:inline">预警{alertLines.length > 0 ? `(${alertLines.length})` : ''}</span>
            </button>
            {showAlertInput && (
              <div className="absolute right-0 top-7 z-20 rounded-xl border border-border bg-card shadow-xl p-3 w-52">
                <div className="text-xs font-semibold mb-2">设置价格预警</div>
                <div className="flex gap-1.5">
                  <input
                    type="number" step="0.01" placeholder="目标价格"
                    value={alertPrice}
                    onChange={(e) => setAlertPrice(e.target.value)}
                    className="flex-1 rounded-lg border border-border bg-background px-2 py-1 text-xs"
                  />
                  <button type="button"
                    onClick={() => {
                      const p = parseFloat(alertPrice);
                      if (!isNaN(p) && p > 0) {
                        setAlertLines((prev) => [...prev, { price: p, id: Date.now().toString() }]);
                        setAlertPrice('');
                        setShowAlertInput(false);
                      }
                    }}
                    className="rounded-lg bg-primary/15 px-2 py-1 text-xs text-primary hover:bg-primary/25">
                    添加
                  </button>
                </div>
                {alertLines.length > 0 && (
                  <div className="mt-2 space-y-1">
                    {alertLines.map((al) => (
                      <div key={al.id} className="flex items-center justify-between text-xs">
                        <span className="text-yellow-400">¥{al.price.toFixed(2)}</span>
                        <button type="button" onClick={() => setAlertLines((prev) => prev.filter((a) => a.id !== al.id))}
                          className="text-secondary-text hover:text-red-400">✕</button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* 做T */}
          <button type="button" onClick={() => setShowTaoT(!showTaoT)}
            className={`flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium ring-1 transition-all ${
              showTaoT
                ? 'bg-emerald-500/15 text-emerald-400 ring-emerald-500/40'
                : 'text-secondary-text ring-border/40 hover:ring-border hover:text-foreground'
            }`}>
            <TrendingUp className="h-3.5 w-3.5" />
            做T
            {showTaoT ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
          </button>

          {/* 全屏 */}
          <button type="button" onClick={() => setIsFullscreen(!isFullscreen)}
            className="flex items-center gap-1 rounded-lg bg-secondary px-2.5 py-1 text-xs font-medium text-secondary-text transition-all hover:bg-hover hover:text-foreground">
            {isFullscreen ? <Minimize className="h-3.5 w-3.5" /> : <Maximize className="h-3.5 w-3.5" />}
            {isFullscreen ? '退出' : '全屏'}
          </button>
        </div>
      </div>

      {/* 图例说明 */}
      <div className="flex flex-wrap items-center gap-3 px-1 text-xs text-secondary-text">
        {[
          { color: '#ff4d4f', shape: '●', label: '大阳线(主力信号)' },
          { color: '#52c41a', shape: '▲', label: '买点(回踩MA5)' },
          { color: '#faad14', shape: '▼', label: '减仓一半' },
          { color: '#ff7a00', shape: '▼', label: '跌破警告' },
          { color: '#cf1322', shape: '▼', label: '清仓信号' },
        ].map((item) => (
          <span key={item.label} className="flex items-center gap-1">
            <span style={{ color: item.color }}>{item.shape}</span>
            {item.label}
          </span>
        ))}
      </div>

      {/* 主图区域 */}
      <div className={`relative overflow-hidden rounded-xl border border-border/50 ${isFullscreen ? 'flex-1' : ''}`}>
        <div ref={containerRef} style={{ height: isFullscreen ? '100%' : height }} />
        {/* 股票名称水印：右上角固定显示，方便随时确认当前标的 */}
        {(stockName || stockCode) && (
          <div className="absolute right-2 top-2 z-10 pointer-events-none select-none flex items-center gap-1.5 rounded-lg bg-card/60 backdrop-blur-sm px-2 py-1 border border-border/30">
            {stockName && (
              <span className="text-[13px] font-bold text-foreground/80 leading-none">{stockName}</span>
            )}
            <span className="text-[10px] font-mono text-muted-text/70 leading-none">{stockCode}</span>
          </div>
        )}
        {tooltip && (
          <div
            className="absolute left-2 top-2 z-10 rounded shadow-sm border border-border/50 bg-card/80 px-2 py-1 text-[11px] font-mono tracking-tight backdrop-blur-md cursor-pointer flex flex-wrap items-center gap-x-2.5 gap-y-0.5 max-w-[90%]"
            onClick={handleTooltipClick}
            aria-label="点击查看详情"
          >
            <span className="font-semibold text-foreground">{tooltip.date}</span>
            <span><span className="text-secondary-text mr-0.5">开</span><span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.open.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-0.5">高</span><span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.high.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-0.5">低</span><span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.low.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-0.5">收</span><span className="font-bold" style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.close.toFixed(2)}</span></span>
            <span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.isUp ? '+' : ''}{tooltip.changePct.toFixed(2)}%</span>
            {tooltip.volume != null && tooltip.volume > 0 && (
              <span><span className="text-secondary-text mr-0.5">量</span><span className="text-foreground">{fmtVol(tooltip.volume)}</span></span>
            )}
            {tooltip.volumeRatio != null && (
              <span><span className="text-secondary-text mr-0.5">量比</span><span className={tooltip.volumeRatio > 2 ? 'text-yellow-400 font-bold' : 'text-foreground'}>{tooltip.volumeRatio.toFixed(2)}x</span></span>
            )}
          </div>
        )}
      </div>

      {/* 成交量副图 */}
      {showVolume && (
        <div className="rounded-xl border border-border/40 overflow-hidden">
          <div ref={volContainerRef} style={{ height: 80 }} />
        </div>
      )}

      {/* 做T系统分析面板 */}
      {showTaoT && (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 overflow-hidden">
          {/* 标题栏 */}
          <div className="flex items-center justify-between px-3 py-2 border-b border-emerald-500/20">
            <div className="flex items-center gap-2 flex-wrap">
              <div className="flex items-center gap-1.5">
                <TrendingUp className="h-3.5 w-3.5 text-emerald-400" />
                <span className="text-xs font-bold text-emerald-400">做T系统分析</span>
              </div>
              <span className="flex items-center gap-1 text-[10px]">
                <span className="font-black text-sm leading-none" style={{ color: '#10d9a0' }}>↑</span>
                <span className="text-secondary-text">绿箭=入场</span>
              </span>
              <span className="flex items-center gap-1 text-[10px]">
                <span className="font-black text-sm leading-none" style={{ color: '#ff6b6b' }}>↓</span>
                <span className="text-secondary-text">红箭=离场</span>
              </span>
            </div>
            <button type="button" onClick={() => setShowTaoT(false)}
              className="text-secondary-text hover:text-foreground transition-colors shrink-0">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>

          {/* 六句口诀卡片 */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 p-3">
            {/* ① 三线齐上 */}
            <div className="flex items-start gap-2.5 rounded-lg p-2.5 hover:scale-[1.01] transition-all"
              style={{ background: 'rgba(34,197,94,0.08)', border: '1px solid rgba(34,197,94,0.25)' }}>
              <span className="text-base leading-none mt-0.5 shrink-0">📈</span>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-1.5 mb-1">
                  <span className="text-xs font-bold" style={{ color: '#22c55e' }}>三线齐上</span>
                  <span className="text-[10px] px-1 py-0.5 rounded font-medium" style={{ color: '#16a34a', background: '#22c55e20', border: '1px solid #22c55e40' }}>强势</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-[10px]">
                    <span className="font-black" style={{ color: '#10d9a0' }}>↑</span>
                    <span className="font-semibold" style={{ color: '#10d9a0' }}>建仓</span>
                    <span className="text-secondary-text opacity-70">— 价格回踩中轨(MA20)</span>
                  </span>
                  <span className="flex items-center gap-0.5 text-[10px]">
                    <span className="font-black" style={{ color: '#ff6b6b' }}>↓</span>
                    <span className="font-semibold" style={{ color: '#ff6b6b' }}>减仓</span>
                    <span className="text-secondary-text opacity-70">— 价格触及上轨(BB+2σ)</span>
                  </span>
                </div>
              </div>
            </div>

            {/* ② 三线走平 */}
            <div className="flex items-start gap-2.5 rounded-lg p-2.5 hover:scale-[1.01] transition-all"
              style={{ background: 'rgba(59,130,246,0.08)', border: '1px solid rgba(59,130,246,0.25)' }}>
              <span className="text-base leading-none mt-0.5 shrink-0">➡️</span>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-1.5 mb-1">
                  <span className="text-xs font-bold" style={{ color: '#3b82f6' }}>三线走平</span>
                  <span className="text-[10px] px-1 py-0.5 rounded font-medium" style={{ color: '#2563eb', background: '#3b82f620', border: '1px solid #3b82f640' }}>震荡</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-[10px]">
                    <span className="font-black" style={{ color: '#10d9a0' }}>↑</span>
                    <span className="font-semibold" style={{ color: '#10d9a0' }}>低吸</span>
                    <span className="text-secondary-text opacity-70">— 价格触及下轨(BB−2σ)</span>
                  </span>
                  <span className="flex items-center gap-0.5 text-[10px]">
                    <span className="font-black" style={{ color: '#ff6b6b' }}>↓</span>
                    <span className="font-semibold" style={{ color: '#ff6b6b' }}>高抛</span>
                    <span className="text-secondary-text opacity-70">— 价格触及上轨(BB+2σ)</span>
                  </span>
                </div>
              </div>
            </div>

            {/* ③ 三线齐跌 */}
            <div className="flex items-start gap-2.5 rounded-lg p-2.5 hover:scale-[1.01] transition-all"
              style={{ background: 'rgba(248,113,113,0.08)', border: '1px solid rgba(248,113,113,0.25)' }}>
              <span className="text-base leading-none mt-0.5 shrink-0">📉</span>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-1.5 mb-1">
                  <span className="text-xs font-bold" style={{ color: '#f87171' }}>三线齐跌</span>
                  <span className="text-[10px] px-1 py-0.5 rounded font-medium" style={{ color: '#dc2626', background: '#f8717120', border: '1px solid #f8717140' }}>弱势</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-[10px]">
                    <span className="font-black" style={{ color: '#10d9a0' }}>↑</span>
                    <span className="font-semibold" style={{ color: '#10d9a0' }}>博弈</span>
                    <span className="text-secondary-text opacity-70">— 超跌至下轨（风险高）</span>
                  </span>
                  <span className="flex items-center gap-0.5 text-[10px]">
                    <span className="font-black" style={{ color: '#ff6b6b' }}>↓</span>
                    <span className="font-semibold" style={{ color: '#ff6b6b' }}>止盈</span>
                    <span className="text-secondary-text opacity-70">— 反弹触及中轨(MA20)</span>
                  </span>
                </div>
              </div>
            </div>

            {/* ④ 三线开口向上 */}
            <div className="flex items-start gap-2.5 rounded-lg p-2.5 hover:scale-[1.01] transition-all"
              style={{ background: 'rgba(245,158,11,0.08)', border: '1px solid rgba(245,158,11,0.25)' }}>
              <span className="text-base leading-none mt-0.5 shrink-0">🚀</span>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-1.5 mb-1">
                  <span className="text-xs font-bold" style={{ color: '#f59e0b' }}>三线开口向上</span>
                  <span className="text-[10px] px-1 py-0.5 rounded font-medium" style={{ color: '#d97706', background: '#f59e0b20', border: '1px solid #f59e0b40' }}>启动</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-[10px]">
                    <span className="font-black" style={{ color: '#10d9a0' }}>↑</span>
                    <span className="font-semibold" style={{ color: '#10d9a0' }}>启动</span>
                    <span className="text-secondary-text opacity-70">— 三线加速分叉，趋势确立</span>
                  </span>
                </div>
              </div>
            </div>

            {/* ⑤ 三线持续收口 */}
            <div className="flex items-start gap-2.5 rounded-lg p-2.5 hover:scale-[1.01] transition-all"
              style={{ background: 'rgba(167,139,250,0.08)', border: '1px solid rgba(167,139,250,0.25)' }}>
              <span className="text-base leading-none mt-0.5 shrink-0">🔍</span>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-1.5 mb-1">
                  <span className="text-xs font-bold" style={{ color: '#a78bfa' }}>三线持续收口</span>
                  <span className="text-[10px] px-1 py-0.5 rounded font-medium" style={{ color: '#7c3aed', background: '#a78bfa20', border: '1px solid #a78bfa40' }}>观望</span>
                </div>
                <span className="text-[10px] text-secondary-text opacity-70">方向未明，不产生买卖信号，静观其变</span>
              </div>
            </div>

            {/* ⑥ 三线开口向下 */}
            <div className="flex items-start gap-2.5 rounded-lg p-2.5 hover:scale-[1.01] transition-all"
              style={{ background: 'rgba(239,68,68,0.08)', border: '1px solid rgba(239,68,68,0.25)' }}>
              <span className="text-base leading-none mt-0.5 shrink-0">🚨</span>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-1.5 mb-1">
                  <span className="text-xs font-bold" style={{ color: '#ef4444' }}>三线开口向下</span>
                  <span className="text-[10px] px-1 py-0.5 rounded font-medium" style={{ color: '#b91c1c', background: '#ef444420', border: '1px solid #ef444440' }}>离场</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-[10px]">
                    <span className="font-black" style={{ color: '#ff6b6b' }}>↓</span>
                    <span className="font-semibold" style={{ color: '#ff6b6b' }}>离场</span>
                    <span className="text-secondary-text opacity-70">— 三线加速向下分叉，果断清仓</span>
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 五大规则说明 */}
      <div className="grid grid-cols-1 gap-1.5 rounded-xl border border-border/50 bg-card/40 p-3">
        <div className="text-xs font-bold text-foreground mb-1">📋 五大操盘规则</div>
        {[
          { color: '#ff4d4f', rule: '①大阳线', desc: '涨幅≥5%为主力进场信号，无大阳线的股票一律不碰' },
          { color: '#52c41a', rule: '②回踩买点', desc: '大阳线后回踩MA5不破，直接买入（阳线定主力，回踩定买点）' },
          { color: '#faad14', rule: '③远离减仓', desc: '股价大幅偏离MA5，先卖出一半锁定利润，等回踩再买回' },
          { color: '#ff7a00', rule: '④跌破减仓', desc: '收盘跌破MA5立即减仓一半，每天14:50检查' },
          { color: '#cf1322', rule: '⑤连破清仓', desc: '连续3日跌破MA5全部清仓，强势股不会在MA5下停留超3天' },
        ].map((item) => (
          <div key={item.rule} className="flex items-start gap-2 text-xs">
            <span className="font-bold shrink-0 mt-0.5" style={{ color: item.color }}>{item.rule}</span>
            <span className="text-secondary-text">{item.desc}</span>
          </div>
        ))}
      </div>
    </div>
  );
};

export default MultiPeriodKLineChart;
