import type React from 'react';
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  createChart, ColorType, CrosshairMode, LineStyle,
  CandlestickSeries, LineSeries, AreaSeries, HistogramSeries, createSeriesMarkers,
  type IChartApi, type IPriceLine, type ISeriesApi, type SeriesType, type Time, type MouseEventParams,
  type SeriesMarker, type HistogramData,
} from 'lightweight-charts';
import type { KLineBar, KLinePeriodData, KLinePeriod, ChipDistributionInfo } from '../../api/kline';
import type { AccumulationZone } from '../../api/capitalAccumulation';
import { calcMA5Strategy } from '../../utils/ma5Strategy';
import { calcTaoTSignals } from '../../utils/taoTSignals';
import { calcCES } from '../../utils/compositeSignal';
import {
  calcT0Signals, getT0LiveStatus,
  type T0LiveStatus, type T0StrategyResult, type T0TradeSignal,
} from '../../utils/intradayT0Signals';
import { isSettlementPhaseNow } from '../../utils/t0Shared';
import { sendNotification } from '../../utils/notificationUtils';
import { calcMA, calcMACD, calcRSI, calcKDJ, calcBOLL, type KLineData } from '../../utils/quantCalculations';
import { useT0Store } from '../../stores/t0Store';
import { useUIStore } from '../../stores/uiStore';
import { useRealtimeQuote } from '../../hooks';
import { buildMa5Markers, computeVwapSeries, fmtVolume } from '../../utils/klineChartShared';
import {
  barDisplayKey,
  normalizeOHLCBars,
} from '../../utils/klineNormalize';
import { formatTradingDateLabel } from '../../utils/nextDayProjection';
import { AnchoredPortal } from '../common/AnchoredPortal';
import { Maximize, Minimize, Eye, EyeOff, Bell, BellOff, AlertTriangle, TrendingUp, TrendingDown, X, ChevronDown, ChevronUp } from 'lucide-react';
import {
  CN_COLORS,
  DARK_CHART,
  INTRADAY_FULL_RANGE,
  INTL_COLORS,
  LIGHT_CHART,
  MA_CONFIG,
  PERIOD_LABELS,
  PREDICTION_DAILY_VISIBLE_HISTORY_BARS,
  buildFunnelData,
  buildIntradaySeriesData,
  buildVolumeData,
  getPredictionDefaultVisibleRange,
  getPredictionOverlayRect,
  padIntradayTail,
  restoreIntradayView,
  toChartTime,
} from './multiPeriodKLineChartModel';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

function getCSSColor(varName: string, defaultColor: string): string {
  if (typeof window === 'undefined') return defaultColor;
  try {
    const val = window.getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
    return val || defaultColor;
  } catch {
    return defaultColor;
  }
}

/**
 * v5 的 createSeriesMarkers 每次调用都会往 series 上挂一个新的 markers primitive，
 * 且不会替换旧的那个。数据刷新、切换「做T」都会重跑标记 effect，反复调用会持续累积
 * 残留 primitive；图表重建或销毁后，这些残留视图仍会被画出，lightweight-charts 就会
 * 在 paint 阶段抛 "Object is disposed"。这里统一做「同 series 复用 + setMarkers」。
 */
interface SeriesMarkersHandle {
  series: unknown;
  api: { setMarkers: (markers: any[]) => void; detach: () => void };
}

const applySeriesMarkers = (
  holder: { current: SeriesMarkersHandle | null },
  series: unknown,
  markers: any[],
): void => {
  if (!series) return;
  const existing = holder.current;
  if (existing && existing.series === series) {
    try { existing.api.setMarkers(markers); } catch { /**/ }
    return;
  }
  if (existing) {
    try { existing.api.detach(); } catch { /**/ }
    holder.current = null;
  }
  try {
    const api = createSeriesMarkers(series as any, markers) as any;
    // 只有拿到可用句柄才缓存复用；否则退回每次新建（例如测试里的 mock）
    holder.current = api && typeof api.setMarkers === 'function' && typeof api.detach === 'function'
      ? { series, api }
      : null;
  } catch { /**/ }
};

const detachSeriesMarkers = (holder: { current: SeriesMarkersHandle | null }): void => {
  if (!holder.current) return;
  try { holder.current.api.detach(); } catch { /**/ }
  holder.current = null;
};

/** 主力吸筹区间专属配色（与 B/S、MA5 标记区分开）：弱/中/强 三档 */
const ACCUMULATION_GRADE_COLORS: Record<string, string> = {
  weak: palette('cyan-12'),
  medium: palette('violet-04'),
  strong: palette('purple-01'),
};
const ACCUMULATION_GRADE_LABELS: Record<string, string> = {
  weak: '弱',
  medium: '中',
  strong: '强',
};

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

  // ── 预测模式（由 KLineChart 合并迁移）────────────────────────────────
  /** 预测模式：已归一化历史K线（含 time 字段）。提供后组件进入预测渲染模式（PredictionPanel 使用） */
  historicalData?: KLineData[];
  /** 预测模式：预测K线（含 time 字段） */
  predictedData?: KLineData[];
  /** 预测模式：是否显示 MA5 均线（默认 true） */
  showMA?: boolean;
  /** 预测模式：是否显示预测K线（默认 true） */
  showPrediction?: boolean;
  /** 预测模式：是否显示置信漏斗（默认 true） */
  showFunnel?: boolean;
  /** 预测模式：是否显示 RSI 副图（默认 false） */
  showRSI?: boolean;
  /** 预测模式：是否显示 KDJ 副图（默认 false） */
  showKDJ?: boolean;
  /** 预测模式：是否显示 BOLL 通道（默认 false，开启后替代 MA） */
  showBOLL?: boolean;
  /** 预测模式：是否同步各副图十字光标（默认 true） */
  showCrosshairSync?: boolean;
  /** 预测模式：做T信号（B买/S卖），用于分时/日线图上标注买卖点 */
  t0Signals?: T0TradeSignal[];
  /** 预测模式：主力吸筹区间（仅日线），用于在 K 线上标注吸筹时段与强度 */
  accumulationZones?: AccumulationZone[];
  /** 预测模式：做T口诀标记（默认 false） */
  showTaoT?: boolean;
  /** 预测模式：预测天数（顶部标尺标题，不依赖实际K线根数） */
  predLen?: number;
  /** 预测模式：是否使用 A 股配色（红涨绿跌，默认 true） */
  cnColorMode?: boolean;
}

export const MultiPeriodKLineChart: React.FC<MultiPeriodKLineChartProps> = ({
  stockCode, stockName, periods, activePeriod: activePeriodProp, height = 420,
  onAnnotationClick, isDark, className = '', chip, latestAction, predictionAlert, costPrice,
  historicalData, predictedData = [], showMA = true, showPrediction = true, showFunnel = true,
  showMACD = true, showRSI = true, showKDJ = false, showBOLL = false, showCrosshairSync = true,
  t0Signals = [] as T0TradeSignal[], showTaoT: showTaoTProp = false, predLen = 0, cnColorMode = true,
  accumulationZones,
}) => {
  // 预测模式：PredictionPanel 提供 historicalData 时进入（多周期抽屉不受影响）
  const isPredictionMode = historicalData !== undefined || predictedData.length > 0;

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
  const vwapDataRef = useRef<{ time: any; value: number }[]>([]); // 缓存 VWAP 数据，供延迟重绘用
  const dayHighLineRef = useRef<IPriceLine | null>(null);
  const dayLowLineRef = useRef<IPriceLine | null>(null);

  // ── 预测模式 Refs（KLineChart 合并迁移） ─────────────────────────────
  const mainRef = useRef<HTMLDivElement>(null);
  const volumeRef = useRef<HTMLDivElement>(null);
  const macdRef = useRef<HTMLDivElement>(null);
  const rsiRef = useRef<HTMLDivElement>(null);
  const kdjRef = useRef<HTMLDivElement>(null);
  /** 普通模式 K 线标记句柄（复用避免 primitive 累积） */
  const markersRef = useRef<SeriesMarkersHandle | null>(null);
  /** 预测模式历史 K 线标记句柄（同上） */
  const predMarkersRef = useRef<SeriesMarkersHandle | null>(null);
  const predMainChartRef = useRef<IChartApi | null>(null);
  /** 硬右边界（逻辑索引）：历史 + 实际预测 + 预留槽位，随数据更新 */
  const hardRightRef = useRef(0);
  const predMacdChartRef = useRef<IChartApi | null>(null);
  const predRsiChartRef = useRef<IChartApi | null>(null);
  const predKdjChartRef = useRef<IChartApi | null>(null);
  const predHistSeriesRef = useRef<any>(null);
  const predSeriesRef = useRef<any>(null);
  const predVwapSeriesRef = useRef<any>(null);
  const predVolSeriesRef = useRef<any>(null);
  const predVolChartRef = useRef<IChartApi | null>(null);
  const predMaSeriesMapRef = useRef<Record<number, any>>({});
  const funnelUpperRef = useRef<any>(null);
  const funnelLowerRef = useRef<any>(null);
  const funnelUpper95Ref = useRef<any>(null);
  const funnelLower95Ref = useRef<any>(null);
  const predBgSeriesRef = useRef<any>(null);
  const predBgUncertainSeriesRef = useRef<any>(null);
  const predBaselineSeriesRef = useRef<any>(null);
  const predBollMidRef = useRef<any>(null);
  const predBollUpRef = useRef<any>(null);
  const predBollDownRef = useRef<any>(null);
  const predMacdDifRef = useRef<any>(null);
  const predMacdDeaRef = useRef<any>(null);
  const predMacdHistRef = useRef<any>(null);
  const predRsi6Ref = useRef<any>(null);
  const predRsi12Ref = useRef<any>(null);
  const predRsi24Ref = useRef<any>(null);
  const predKdjKRef = useRef<any>(null);
  const predKdjDRef = useRef<any>(null);
  const predKdjJRef = useRef<any>(null);
  const predLeftDummySeriesRef = useRef<any>(null);

  // 视图锁定状态：每个周期/股票首次渲染时设置一次初始视图（分时适配当日已交易时段、其余锁最近60根），
  // 之后的数据/依赖刷新不再强制调整视图，避免覆盖用户手动缩放造成"忽然放大"。
  const viewLockedByPeriodRef = useRef<Record<string, boolean>>({});
  const prevRenderPeriodRef = useRef<KLinePeriod | null>(null);
  const prevRenderStockRef = useRef<string | null>(null);
  const predictionViewportKeyRef = useRef<string | null>(null);
  const predictedDataRef = useRef<KLineData[]>([]);
  const predOverlayUpdateRef = useRef<(() => void) | null>(null);

  const [isFullscreen, setIsFullscreen] = useState(false);
  const [showVolume, setShowVolume] = useState(true);
  const [alertPrice, setAlertPrice] = useState('');
  const [showAlertInput, setShowAlertInput] = useState(false);
  const alertDialogId = useId();
  const alertInputRef = useRef<HTMLInputElement | null>(null);
  const alertAnchorRef = useRef<HTMLButtonElement | null>(null);
  const [alertLines, setAlertLines] = useState<Array<{ price: number; id: string }>>([]);
  useEffect(() => {
    if (!showAlertInput) return undefined;
    alertInputRef.current?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      setShowAlertInput(false);
      alertAnchorRef.current?.focus();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [showAlertInput]);
  // 记住「做T系统分析」面板开关：上次展开过的会话/页面下次进来保持展开
  const [showTaoT, setShowTaoT] = useState(() => {
    try {
      return localStorage.getItem('dsa-kline-show-t0-panel') === '1';
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem('dsa-kline-show-t0-panel', showTaoT ? '1' : '0');
    } catch {/**/}
  }, [showTaoT]);
  const [uncontrolledPeriod, setUncontrolledPeriod] = useState<KLinePeriod>(
    () => (periods[0]?.period as KLinePeriod) ?? 'day',
  );
  const selectedPeriod = activePeriodProp ?? uncontrolledPeriod;
  /** 主图右侧价格轴当前可见价格范围，用于筹码分布直方图按价格对齐叠加 */
  const [chipPriceRange, setChipPriceRange] = useState<{ min: number; max: number } | null>(null);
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

  // ── 预测模式 State（KLineChart 合并迁移） ─────────────────────────────
  const [predReady, setPredReady] = useState(false);
  const [predOverlay, setPredOverlay] = useState({ left: 0, width: 0, visible: false });
  const [predHoveredBar, setPredHoveredBar] = useState<{
    time: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume?: number;
    changePct?: number;
    isUp: boolean;
    isPrediction: boolean;
  } | null>(null);

  const isT0Enabled = useT0Store(s => s.isT0(stockCode));
  const dark = isDark ?? document.documentElement.classList.contains('dark');
  const bgColor = 'transparent';
  const textColor = dark ? palette('slate-07') : palette('blue-22');
  const gridColor = dark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';

  const { upColor, downColor } = useMemo(() => {
    const isUSOrHK = /^[A-Z]+$/.test(stockCode) || stockCode.toLowerCase().endsWith('.hk') || stockCode.toLowerCase().startsWith('hk');
    const defaultUp = isUSOrHK ? palette('cyan-11') : palette('red-13');
    const defaultDown = isUSOrHK ? palette('red-13') : palette('cyan-11');
    const up = getCSSColor('--home-price-up', defaultUp);
    const down = getCSSColor('--home-price-down', defaultDown);
    return { upColor: up, downColor: down };
  }, [stockCode]);

  const activePData = useMemo(() => periods.find((p) => p.period === selectedPeriod), [periods, selectedPeriod]);
  const strategy = useMemo(() => activePData ? calcMA5Strategy(activePData.bars) : null, [activePData]);

  const activePDataRef = useRef(activePData);
  const selectedPeriodRef = useRef(selectedPeriod);
  useEffect(() => {
    activePDataRef.current = activePData;
    selectedPeriodRef.current = selectedPeriod;
  }, [activePData, selectedPeriod]);

  // 引入实时行情（预测模式下由 PredictionPanel 自行合并实时价，避免双重轮询）
  const { quote } = useRealtimeQuote(stockCode, { enabled: !isPredictionMode });

  // 分时做T实时评估：把实时价并入最后一根K线，随 quote（盘中 3s）刷新重算，
  // 与 PredictionPanel 同口径——"动态提示而非K线走完后报结果"。
  const liveT0Bars = useMemo(() => {
    if (selectedPeriod !== '1min' || !activePData) return [] as KLineBar[];
    const bars = activePData.bars.filter((b) => b.open != null && b.close != null);
    if (!quote?.price || bars.length === 0) return bars;
    const last = { ...bars[bars.length - 1] } as KLineBar;
    if (last.close != null) {
      last.close = quote.price;
      last.high = Math.max(last.high ?? quote.price, quote.price);
      last.low = Math.min(last.low ?? quote.price, quote.price);
      if (quote.volume != null) last.volume = quote.volume;
    }
    return [...bars.slice(0, -1), last];
  }, [activePData, selectedPeriod, quote]);

  const t0LiveStatus = useMemo<T0LiveStatus | null>(() => {
    // 高位/低位提醒对所有分时视图可见；T0 开关仅控制网格雷达与历史信号标记
    if (selectedPeriod !== '1min' || liveT0Bars.length === 0) return null;
    return getT0LiveStatus(liveT0Bars);
  }, [selectedPeriod, liveT0Bars]);

  // 日内高低区间（含实时价），供高低价线随时更新（不依赖 T0 开关）
  const liveDayRange = useMemo(() => {
    if (selectedPeriod !== '1min' || liveT0Bars.length === 0) return null;
    const highs = liveT0Bars.map((b) => b.high ?? b.close ?? 0);
    const lows = liveT0Bars.map((b) => b.low ?? b.close ?? 0);
    return { high: Math.max(...highs), low: Math.min(...lows) };
  }, [selectedPeriod, liveT0Bars]);

  // T+0 网格雷达随实时行情派生，不额外提交一次渲染。
  const t0Result = useMemo<T0StrategyResult | null>(() => {
    if (selectedPeriod === '1min' && isT0Enabled && liveT0Bars.length > 0) {
      const base = liveT0Bars[0]?.open ?? 1;
      return calcT0Signals(liveT0Bars, base, 0.005);
    }
    return null;
  }, [isT0Enabled, selectedPeriod, liveT0Bars]);

  // 日内高低价线随实时行情更新（做T高位/低位动态参考）
  useEffect(() => {
    if (selectedPeriod !== '1min' || !liveDayRange) return;
    dayHighLineRef.current?.applyOptions({ price: liveDayRange.high, title: '日内高' });
    dayLowLineRef.current?.applyOptions({ price: liveDayRange.low, title: '日内低' });
  }, [liveDayRange, selectedPeriod]);

  // ── 做T实时提醒浮窗（状态跳变 + 日内新高/新低，去重防刷屏） ──────────────
  const [t0Toast, setT0Toast] = useState<{ type: 'B' | 'S' | 'LEVEL'; text: string; reasons?: string[] } | null>(null);
  const { notificationsEnabled } = useUIStore();
  const prevStatusActionRef = useRef<string | null>(null);
  const prevDayRangeRef = useRef<{ high: number; low: number } | null>(null);
  const lastLevelAlertRef = useRef<{ high: number; low: number }>({ high: 0, low: 0 });

  useEffect(() => {
    if (!t0Toast) return;
    const timer = window.setTimeout(() => setT0Toast(null), 6000);
    return () => window.clearTimeout(timer);
  }, [t0Toast]);

  // 状态跳变提醒：WAIT→B/S 或 B↔S 切换才弹（同动作持续不重复；打开/切股首帧不弹）
  useEffect(() => {
    if (selectedPeriod !== '1min' || !t0LiveStatus) {
      prevStatusActionRef.current = null;
      return;
    }
    const action = t0LiveStatus.action;
    const prev = prevStatusActionRef.current;
    prevStatusActionRef.current = action;
    if (action === 'WAIT' || prev === action || prev === null) return;
    const isBuy = action === 'B';
    const text = `${stockCode} 现价 ${t0LiveStatus.price.toFixed(2)} 元，满足${isBuy ? '低吸（B）' : '高抛（S）'}条件（日内位置 ${t0LiveStatus.dayPosPct.toFixed(0)}%）`;
    setT0Toast({ type: isBuy ? 'B' : 'S', text, reasons: t0LiveStatus.reasons });
    if (notificationsEnabled) sendNotification(`${stockCode} 做T提醒`, text);
  }, [t0LiveStatus, selectedPeriod, stockCode, notificationsEnabled]);

  // 日内新高/新低提醒（120s 冷却去重，防单边行情刷屏）
  useEffect(() => {
    if (selectedPeriod !== '1min' || !liveDayRange) {
      prevDayRangeRef.current = null;
      return;
    }
    const prev = prevDayRangeRef.current;
    prevDayRangeRef.current = liveDayRange;
    if (!prev) return;
    const now = Date.now();
    if (liveDayRange.high > prev.high && now - lastLevelAlertRef.current.high > 120_000) {
      lastLevelAlertRef.current.high = now;
      const text = `${stockCode} 突破日内新高 ${liveDayRange.high.toFixed(2)} 元（防高抛卖飞，观察滞涨/量价背离）`;
      setT0Toast({ type: 'LEVEL', text });
      if (notificationsEnabled) sendNotification(`${stockCode} 日内新高`, text);
    }
    if (liveDayRange.low < prev.low && now - lastLevelAlertRef.current.low > 120_000) {
      lastLevelAlertRef.current.low = now;
      const text = `${stockCode} 跌破日内新低 ${liveDayRange.low.toFixed(2)} 元（低吸需等止跌企稳，勿接飞刀）`;
      setT0Toast({ type: 'LEVEL', text });
      if (notificationsEnabled) sendNotification(`${stockCode} 日内新低`, text);
    }
  }, [liveDayRange, selectedPeriod, stockCode, notificationsEnabled]);

  // 初始化图表
  useLayoutEffect(() => {
    if (isPredictionMode) return; // 预测模式由下方预测引擎接管同一容器
    if (!containerRef.current) return;
    const chart = createChart(containerRef.current, {
      layout: { background: { type: ColorType.Solid, color: bgColor }, textColor, fontSize: 11, attributionLogo: false },
      grid: { vertLines: { color: gridColor, style: LineStyle.SparseDotted }, horzLines: { color: gridColor, style: LineStyle.SparseDotted } },
      crosshair: { 
        mode: CrosshairMode.Normal,
        vertLine: { width: 1, color: dark ? palette('slate-03') : palette('slate-06'), style: LineStyle.Dashed, labelBackgroundColor: dark ? palette('slate-01') : palette('slate-04') },
        horzLine: { width: 1, color: dark ? palette('slate-03') : palette('slate-06'), style: LineStyle.Dashed, labelBackgroundColor: dark ? palette('slate-01') : palette('slate-04') }
      },
      rightPriceScale: { borderColor: gridColor, scaleMargins: { top: 0.1, bottom: 0.1 } },
      leftPriceScale: { visible: true, borderColor: gridColor, scaleMargins: { top: 0.1, bottom: 0.1 } },
      timeScale: {
        borderColor: gridColor, timeVisible: true, secondsVisible: false, rightOffset: 0,
        fixLeftEdge: selectedPeriod === '1min',
        fixRightEdge: selectedPeriod !== '1min',
      },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: { time: true, price: true } },
      width: containerRef.current.clientWidth, height,
    });
    chartRef.current = chart;
    // 图表重建后重置视图锁定，让新图表重新执行首次视图锁定
    viewLockedByPeriodRef.current = {};
    prevRenderPeriodRef.current = null;
    prevRenderStockRef.current = null;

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
      clearTimeout(timeoutId);
      observer.disconnect(); 
      // 先摘掉标记 primitive，再销毁图表：避免残留视图在 paint 阶段访问已销毁的 canvas
      detachSeriesMarkers(markersRef);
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

  // 渲染数据（多周期模式；预测模式走独立预测引擎）
  useEffect(() => {
    if (isPredictionMode) return;
    const chart = chartRef.current;
    if (!chart || !activePData || activePData.bars.length === 0) return;

    // 周期/股票切换：重置视图锁定，让切换后的首个数据渲染重新锁定初始视图
    if (prevRenderPeriodRef.current !== selectedPeriod || prevRenderStockRef.current !== stockCode) {
      prevRenderPeriodRef.current = selectedPeriod;
      prevRenderStockRef.current = stockCode;
      viewLockedByPeriodRef.current = {};
    }

    // 分时重建前记录当前视图的右边界，重建后据此恢复视图（防止 baseIndex 前移导致窗口右移）
    const intradayPreTo = selectedPeriod === '1min' ? chart.timeScale().getVisibleLogicalRange()?.to ?? null : null;

    // 清除旧系列
    [candleRef, vwapRef, ma5Ref, ma10Ref, ma20Ref].forEach((r) => {
      if (r.current) { try { chart.removeSeries(r.current); } catch { /**/ } r.current = null; }
    });
    dayHighLineRef.current = null;
    dayLowLineRef.current = null;

    const validBars = normalizeOHLCBars(activePData.bars, selectedPeriod);
    
    // 如果是分时线 (1min)，则渲染为主线图 + 均价线
    if (selectedPeriod === '1min') {
      const basePrice = validBars.length > 0 ? validBars[0].open! : 1;

      const areaSeries = chart.addSeries(AreaSeries, {
        lineColor: palette('blue-18'),
        topColor: 'rgba(33, 150, 243, 0.4)',
        bottomColor: 'rgba(33, 150, 243, 0.0)',
        lineWidth: 2,
        priceLineVisible: true,
        priceFormat: {
          type: 'custom',
          formatter: (price: number) => {
            const pct = ((price - basePrice) / basePrice) * 100;
            return (pct > 0 ? '+' : '') + pct.toFixed(2) + '%';
          },
        },
      });
      candleRef.current = areaSeries;
      
      const areaData = padIntradayTail(validBars.map((b) => ({ time: b.time as Time, value: b.close })));
      // 真实分钟K线 + 全天空白尾部铺满，视图由首次锁 {-0.5, 240.5} 适配全天
      areaSeries.setData(areaData);

      // 添加不可见的 dummy 线绑定到 leftPriceScale 以显示左侧绝对价格
      const dummySeries = chart.addSeries(LineSeries, {
        priceScaleId: 'left',
        color: 'transparent',
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      dummySeries.setData(areaData);
      
      // 均价线计算 (VWAP: sum(close*volume)/sum(volume)) - 黄色显示
      // 主题适配：深色用亮金（amber-02），浅色用深琥珀（orange-03），浅背景对比度更高
      const vwapSeries = chart.addSeries(LineSeries, {
        color: dark ? palette('amber-02') : palette('orange-03'),
        lineWidth: 2,
        lineStyle: LineStyle.Solid,
        priceLineVisible: false,
        lastValueVisible: true,
        title: '均价',
      });
      vwapRef.current = vwapSeries;
      // 统一 VWAP 算法（按日重置、按时间去重）——与 PredictionPanel 图表共用
      const finalVwapData = padIntradayTail(computeVwapSeries(validBars, (b) => b.time as Time));
      vwapDataRef.current = finalVwapData;
      vwapSeries.setData(finalVwapData);
      
      // 昨收基准线 (用第一个K线的开盘价作为近似昨收)
      if (validBars.length > 0) {
        areaSeries.createPriceLine({
          price: basePrice,
          color: dark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: false,
        });

        // 日内高低价线（做T高位/低位动态参考，随实时行情更新）
        dayHighLineRef.current = areaSeries.createPriceLine({
          price: Math.max(...validBars.map((b) => b.high)),
          color: palette('red-09'),
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: '日内高',
        });
        dayLowLineRef.current = areaSeries.createPriceLine({
          price: Math.min(...validBars.map((b) => b.low)),
          color: palette('green-05'),
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: '日内低',
        });
      }

      // 买入成本线（持仓盯盘，所有周期显示）
      if (costPrice && costPrice > 0) {
        try {
          areaSeries.createPriceLine({
            price: costPrice,
            color: palette('orange-05'),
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
      const candles = validBars.map((b) => ({
        time: b.time as Time,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      }));
      candle.setData(candles);

      // 添加不可见的 dummy 线绑定到 leftPriceScale 以显示左侧绝对价格标尺
      const dummyLeftSeries = chart.addSeries(LineSeries, {
        priceScaleId: 'left',
        color: 'transparent',
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      dummyLeftSeries.setData(candles.map((c) => ({ time: c.time, value: c.close })));

      // 贴价预警线
      for (const al of alertLines) {
        try {
          candle.createPriceLine({
            price: al.price,
            color: palette('orange-12'),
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
            color: palette('orange-05'),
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
        color: palette('orange-11'), lineWidth: 2, lineStyle: LineStyle.Solid,
        priceLineVisible: false, lastValueVisible: false,
      });
      ma5Ref.current = ma5Series;
      // MA 线与蜡烛共用同一时间坐标：分钟图必须使用秒时间戳，否则全部折叠到同一天
      const ma5Data = validBars.filter((b) => b.ma5 != null).map((b) => ({ time: b.time as Time, value: b.ma5! }));
      ma5Series.setData(ma5Data);

      // MA10
      const ma10Series = chart.addSeries(LineSeries, {
        color: palette('violet-04'), lineWidth: 1, lineStyle: LineStyle.Dashed,
        priceLineVisible: false, lastValueVisible: false,
      });
      ma10Ref.current = ma10Series;
      const ma10Data = validBars.filter((b) => b.ma10 != null).map((b) => ({ time: b.time as Time, value: b.ma10! }));
      ma10Series.setData(ma10Data);

      // MA20
      const ma20Series = chart.addSeries(LineSeries, {
        color: palette('cyan-05'), lineWidth: 1, lineStyle: LineStyle.Dotted,
        priceLineVisible: false, lastValueVisible: false,
      });
      ma20Ref.current = ma20Series;
      const ma20Data = validBars.filter((b) => b.ma20 != null).map((b) => ({ time: b.time as Time, value: b.ma20! }));
      ma20Series.setData(ma20Data);
    }

    // ── 信号标记（五大规则 + 做T口诀，合并后一次渲染）──
    const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
    const allMarkers: SeriesMarker<Time>[] = [];

    // 五大规则信号
    allMarkers.push(...buildMa5Markers(activePData.bars, (date) => toChartTime(date, isMinute)));

    // 做T口诀信号（仅在 showTaoT 开启时显示）
    if (showTaoT && activePData) {
      const taoTSigs = calcTaoTSignals(activePData.bars);
      // 做T入场：翠绿色向上箭头，位于 K 线下方
      // 做T离场：橙红色向下箭头，位于 K 线上方
      const TAOT_ENTRY_COLOR = palette('green-08'); // 亮翠绿
      const TAOT_EXIT_COLOR  = palette('red-24'); // 柔红
      taoTSigs.forEach((sig) => {
        allMarkers.push({
          time: toChartTime(sig.date, isMinute),
          position: sig.type === 'taot_entry' ? 'belowBar' : 'aboveBar',
          shape: sig.type === 'taot_entry' ? 'arrowUp' : 'arrowDown',
          color: sig.type === 'taot_entry' ? TAOT_ENTRY_COLOR : TAOT_EXIT_COLOR,
          text: '',
          size: sig.rule === 'open_up' || sig.rule === 'open_down' ? 1.5 : 1,
        });
      });
    }

    // ── T+0 智能决策标记（仅1分钟且开启T0）──
    if (isT0Enabled && t0Result && isMinute) {
      t0Result.signals.forEach((sig) => {
        let color = palette('slate-05');
        let shape: 'circle' | 'arrowUp' | 'arrowDown' = 'circle';
        if (sig.type === 'SELL_T') { color = palette('red-09'); shape = 'arrowDown'; }
        if (sig.type === 'BUY_T') { color = palette('green-05'); shape = 'arrowUp'; }
        if (sig.type === 'WATCH_SPIKE') { color = palette('orange-05'); shape = 'circle'; }
        if (sig.type === 'BACK_VWAP') { color = palette('blue-23'); shape = 'circle'; }
        
        allMarkers.push({
          time: toChartTime(sig.date, true),
          position: shape === 'arrowDown' ? 'aboveBar' : 'belowBar',
          shape, color, text: '', size: 1.5
        });
      });
    }

    const finalMarkers: SeriesMarker<Time>[] = [];
    if (allMarkers.length > 0) {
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

      finalMarkers.push(...uniqueMarkers.values());
      finalMarkers.sort((a, b) => (String(a.time) < String(b.time) ? -1 : 1));
    }
    if (candleRef.current) {
      applySeriesMarkers(markersRef, candleRef.current, finalMarkers);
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
            color: palette('orange-05'),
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
            color: palette('red-09'),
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
            color: palette('green-05'),
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: `支撑 ${chip.cost90Low.toFixed(2)}`,
          });
        } catch {/**/}
      }
    }

    // 可视范围：每个周期/股票仅首次渲染时设置一次初始视图
    // （分时锁 {-0.5, 240.5} 铺满全天、其余锁最近 60 根），之后的数据/依赖刷新
    // 保持用户当前缩放状态，避免视图被强制拉回造成"忽然放大"
    if (selectedPeriod === '1min' && chartRef.current) {
      restoreIntradayView(chartRef.current.timeScale(), intradayPreTo);
    }
    const shouldLockView = !viewLockedByPeriodRef.current[selectedPeriod];
    if (selectedPeriod === '1min') {
      const timeoutId = setTimeout(() => {
        if (!chartRef.current) return;
        if (shouldLockView) {
          viewLockedByPeriodRef.current[selectedPeriod] = true;
          try {
            // 分时：空白尾部铺满全天（左贴 09:30、右贴 15:00），仅首次锁定，刷新/缩放不重置
            chart.applyOptions({ timeScale: { fixLeftEdge: true, fixRightEdge: false } });
            chart.timeScale().setVisibleLogicalRange({
              from: INTRADAY_FULL_RANGE.from as any,
              to: INTRADAY_FULL_RANGE.to as any,
            });
          } catch { /**/ }
        }
        // 布局稳定后重新提交 VWAP，修复首次渲染黄线不显示
        try {
          if (vwapRef.current && vwapDataRef.current.length > 0) {
            vwapRef.current.setData(vwapDataRef.current);
          }
        } catch { /**/ }
      }, 150);
      return () => clearTimeout(timeoutId);
    } else {
      // 非分时：显示最近 60 根 K 线（仅首次）
      const total = validBars.length;
      const from = Math.max(0, total - 60);
      const timeoutId = setTimeout(() => {
        if (!chartRef.current) return;
        if (shouldLockView) {
          viewLockedByPeriodRef.current[selectedPeriod] = true;
          try {
            chart.applyOptions({
              timeScale: { fixLeftEdge: false, fixRightEdge: true },
            });
            chart.timeScale().setVisibleLogicalRange({ from: from as any, to: (total + 2) as any });
          } catch { /**/ }
        }
      }, 60);
      return () => clearTimeout(timeoutId);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- t0Result 信号随K线数据刷新重绘，避免信号高频更新时整图重建
  }, [activePData, strategy, selectedPeriod, dark, alertLines, stockCode, stockName, chip, showTaoT, costPrice, upColor, downColor, isPredictionMode, isT0Enabled]);

  // 实时更新最后一个K线
  useEffect(() => {
    if (isPredictionMode) return;
    if (!quote || !activePData || activePData.bars.length === 0) return;
    const lastBar = activePData.bars[activePData.bars.length - 1];
    
    // 如果日期匹配（如果是日K，日期匹配；如果是分钟，我们简单将当前价格合并到最后一个bar。严格来说分钟需匹配时间，这里先做粗略覆盖，保证视觉上跳动）
    if (selectedPeriod === 'day' && quote.updatedAt && !lastBar.date.startsWith(quote.updatedAt.split('T')[0])) return;

    const newClose = quote.price ?? lastBar.close ?? 0;
    const newHigh = Math.max(lastBar.high || newClose, newClose);
    const newLow = Math.min(lastBar.low || newClose, newClose);

    // 分时重建前记录视图右边界，重建后恢复（防止新分钟到来时窗口右移导致"忽然跳动"）
    const intradayPreTo = selectedPeriod === '1min'
      ? chartRef.current?.timeScale().getVisibleLogicalRange()?.to ?? null
      : null;

    try {
      const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
      if (selectedPeriod === '1min' && candleRef.current) {
        // 分时带全天空白尾部：update() 只能修改末尾数据点，真实K线不再是末尾，
        // 改为整体重建数据（真实分钟 + 尾部空白槽），视图不受影响
        const minuteBars = activePData.bars.filter((b) => b.close != null);
        candleRef.current.setData(padIntradayTail(minuteBars.map((b, i) => ({
          time: toChartTime(b.date, true),
          value: i === minuteBars.length - 1 ? newClose : b.close!,
        }))));
      } else if (candleRef.current) {
        candleRef.current.update({ time: toChartTime(lastBar.date, isMinute), open: lastBar.open!, high: newHigh, low: newLow, close: newClose });
      }
      
      // 更新成交量
      if (volSeriesRef.current && quote.volume != null) {
        const isUp = newClose >= lastBar.open!;
        if (selectedPeriod === '1min') {
          const volBars = activePData.bars.filter((b) => b.volume != null && b.open != null && b.close != null);
          volSeriesRef.current.setData(padIntradayTail(volBars.map((b, i) => {
            const isLast = i === volBars.length - 1;
            const close = isLast ? newClose : b.close!;
            return {
              time: toChartTime(b.date, true),
              value: isLast ? Math.max(b.volume || 0, quote.volume || 0) : b.volume!,
              color: (close >= b.open!) ? `${upColor}b0` : `${downColor}b0`,
            };
          })));
        } else {
          volSeriesRef.current.update({
            time: toChartTime(lastBar.date, isMinute),
            value: Math.max(lastBar.volume || 0, quote.volume),
            color: isUp ? `${upColor}b0` : `${downColor}b0`,
          });
        }
      }
      // 分时整体重建后恢复重建前的可见范围（用户缩放/拖动过的视图同样保留）
      if (selectedPeriod === '1min' && chartRef.current) {
        restoreIntradayView(chartRef.current.timeScale(), intradayPreTo);
      }
    } catch {/**/}
  }, [quote, activePData, selectedPeriod, upColor, downColor, isPredictionMode]);

  // 筹码分布直方图：订阅主图右侧价格轴可见范围变化，让筹码峰随缩放/平移跟随价格对齐
  useEffect(() => {
    const chart = chartRef.current;
    const isNonMinute = selectedPeriod === 'day' || selectedPeriod === 'week' || selectedPeriod === 'month';
    const hasDist = Boolean(chip?.distribution?.length);
    if (!chart || isPredictionMode || !isNonMinute || !hasDist) {
      setChipPriceRange(null);
      return;
    }
    let alive = true;
    const read = () => {
      if (!alive || !chartRef.current) return;
      try {
        const range = chartRef.current.priceScale('right').getVisibleRange();
        if (range && typeof range.from === 'number' && typeof range.to === 'number') {
          setChipPriceRange({ min: range.from, max: range.to });
        }
      } catch { /* 图表尚未稳定时忽略，等下一事件 */ }
    };
    read();
    // v5 价格轴无可见范围订阅接口，改用时间轴可见逻辑范围变化作为缩放/平移信号，再回读价格轴可见范围
    const timeScale = chart.timeScale();
    try {
      timeScale.subscribeVisibleLogicalRangeChange(read);
    } catch { /* 图表尚未就绪 */ }
    return () => {
      alive = false;
      try { timeScale.unsubscribeVisibleLogicalRangeChange(read); } catch { /* 图表已销毁 */ }
    };
  }, [chip, selectedPeriod, isPredictionMode]);

  // 筹码分布直方图 bar 集合：把价格→占比映射到主图右侧 overlay 的横向柱
  // （价格低于均成本=获利盘绿、高于=套牢盘红，随可见价格范围对齐）
  const chipHistBars = useMemo(() => {
    const dist = chip?.distribution;
    if (!dist || dist.length === 0 || !chipPriceRange) return null;
    const { min, max } = chipPriceRange;
    const span = Math.max(max - min, 1e-6);
    const pts = [...dist].sort((a, b) => a.price - b.price);
    const maxRatio = Math.max(...pts.map((p) => p.ratio || 0));
    const avg = chip?.avgCost;
    return pts.map((p, i) => {
      const hiRef = i + 1 < pts.length
        ? pts[i + 1].price
        : (i > 0 ? p.price + (p.price - pts[i - 1].price) : p.price + span * 0.02);
      const heightPct = Math.max(0.5, ((hiRef - p.price) / span) * 100);
      const yPct = ((p.price - min) / span) * 100;
      const widthPct = Math.max(4, ((p.ratio || 0) / maxRatio) * 100);
      const isProfit = avg != null && p.price < avg;
      return {
        key: i,
        price: p.price,
        yPct,
        heightPct,
        widthPct,
        color: isProfit ? 'rgba(16,185,129,0.6)' : 'rgba(239,68,68,0.6)',
      };
    });
  }, [chip, chipPriceRange]);

  // 成交量副图渲染（多周期模式）
  useEffect(() => {
    if (isPredictionMode) return;
    if (!volContainerRef.current || !showVolume) return;
    
    const existingChart = volChartRef.current;
    if (existingChart) { try { existingChart.remove(); } catch {/**/} volChartRef.current = null; }
    if (volSeriesRef.current) volSeriesRef.current = null;
    if (!activePData || activePData.bars.length === 0) return;

    const textColor = dark ? palette('slate-07') : palette('blue-22');
    const gridColor = dark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
    const vc = createChart(volContainerRef.current, {
      layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor, fontSize: 10, attributionLogo: false },
      grid: { vertLines: { color: 'transparent' }, horzLines: { color: gridColor } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: gridColor, scaleMargins: { top: 0.1, bottom: 0 } },
      timeScale: {
        borderColor: gridColor, timeVisible: true, secondsVisible: false, rightOffset: 0,
        fixLeftEdge: selectedPeriod === '1min',
        fixRightEdge: selectedPeriod !== '1min',
      },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: { time: true, price: true } },
      width: volContainerRef.current.clientWidth,
      height: 80,
    });
    volChartRef.current = vc;

    const volBars = activePData.bars.filter((b) => b.volume != null && b.open != null && b.close != null);
    const volSeries = vc.addSeries(HistogramSeries, { priceFormat: { type: 'volume' }, color: palette('cyan-11') });
    volSeriesRef.current = volSeries;
    const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
    const volData = volBars.map((b) => ({
      time: toChartTime(b.date, isMinute),
      value: b.volume!,
      color: (b.close! >= b.open!) ? `${upColor}b0` : `${downColor}b0`,
    }));
    volSeries.setData(selectedPeriod === '1min' ? padIntradayTail(volData) : volData);

    // 同步主图时间轴
    let unsubscribeMainRange: (() => void) | null = null;
    if (chartRef.current) {
      const mainTimeScale = chartRef.current.timeScale();
      const range = mainTimeScale.getVisibleLogicalRange();
      if (range) try { vc.timeScale().setVisibleLogicalRange(range); } catch {/**/}
      const syncRange = (r: any) => { if (r) try { vc.timeScale().setVisibleLogicalRange(r); } catch {/**/} };
      mainTimeScale.subscribeVisibleLogicalRangeChange(syncRange);
      // 本 effect 会随 activePData/主题色/周期反复重跑，但主图不一定重建；
      // 不取消订阅就会在仍存活的主图上不断叠加「指向已销毁成交量图」的回调，
      // 下一次联动时打到已 dispose 的 canvas 上（控制台 "Object is disposed"）。
      unsubscribeMainRange = () => {
        try { mainTimeScale.unsubscribeVisibleLogicalRangeChange(syncRange); } catch {/**/}
      };
    }

    const obs = new ResizeObserver((entries) => {
      const w = Math.floor(entries[0]?.contentRect.width ?? 0);
      if (w > 0) try { vc.applyOptions({ width: w }); } catch {/**/}
    });
    obs.observe(volContainerRef.current);
    return () => {
      obs.disconnect();
      unsubscribeMainRange?.();
      try { vc.remove(); } catch {/**/}
      volChartRef.current = null;
    };
  }, [activePData, showVolume, selectedPeriod, dark, upColor, downColor, isPredictionMode]);

  // ═══════════ 预测模式渲染引擎（KLineChart 合并迁移，与多周期模式共享容器） ═══════════

  // 预测模式派生量（与多周期模式互斥）
  const predHistData = historicalData ?? [];
  // 预测数据未到达时，按 predLen 在右侧预留「未来 N 根」槽位，
  // 保证打开页面右边界即扩展到「当天 + N 天」，而不是停在当天。
  const pendingFutureSlots = predictedData.length > 0
    ? 0
    : Math.max(0, Math.trunc(Number(predLen) || 0));
  const predHasVolume = showVolume && (
    predHistData.some((d) => d.volume != null && d.volume > 0) ||
    predictedData.some((d) => d.volume != null && d.volume > 0)
  );
  const predColors = cnColorMode ? CN_COLORS : INTL_COLORS;
  const predTextUpColor = cnColorMode ? palette('red-07') : palette('cyan-11');
  const predTextDownColor = cnColorMode ? palette('cyan-01') : palette('red-13');
  const predChartTheme = dark ? DARK_CHART : LIGHT_CHART;
  const predPanesCount = (predHasVolume ? 1 : 0) + (showMACD ? 1 : 0) + (showRSI ? 1 : 0) + (showKDJ ? 1 : 0);
  // 高度充足时，副图占比调小至 15%，大幅放大 K 线主图
  const predPaneRatio = height >= 500 ? 0.15 : 0.20;
  const predMainRatio = Math.max(0.35, 1 - predPanesCount * predPaneRatio);
  const predMainHeight = Math.round(height * predMainRatio);
  const predPaneHeight = Math.round((height - predMainHeight) / Math.max(1, predPanesCount));
  const predVolumeHeight = predHasVolume ? predPaneHeight : 0;
  const predMacdHeight = showMACD ? predPaneHeight : 0;
  const predRsiHeight = showRSI ? predPaneHeight : 0;
  const predKdjHeight = showKDJ ? predPaneHeight : 0;

  // 1. 预测模式主副作用：仅在挂载、高度、主题及展示开关变化时重建图表，不监听K线数据跳动
  useEffect(() => {
    if (!isPredictionMode || !mainRef.current) return;

    let isDisposed = false;
    const timeouts: ReturnType<typeof setTimeout>[] = [];
    const pushTimeout = (fn: () => void, ms: number) => {
      timeouts.push(setTimeout(() => { if (!isDisposed) fn(); }, ms));
    };

    const colors = predColors;
    const chartTheme = predChartTheme;
    const histData = predHistData;
    const hasVolume = predHasVolume;

    // 显示骨架屏，图表准备好后移除
    setPredReady(false);

    // ── 主图 ───────────────────────────────────────────────────────────
    const chart = createChart(mainRef.current, {
      width:  mainRef.current.clientWidth,
      height: predMainHeight,
      layout: {
        background: { type: ColorType.Solid, color: chartTheme.bg },
        textColor:  chartTheme.text,
        fontSize:   11,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: chartTheme.grid },
        horzLines: { color: chartTheme.grid },
      },
      rightPriceScale: {
        borderColor: chartTheme.border,
        scaleMargins: { top: 0.1, bottom: 0.1 },
      },
      leftPriceScale: {
        visible: true,
        borderColor: chartTheme.border,
        scaleMargins: { top: 0.1, bottom: 0.1 },
      },
      timeScale: {
        borderColor: chartTheme.border,
        timeVisible: true,
        secondsVisible: false,
        // 预测未到达时预留 N 根未来槽位；到达后归零并恢复右边缘吸附
        rightOffset: selectedPeriod === '1min' ? 0 : pendingFutureSlots,
        fixLeftEdge: selectedPeriod === '1min',
        fixRightEdge: selectedPeriod !== '1min' && pendingFutureSlots === 0,
        shiftVisibleRangeOnNewBar: true,
      },
      crosshair: {
        mode: 1,
        vertLine: {
          width: 1, color: chartTheme.crosshair, style: LineStyle.Dashed,
          labelBackgroundColor: chartTheme.border,
        },
        horzLine: {
          width: 1, color: chartTheme.crosshair, style: LineStyle.Dashed,
          labelBackgroundColor: chartTheme.border,
        },
      },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: { time: true, price: true } },
    });
    predMainChartRef.current = chart;

    // 历史 K 线
    let histSeries: any;

    // 绑定 dummy 线到 leftPriceScale 以在左侧绘制价格标尺（匹配右侧绝对价格标尺）
    const dummyLeftSeries = chart.addSeries(LineSeries, {
      priceScaleId: 'left',
      color: 'transparent',
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    predLeftDummySeriesRef.current = dummyLeftSeries;

    if (selectedPeriod === '1min') {
      histSeries = chart.addSeries(AreaSeries, {
        lineColor: palette('blue-18'),
        topColor: 'rgba(33, 150, 243, 0.4)',
        bottomColor: 'rgba(33, 150, 243, 0.0)',
        lineWidth: 2,
        priceLineVisible: true,
      });
      predHistSeriesRef.current = histSeries;

      // 均价线 (VWAP)：无论当前是否已有数据都先创建 Series，
      // 修复"直接切分时无均线、从5分/15分切回分时才显示"的首帧竞态
      const vwapSeries = chart.addSeries(LineSeries, {
        color: dark ? palette('amber-02') : palette('orange-03'),
        lineWidth: 2,
        lineStyle: 1,
        priceLineVisible: false,
        lastValueVisible: true,
        title: '均价',
      });
      predVwapSeriesRef.current = vwapSeries;

      const { areaData, vwapData } = buildIntradaySeriesData(histData);
      if (areaData.length > 0) {
        histSeries.setData(areaData as any);
        dummyLeftSeries.setData(areaData as any);
      }
      if (vwapData.length > 0) {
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
      predHistSeriesRef.current = histSeries;

      if (histData.length > 0) {
        histSeries.setData(histData as any);
        const leftPriceData = [...histData, ...predictedData]
          .filter((d: any) => d.time != null)
          .map((d: any) => (d.close != null ? { time: d.time, value: d.close } : { time: d.time }));
        dummyLeftSeries.setData(leftPriceData as any);

        // 五大规则信号标记
        const markers = buildMa5Markers(histData, (date) => date as any);
        applySeriesMarkers(predMarkersRef, histSeries, markers);
      }
    }

    // 预测 K 线（同花顺高级半透明风格）
    let predSeries: any = null;
    if (predictedData.length > 0 && showPrediction !== false) {
      predSeries = chart.addSeries(CandlestickSeries, {
        upColor:       'rgba(239,83,80,0.5)',
        downColor:     'rgba(38,166,154,0.5)',
        borderVisible: false,
        wickUpColor:   colors.predUp,
        wickDownColor: colors.predDown,
      });
      predSeriesRef.current = predSeries;
      predSeries.setData(predictedData as any);

      // 绘制预测置信区间漏斗 (Confidence Interval Funnel)
      if (showFunnel !== false) {
        const { upper, lower, upper95, lower95 } = buildFunnelData(predictedData);

        if (upper95.length > 0) {
          const s = chart.addSeries(LineSeries, {
            color: dark ? 'rgba(255, 255, 255, 0.18)' : 'rgba(0, 0, 0, 0.18)',
            lineWidth: 1, lineStyle: 2,
            crosshairMarkerVisible: false, priceLineVisible: false, lastValueVisible: false,
          });
          funnelUpper95Ref.current = s;
          s.setData(upper95);
        }
        if (lower95.length > 0) {
          const s = chart.addSeries(LineSeries, {
            color: dark ? 'rgba(255, 255, 255, 0.18)' : 'rgba(0, 0, 0, 0.18)',
            lineWidth: 1, lineStyle: 2,
            crosshairMarkerVisible: false, priceLineVisible: false, lastValueVisible: false,
          });
          funnelLower95Ref.current = s;
          s.setData(lower95);
        }
        if (upper.length > 0) {
          const s = chart.addSeries(LineSeries, {
            color: dark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
            lineWidth: 1, lineStyle: 2,
            crosshairMarkerVisible: false, priceLineVisible: false, lastValueVisible: false,
          });
          funnelUpperRef.current = s;
          s.setData(upper);
        }
        if (lower.length > 0) {
          const s = chart.addSeries(LineSeries, {
            color: dark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
            lineWidth: 1, lineStyle: 2,
            crosshairMarkerVisible: false, priceLineVisible: false, lastValueVisible: false,
          });
          funnelLowerRef.current = s;
          s.setData(lower);
        }
      }

      // 同花顺风格：预测区域背景高亮色块（可靠期限前/后两段，越界更淡）
      if (histData.length > 0 && selectedPeriod === 'day') {
        const lastHist = histData[histData.length - 1];
        const lastPredClose = Number(predictedData[predictedData.length - 1]?.close);
        const predChange = Number.isFinite(lastPredClose) ? lastPredClose - lastHist.close : 0;
        const isUp = predChange >= 0;
        const bgColor = isUp
          ? (dark ? 'rgba(239, 83, 80, 0.08)' : 'rgba(239, 83, 80, 0.06)')
          : (dark ? 'rgba(38, 166, 154, 0.08)' : 'rgba(38, 166, 154, 0.06)');

        const bgSeries = chart.addSeries(HistogramSeries, {
          priceScaleId: 'left',
          color: bgColor,
          priceLineVisible: false,
          lastValueVisible: false,
        });
        predBgSeriesRef.current = bgSeries;
        chart.priceScale('left').applyOptions({
          scaleMargins: { top: 0, bottom: 0 },
        });

        const { reliableCount } = buildFunnelData(predictedData);
        const reliableBars = predictedData.slice(0, reliableCount);
        const uncertainBars = predictedData.slice(reliableCount);
        if (reliableBars.length > 0) {
          bgSeries.setData(
            reliableBars.map((d: any) => ({ time: d.time, value: 100 })) as any,
          );
        }

        if (uncertainBars.length > 0) {
          const bgUncertain = chart.addSeries(HistogramSeries, {
            priceScaleId: 'left',
            color: dark ? 'rgba(128, 128, 128, 0.04)' : 'rgba(128, 128, 128, 0.03)',
            priceLineVisible: false,
            lastValueVisible: false,
          });
          predBgUncertainSeriesRef.current = bgUncertain;
          bgUncertain.setData(
            uncertainBars.map((d: any) => ({ time: d.time, value: 100 })) as any,
          );
        }
      }

      // 同花顺风格：量化平行基准线
      if (histData.length > 0) {
        const lastHist = histData[histData.length - 1];
        const basePrice = lastHist.close;
        const baselineSeries = chart.addSeries(LineSeries, {
          color: dark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
          lineWidth: 1, lineStyle: 2,
          crosshairMarkerVisible: false, priceLineVisible: false, lastValueVisible: false,
        });
        predBaselineSeriesRef.current = baselineSeries;
        baselineSeries.setData([
          { time: lastHist.time, value: basePrice },
          ...predictedData.map((d) => ({ time: d.time, value: basePrice })),
        ] as any);
      }
    } else if (pendingFutureSlots === 0) {
      // 无预留槽位时才退化为自适应；有预留槽位交由下方初始范围接管，
      // 避免先贴住当天再跳一次造成闪烁。
      // 日K关闭预测图层后同样保持「最近 60 根」常规视图，避免一次铺满全部历史导致K线过密。
      if (selectedPeriod === 'day' && histData.length > 0) {
        chart.timeScale().setVisibleLogicalRange(
          getPredictionDefaultVisibleRange(
            histData.length,
            0,
            PREDICTION_DAILY_VISIBLE_HISTORY_BARS,
          ) as any,
        );
      } else {
        chart.timeScale().fitContent();
      }
    }

    // ── 初始可视范围 ─────────────────────────────────────────────────────
    if (selectedPeriod === '1min') {
      // 分时：空白尾部铺满全天，视图锁定 09:30-15:00（每周期首次渲染执行一次）
      const lockIntradayView = () => {
        try {
          chart.timeScale().setVisibleLogicalRange({
            from: INTRADAY_FULL_RANGE.from as any,
            to: INTRADAY_FULL_RANGE.to as any,
          });
        } catch { /* ignore */ }
      };
      lockIntradayView();
      pushTimeout(lockIntradayView, 50);
    } else if ((predictedData.length > 0 || pendingFutureSlots > 0) && showPrediction !== false && histData.length > 0) {
      const initialRange = getPredictionDefaultVisibleRange(
        histData.length,
        predictedData.length + pendingFutureSlots,
        selectedPeriod === 'day' ? PREDICTION_DAILY_VISIBLE_HISTORY_BARS : undefined,
      );
      const setInitialZoom = () => {
        chart.timeScale().setVisibleLogicalRange(initialRange as any);
      };
      setInitialZoom();
      pushTimeout(setInitialZoom, 50);
    }

    // 跟踪坐标点以渲染预测区背景 Overlay
    if (selectedPeriod !== '1min') {
      const updateOverlay = () => {
        if (isDisposed) return;
        const rect = getPredictionOverlayRect(chart.timeScale(), predictedDataRef.current);
        if (rect) {
          setPredOverlay({ ...rect, visible: true });
        } else {
          setPredOverlay(prev => ({ ...prev, visible: false }));
        }
      };

      predOverlayUpdateRef.current = updateOverlay;
      const timeScale = chart.timeScale();
      timeScale.subscribeVisibleLogicalRangeChange(updateOverlay);
      timeScale.subscribeVisibleTimeRangeChange(updateOverlay);
      timeScale.subscribeSizeChange(updateOverlay);
      updateOverlay();
      pushTimeout(updateOverlay, 50);
      pushTimeout(updateOverlay, 200);
    }

    // ── MA / BOLL 均线叠加 (贯穿历史与未来) ──────────────────────────────────
    const fullData = [
      ...histData,
      ...predictedData.filter((d: any) => Number.isFinite(Number(d.close))),
    ];
    const maSeriesMap: Record<number, any> = {};

    if (showMA && fullData.length > 0 && !showBOLL && selectedPeriod !== '1min') {
      MA_CONFIG.forEach(({ period, color }) => {
        if (fullData.length < period) return;
        const maData = calcMA(fullData, period);
        if (maData.length === 0) return;
        const maSeries = chart.addSeries(LineSeries, {
          color,
          lineWidth:              period === 5 ? 2 : 1, // MA5加粗
          lineStyle:              period === 5
            ? LineStyle.Solid
            : period === 10
              ? LineStyle.Dashed
              : LineStyle.Dotted,
          priceLineVisible:       false,
          lastValueVisible:       false,
          crosshairMarkerVisible: false,
        });
        maSeries.setData(maData);
        maSeriesMap[period] = maSeries;
      });
      predMaSeriesMapRef.current = maSeriesMap;
    } else if (showBOLL && fullData.length > 0 && selectedPeriod !== '1min') {
      const bollData = calcBOLL(fullData, 20);
      const bollMid = chart.addSeries(LineSeries, { color: palette('orange-05'), lineWidth: 1, crosshairMarkerVisible: false });
      bollMid.setData(bollData.mid);
      predBollMidRef.current = bollMid;

      const bollUp = chart.addSeries(LineSeries, { color: palette('cyan-05'), lineWidth: 1, crosshairMarkerVisible: false });
      bollUp.setData(bollData.up);
      predBollUpRef.current = bollUp;

      const bollDown = chart.addSeries(LineSeries, { color: palette('violet-04'), lineWidth: 1, crosshairMarkerVisible: false });
      bollDown.setData(bollData.down);
      predBollDownRef.current = bollDown;
    }

    // ── 成交量副图 ───────────────────────────────────────────────────
    let volumeChart: IChartApi | null = null;

    if (hasVolume && volumeRef.current) {
      volumeChart = createChart(volumeRef.current, {
        width:  volumeRef.current.clientWidth,
        height: predVolumeHeight,
        layout: {
          background: { type: ColorType.Solid, color: chartTheme.bg },
          textColor:  chartTheme.text,
          fontSize:   11,
          attributionLogo: false,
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
          fixLeftEdge:    selectedPeriod === '1min',
          fixRightEdge:   selectedPeriod !== '1min',
          rightOffset:    0,
          shiftVisibleRangeOnNewBar: true,
        },
        crosshair: { mode: 1 },
        handleScroll: { vertTouchDrag: false },
        handleScale:  false,
      });
      predVolChartRef.current = volumeChart;

      // 历史成交量：颜色跟随 K 线
      const histVol = volumeChart.addSeries(HistogramSeries, {
        priceFormat: { type: 'volume' },
        color:       colors.up + '99',
      });
      predVolSeriesRef.current = histVol;
      const histVolData = buildVolumeData(histData, colors.up, colors.down);
      if (histVolData.length) histVol.setData((selectedPeriod === '1min' ? padIntradayTail(histVolData) : histVolData) as any);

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

      const hcV = histData.length;
      const pcV = predictedData.length;
      const volFrom = Math.max(0, hcV - 30);
      const volTo   = hcV + pcV + 1;
      const applyVolZoom = () => {
        try { volumeChart?.timeScale().setVisibleLogicalRange({ from: volFrom, to: volTo }); }
        catch { /* ignore */ }
      };
      // 分时视图由主图锁 {-0.5, 240.5} 统一铺满全天，副图不再单独缩放
      if (selectedPeriod !== '1min') {
        applyVolZoom();
        pushTimeout(applyVolZoom, 60);
      }
    }

    // ── MACD 副图 ───────────────────────────────────────────────────
    let macdChart: IChartApi | null = null;
    if (showMACD && macdRef.current && histData.length > 0) {
      macdChart = createChart(macdRef.current, {
        width: macdRef.current.clientWidth,
        height: predMacdHeight,
        layout: { background: { type: ColorType.Solid, color: chartTheme.bg }, textColor: chartTheme.text, fontSize: 11, attributionLogo: false },
        grid: { vertLines: { color: chartTheme.grid }, horzLines: { color: chartTheme.grid } },
        rightPriceScale: { borderColor: chartTheme.border },
        timeScale: {
          borderColor: chartTheme.border,
          timeVisible: !showRSI,
          secondsVisible: false,
          fixLeftEdge: selectedPeriod === '1min',
          fixRightEdge: selectedPeriod !== '1min',
          rightOffset: 0,
          shiftVisibleRangeOnNewBar: true,
        },
        crosshair: { mode: 1 },
        handleScroll: { vertTouchDrag: false },
        handleScale: false,
      });
      predMacdChartRef.current = macdChart;
      const macdData = calcMACD(histData);
      const padMacd = (arr: any[]) => (selectedPeriod === '1min' ? padIntradayTail(arr) : arr);

      const difSeries = macdChart.addSeries(LineSeries, { color: palette('orange-05'), lineWidth: 1, crosshairMarkerVisible: false });
      difSeries.setData(padMacd(macdData.dif));
      predMacdDifRef.current = difSeries;

      const deaSeries = macdChart.addSeries(LineSeries, { color: palette('cyan-05'), lineWidth: 1, crosshairMarkerVisible: false });
      deaSeries.setData(padMacd(macdData.dea));
      predMacdDeaRef.current = deaSeries;

      const histSeriesForMacd = macdChart.addSeries(HistogramSeries, { color: palette('cyan-11') });
      histSeriesForMacd.setData(padMacd(macdData.macd) as HistogramData[]);
      predMacdHistRef.current = histSeriesForMacd;

      const hcM = histData.length;
      const applyMacdZoom = () => {
        try {
          macdChart?.timeScale().setVisibleLogicalRange({
            from: Math.max(0, hcM - 30),
            to: hcM + 1,
          });
        }
        catch { /* ignore */ }
      };
      // 分时视图由主图锁 {-0.5, 240.5} 统一铺满全天，副图不再单独缩放
      if (selectedPeriod !== '1min') {
        applyMacdZoom();
        pushTimeout(applyMacdZoom, 60);
      }
    }

    // ── RSI 副图 ───────────────────────────────────────────────────
    let rsiChart: IChartApi | null = null;
    if (showRSI && rsiRef.current && histData.length > 0) {
      rsiChart = createChart(rsiRef.current, {
        width: rsiRef.current.clientWidth,
        height: predRsiHeight,
        layout: { background: { type: ColorType.Solid, color: chartTheme.bg }, textColor: chartTheme.text, fontSize: 11, attributionLogo: false },
        grid: { vertLines: { color: chartTheme.grid }, horzLines: { color: chartTheme.grid } },
        rightPriceScale: { borderColor: chartTheme.border },
        timeScale: {
          borderColor: chartTheme.border,
          timeVisible: true,
          secondsVisible: false,
          fixLeftEdge: selectedPeriod === '1min',
          fixRightEdge: selectedPeriod !== '1min',
          rightOffset: 0,
          shiftVisibleRangeOnNewBar: true,
        },
        crosshair: { mode: 1 },
        handleScroll: { vertTouchDrag: false },
        handleScale: false,
      });
      predRsiChartRef.current = rsiChart;

      const rsi6Data = calcRSI(histData, 6);
      const rsi12Data = calcRSI(histData, 12);
      const rsi24Data = calcRSI(histData, 24);
      const padRsi = (arr: any[]) => (selectedPeriod === '1min' ? padIntradayTail(arr) : arr);
      const s6 = rsiChart.addSeries(LineSeries, { color: palette('orange-05'), lineWidth: 1, crosshairMarkerVisible: false });
      s6.setData(padRsi(rsi6Data));
      predRsi6Ref.current = s6;

      const s12 = rsiChart.addSeries(LineSeries, { color: palette('cyan-05'), lineWidth: 1, crosshairMarkerVisible: false });
      s12.setData(padRsi(rsi12Data));
      predRsi12Ref.current = s12;

      const s24 = rsiChart.addSeries(LineSeries, { color: palette('violet-04'), lineWidth: 1, crosshairMarkerVisible: false });
      s24.setData(padRsi(rsi24Data));
      predRsi24Ref.current = s24;

      const hcR = histData.length;
      const applyRsiZoom = () => {
        try {
          rsiChart?.timeScale().setVisibleLogicalRange({
            from: Math.max(0, hcR - 30),
            to: hcR + 1,
          });
        }
        catch { /* ignore */ }
      };
      // 分时视图由主图锁 {-0.5, 240.5} 统一铺满全天，副图不再单独缩放
      if (selectedPeriod !== '1min') {
        applyRsiZoom();
        pushTimeout(applyRsiZoom, 60);
      }
    }

    // ── KDJ 副图 ───────────────────────────────────────────────────
    let kdjChart: IChartApi | null = null;
    if (showKDJ && kdjRef.current && histData.length > 0) {
      kdjChart = createChart(kdjRef.current, {
        width: kdjRef.current.clientWidth,
        height: predKdjHeight,
        layout: { background: { type: ColorType.Solid, color: chartTheme.bg }, textColor: chartTheme.text, fontSize: 11, attributionLogo: false },
        grid: { vertLines: { color: chartTheme.grid }, horzLines: { color: chartTheme.grid } },
        rightPriceScale: { borderColor: chartTheme.border },
        timeScale: {
          borderColor: chartTheme.border,
          timeVisible: true,
          secondsVisible: false,
          fixLeftEdge: selectedPeriod === '1min',
          fixRightEdge: selectedPeriod !== '1min',
          rightOffset: 0,
          shiftVisibleRangeOnNewBar: true,
        },
        crosshair: { mode: 1 },
        handleScroll: { vertTouchDrag: false },
        handleScale: false,
      });
      predKdjChartRef.current = kdjChart;

      const kdjData = calcKDJ(histData);
      const padKdj = (arr: any[]) => (selectedPeriod === '1min' ? padIntradayTail(arr) : arr);
      const kSeries = kdjChart.addSeries(LineSeries, { color: palette('orange-05'), lineWidth: 1, crosshairMarkerVisible: false });
      kSeries.setData(padKdj(kdjData.k));
      predKdjKRef.current = kSeries;

      const dSeries = kdjChart.addSeries(LineSeries, { color: palette('cyan-05'), lineWidth: 1, crosshairMarkerVisible: false });
      dSeries.setData(padKdj(kdjData.d));
      predKdjDRef.current = dSeries;

      const jSeries = kdjChart.addSeries(LineSeries, { color: palette('violet-04'), lineWidth: 1, crosshairMarkerVisible: false });
      jSeries.setData(padKdj(kdjData.j));
      predKdjJRef.current = jSeries;

      const hcK = histData.length;
      const applyKdjZoom = () => {
        try {
          kdjChart?.timeScale().setVisibleLogicalRange({
            from: Math.max(0, hcK - 30),
            to: hcK + 1,
          });
        }
        catch { /* ignore */ }
      };
      // 分时视图由主图锁 {-0.5, 240.5} 统一铺满全天，副图不再单独缩放
      if (selectedPeriod !== '1min') {
        applyKdjZoom();
        pushTimeout(applyKdjZoom, 60);
      }
    }

    // ── 全图十字光标同步 + 右边界钳制 ─────────────────────────────────
    const allCharts = [chart, volumeChart, macdChart, rsiChart, kdjChart].filter(Boolean) as IChartApi[];
    // 分时全天范围即右边界（240.5），其余周期按「历史 + 实际预测 + 预留槽位」钳制（+1 breathing room）
    const hardRight = selectedPeriod === '1min'
      ? INTRADAY_FULL_RANGE.to
      : histData.length + predictedData.length + pendingFutureSlots - 1 + 1;
    hardRightRef.current = hardRight;
    let isSyncing = false;

    allCharts.forEach((c) => {
      c.timeScale().subscribeVisibleLogicalRangeChange((range) => {
        if (isDisposed || !range || isSyncing) return;
        isSyncing = true;

        const span = range.to - range.from;
        let newTo = Math.min(range.to, hardRightRef.current);
        let newFrom = newTo - span;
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
        setPredHoveredBar(null);
        return;
      }

      // 提取 K 线 OHLC 和 Volume
      const timeStr = typeof param.time === 'object'
        ? `${param.time.year}-${String(param.time.month).padStart(2, '0')}-${String(param.time.day).padStart(2, '0')}`
        : String(param.time);
      const allData = [...histData, ...predictedData];
      const barIdx = allData.findIndex((d: any) => String(d.time) === timeStr);

      if (barIdx >= 0) {
        const bar = allData[barIdx];
        const closePrice = Number(bar?.close);
        if (bar && Number.isFinite(closePrice)) {
          const prevBar = barIdx > 0 ? allData[barIdx - 1] : null;
          const refPrice = prevBar && Number.isFinite(Number(prevBar.close))
            ? Number(prevBar.close)
            : Number(bar.open);
          const changePct = refPrice > 0 ? ((closePrice - refPrice) / refPrice) * 100 : 0;

          setPredHoveredBar({
            time: barDisplayKey(bar as any),
            open: Number(bar.open),
            high: Number(bar.high),
            low: Number(bar.low),
            close: closePrice,
            volume: bar.volume,
            changePct,
            isUp: closePrice >= refPrice,
            isPrediction: barIdx >= histData.length,
          });
        } else {
          setPredHoveredBar(null);
        }
      } else {
        setPredHoveredBar(null);
      }
    };
    chart.subscribeCrosshairMove(crosshairHandler);

    // 图表准备完成，移除骨架屏
    requestAnimationFrame(() => { if (!isDisposed) setPredReady(true); });

    return () => {
      isDisposed = true;
      timeouts.forEach(clearTimeout);
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      resizeObserver?.disconnect();
      // 先摘掉标记 primitive，再销毁图表：避免残留视图在 paint 阶段访问已销毁的 canvas
      detachSeriesMarkers(predMarkersRef);
      try { chart.unsubscribeCrosshairMove(crosshairHandler); } catch { /* ignore */ }
      try { chart.remove(); } catch { /* ignore */ }
      try { volumeChart?.remove(); } catch { /* ignore */ }
      try { macdChart?.remove(); } catch { /* ignore */ }
      try { rsiChart?.remove(); } catch { /* ignore */ }
      try { kdjChart?.remove(); } catch { /* ignore */ }

      // 卸载时彻底重置 Refs，防止内存泄露
      predMainChartRef.current = null;
      predMacdChartRef.current = null;
      predRsiChartRef.current = null;
      predKdjChartRef.current = null;
      predVolChartRef.current = null;
      predHistSeriesRef.current = null;
      predSeriesRef.current = null;
      predVwapSeriesRef.current = null;
      predVolSeriesRef.current = null;
      predMaSeriesMapRef.current = {};
      funnelUpperRef.current = null;
      funnelLowerRef.current = null;
      funnelUpper95Ref.current = null;
      funnelLower95Ref.current = null;
      predBgSeriesRef.current = null;
      predBgUncertainSeriesRef.current = null;
      predBaselineSeriesRef.current = null;
      predBollMidRef.current = null;
      predBollUpRef.current = null;
      predBollDownRef.current = null;
      predMacdDifRef.current = null;
      predMacdDeaRef.current = null;
      predMacdHistRef.current = null;
      predRsi6Ref.current = null;
      predRsi12Ref.current = null;
      predRsi24Ref.current = null;
      predKdjKRef.current = null;
      predKdjDRef.current = null;
      predKdjJRef.current = null;
      predLeftDummySeriesRef.current = null;
      predOverlayUpdateRef.current = null;
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [height, cnColorMode, showMA, showVolume, showMACD, showRSI, showKDJ, showBOLL, showCrosshairSync, showFunnel, showPrediction, showTaoTProp, dark, selectedPeriod, isPredictionMode]);

  // 2. 预测模式数据更新副作用：仅响应行情与预测注入，不重建 Canvas，确保缩放、十字光标高可用
  useEffect(() => {
    if (!isPredictionMode || !predReady || !predHistSeriesRef.current) return;
    predictedDataRef.current = predictedData;

    const histData = predHistData;
    const colors = predColors;

    // 预测数据到达后收回预留槽位：rightOffset 归零 + 恢复右边缘吸附，
    // 并同步硬右边界，避免钳制逻辑仍按旧的预留值放行。
    const pendingSlots = predictedData.length > 0
      ? 0
      : Math.max(0, Math.trunc(Number(predLen) || 0));
    hardRightRef.current = selectedPeriod === '1min'
      ? INTRADAY_FULL_RANGE.to
      : histData.length + predictedData.length + pendingSlots;
    try {
      predMainChartRef.current?.applyOptions({
        timeScale: {
          rightOffset: selectedPeriod === '1min' ? 0 : pendingSlots,
          fixRightEdge: selectedPeriod !== '1min' && pendingSlots === 0,
        },
      });
    } catch { /* chart may be disposed */ }

    try {
      // (1) 历史 K 线与动能信号重新注入
      if (histData.length > 0) {
        if (selectedPeriod === '1min') {
          const { areaData, vwapData } = buildIntradaySeriesData(histData);
          if (areaData.length > 0) {
            predHistSeriesRef.current.setData(areaData as any);
            if (predLeftDummySeriesRef.current) {
              predLeftDummySeriesRef.current.setData(areaData as any);
            }
          }
          if (predVwapSeriesRef.current && vwapData.length > 0) {
            predVwapSeriesRef.current.setData(vwapData);
          }
        } else {
          predHistSeriesRef.current.setData(histData as any);
          if (predLeftDummySeriesRef.current) {
            const leftPriceData = [...histData, ...predictedData]
              .filter((d: any) => d.time != null)
              .map((d: any) => (d.close != null ? { time: d.time, value: d.close } : { time: d.time }));
            predLeftDummySeriesRef.current.setData(leftPriceData as any);
          }
        }

        const allMarkers: any[] = [];

        if (selectedPeriod !== '1min') {
          allMarkers.push(...buildMa5Markers(histData, (date) => date as any));
        }

        // 主力吸筹区间：专属配色圆点铺满区间，仅首日带文字（强度 + 持续天数），
        // 与 B/S、MA5 标记区分开；只画与当前可见历史重叠的最近若干区间。
        if (selectedPeriod !== '1min' && accumulationZones && accumulationZones.length > 0) {
          const rangeStart = barDisplayKey(histData[0] ?? {});
          const rangeEnd = barDisplayKey(histData[histData.length - 1] ?? {});
          const zonesToDraw = accumulationZones.slice(-6);
          // 最近一段为「可操作区间」：在末端加一个醒目箭头提醒（配合面板「准备买入」按钮）。
          // 只标最近一段，避免多段箭头在图上叠成一团。
          const focusZone = zonesToDraw[zonesToDraw.length - 1];
          zonesToDraw.forEach((zone) => {
            if (!zone.startDate || !zone.endDate) return;
            if (zone.endDate < rangeStart || zone.startDate > rangeEnd) return;
            const color = ACCUMULATION_GRADE_COLORS[zone.grade] ?? ACCUMULATION_GRADE_COLORS.weak;
            let isFirstBar = true;
            let lastBarTime: any = null;
            histData.forEach((bar: any) => {
              const key = barDisplayKey(bar);
              if (key < zone.startDate || key > zone.endDate) return;
              allMarkers.push({
                time: bar.time ?? bar.date,
                position: 'belowBar' as const,
                shape: 'circle' as const,
                color,
                text: isFirstBar
                  ? `吸筹${ACCUMULATION_GRADE_LABELS[zone.grade] ?? ''} ${zone.durationDays}日`
                  : '',
                size: isFirstBar ? 1.3 : 0.6,
              });
              isFirstBar = false;
              lastBarTime = bar.time ?? bar.date;
            });
            // 活跃/最近吸筹区间末端：「吸筹·关注」箭头，直观提示此处可准备买入。
            if (zone === focusZone && lastBarTime != null) {
              allMarkers.push({
                time: lastBarTime,
                position: 'belowBar' as const,
                shape: 'arrowUp' as const,
                color,
                text: `吸筹·关注${zone.status === 'active' ? '(进行中)' : ''}`,
                size: 1.6,
              });
            }
          });
        }

        if (showTaoTProp) {
          const taoTSigs = calcTaoTSignals(histData as any);
          const TAOT_ENTRY_COLOR = palette('green-08');
          const TAOT_EXIT_COLOR = palette('red-24');
          const timeMap = new Map(histData.map((d: any) => [barDisplayKey(d), d.time ?? d.date]));

          taoTSigs.forEach((sig) => {
            allMarkers.push({
              time: (timeMap.get(sig.date) ?? sig.date) as any,
              position: sig.type === 'taot_entry' ? 'belowBar' : 'aboveBar',
              shape: sig.type === 'taot_entry' ? 'arrowUp' : 'arrowDown',
              color: sig.type === 'taot_entry' ? TAOT_ENTRY_COLOR : TAOT_EXIT_COLOR,
              text: '',
              size: sig.rule === 'open_up' || sig.rule === 'open_down' ? 1.5 : 1,
            });
          });
        }

        // 做T信号：B 买点（绿）/ S 卖点（红），评分越高标记越大；
        // 预测K线上的前瞻信号用 预B（青）/ 预S（橙） 区分，随行情推进动态提醒
        if (t0Signals.length > 0) {
          t0Signals.forEach((sig) => {
            const isBuy = sig.type === 'BUY';
            const isPred = sig.isPredicted === true;
            allMarkers.push({
              time: sig.time,
              position: isBuy ? ('belowBar' as const) : ('aboveBar' as const),
              shape: isBuy ? ('arrowUp' as const) : ('arrowDown' as const),
              color: isPred
                ? (isBuy ? palette('cyan-10') : palette('orange-13'))
                : (isBuy ? palette('green-05') : palette('red-09')),
              text: isPred ? (isBuy ? '预B' : '预S') : (isBuy ? 'B' : 'S'),
              size: isPred ? 1 : (sig.score >= 8 ? 1.5 : 1),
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
          finalMarkers.sort((a, b) => String(a.time) < String(b.time) ? -1 : 1);

          if (predHistSeriesRef.current) {
            applySeriesMarkers(predMarkersRef, predHistSeriesRef.current, finalMarkers);
          }
        } else if (predHistSeriesRef.current) {
          applySeriesMarkers(predMarkersRef, predHistSeriesRef.current, []);
        }
      }

      // (2) 预测 K 线与漏斗平铺
      if (predictedData.length > 0 && showPrediction !== false && predSeriesRef.current) {
        predSeriesRef.current.setData(predictedData as any);

        if (showFunnel !== false) {
          const { upper, lower, upper95, lower95 } = buildFunnelData(predictedData);
          funnelUpper95Ref.current?.setData(upper95);
          funnelLower95Ref.current?.setData(lower95);
          funnelUpperRef.current?.setData(upper);
          funnelLowerRef.current?.setData(lower);
        }

        if (histData.length > 0 && predBgSeriesRef.current) {
          const { reliableCount } = buildFunnelData(predictedData);
          const reliableBars = predictedData.slice(0, reliableCount);
          const uncertainBars = predictedData.slice(reliableCount);
          if (reliableBars.length > 0) {
            predBgSeriesRef.current.setData(
              reliableBars.map((d: any) => ({ time: d.time, value: 100 })) as any,
            );
          }
          if (predBgUncertainSeriesRef.current) {
            predBgUncertainSeriesRef.current.setData(
              uncertainBars.map((d: any) => ({ time: d.time, value: 100 })) as any,
            );
          }
        }

        if (histData.length > 0 && predBaselineSeriesRef.current) {
          const lastHist = histData[histData.length - 1];
          const basePrice = lastHist.close;
          predBaselineSeriesRef.current.setData([
            { time: lastHist.time, value: basePrice },
            ...predictedData.map((d) => ({ time: d.time, value: basePrice })),
          ] as any);
        }
      }

      // (3) 主图叠加指标实时重算 (MA / BOLL)
      const fullData = [
        ...histData,
        ...predictedData.filter((d: any) => Number.isFinite(Number(d.close))),
      ];
      if (fullData.length > 0) {
        if (showMA && !showBOLL) {
          Object.entries(predMaSeriesMapRef.current).forEach(([periodStr, series]) => {
            const period = Number(periodStr);
            if (fullData.length >= period) {
              const maData = calcMA(fullData, period);
              series.setData(maData);
            }
          });
        } else if (showBOLL) {
          const bollData = calcBOLL(fullData, 20);
          predBollMidRef.current?.setData(bollData.mid);
          predBollUpRef.current?.setData(bollData.up);
          predBollDownRef.current?.setData(bollData.down);
        }
      }

      // (4) 历史与预测成交量
      if (predHasVolume && predVolSeriesRef.current) {
        const histVolData = buildVolumeData(histData, colors.up, colors.down);
        predVolSeriesRef.current.setData(
          (selectedPeriod === '1min' ? padIntradayTail(histVolData) : histVolData) as any,
        );
      }

      // (5) 副图 MACD
      if (showMACD && predMacdDifRef.current && histData.length > 0) {
        const macdData = calcMACD(histData);
        const padArr = (arr: any[]) => (selectedPeriod === '1min' ? padIntradayTail(arr) : arr);
        predMacdDifRef.current.setData(padArr(macdData.dif));
        predMacdDeaRef.current.setData(padArr(macdData.dea));
        predMacdHistRef.current.setData(padArr(macdData.macd) as HistogramData[]);
      }

      // (6) 副图 RSI
      if (showRSI && predRsi6Ref.current && histData.length > 0) {
        const padArr = (arr: any[]) => (selectedPeriod === '1min' ? padIntradayTail(arr) : arr);
        predRsi6Ref.current.setData(padArr(calcRSI(histData, 6)));
        predRsi12Ref.current?.setData(padArr(calcRSI(histData, 12)));
        predRsi24Ref.current?.setData(padArr(calcRSI(histData, 24)));
      }

      // (7) 副图 KDJ
      if (showKDJ && predKdjKRef.current && histData.length > 0) {
        const kdjData = calcKDJ(histData);
        const padArr = (arr: any[]) => (selectedPeriod === '1min' ? padIntradayTail(arr) : arr);
        predKdjKRef.current.setData(padArr(kdjData.k));
        predKdjDRef.current?.setData(padArr(kdjData.d));
        predKdjJRef.current?.setData(padArr(kdjData.j));
      }

    } catch (err) {
      console.warn('Realtime update to series failed silently', err);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [historicalData, predictedData, predReady, isPredictionMode, predLen, showMA, showBOLL, showMACD, showRSI, showKDJ, showPrediction, showFunnel, showTaoTProp, t0Signals, accumulationZones, predHasVolume, predColors.up, predColors.down, predColors.predUp, predColors.predDown, predColors.predVolume, selectedPeriod]);

  // 3. 预测模式默认视窗：异步数据到位、切换股票或预测周期后，
  // 自动覆盖最近历史K线 + 当天 + 完整 N 日预测；行情刷新不重置用户手动缩放。
  const predHistLastKey = predHistData.length > 0
    ? barDisplayKey(predHistData[predHistData.length - 1] as any)
    : '';
  const predFutureLastKey = predictedData.length > 0
    ? barDisplayKey(predictedData[predictedData.length - 1] as any)
    : '';
  const predFutureFirstKey = predictedData.length > 0
    ? barDisplayKey(predictedData[0] as any)
    : '';
  const predictionViewportKey = [
    stockCode,
    selectedPeriod,
    predLen,
    predHistData.length,
    predictedData.length,
    predHistLastKey,
    predFutureFirstKey,
    predFutureLastKey,
  ].join('|');

  useEffect(() => {
    if (!isPredictionMode || !predReady || selectedPeriod === '1min') return;
    if (predHistData.length === 0) {
      predictionViewportKeyRef.current = null;
      return;
    }
    if (predictionViewportKeyRef.current === predictionViewportKey) return;
    predictionViewportKeyRef.current = predictionViewportKey;

    const pendingSlots = predictedData.length > 0
      ? 0
      : Math.max(0, Math.trunc(Number(predLen) || 0));
    const range = getPredictionDefaultVisibleRange(
      predHistData.length,
      predictedData.length + pendingSlots,
      selectedPeriod === 'day' ? PREDICTION_DAILY_VISIBLE_HISTORY_BARS : undefined,
    );
    const applyDefaultRange = () => {
      const charts = [
        predMainChartRef.current,
        predVolChartRef.current,
        predMacdChartRef.current,
        predRsiChartRef.current,
        predKdjChartRef.current,
      ].filter(Boolean) as IChartApi[];

      charts.forEach((chart) => {
        try {
          chart.timeScale().setVisibleLogicalRange(range as any);
        } catch { /* chart may have been disposed during a fast switch */ }
      });
      predOverlayUpdateRef.current?.();
    };

    applyDefaultRange();
    const timer = window.setTimeout(applyDefaultRange, 80);
    return () => window.clearTimeout(timer);
  }, [isPredictionMode, predReady, predictionViewportKey, predHistData.length, predictedData.length, predLen, selectedPeriod]);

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

  // 紧凑状态条：把原本三条常驻横幅（T+0 监控雷达 / 做T实时提醒 / CES 评分）并为一条，
  // 高度约等于原 CES 框。各子段仍按自己的条件渲染，信息不丢、只是压缩排版。
  const showT0Radar = isT0Enabled && selectedPeriod === '1min' && !!t0Result;
  const showCes = !!(strategy || latestAction);
  const showCompactStatus = showT0Radar || !!t0LiveStatus || showCes;

  const chartContent = (
    <div className={`flex flex-col gap-2 ${isFullscreen ? 'fixed inset-0 z-drawer bg-background p-4' : className}`}>
      {isPredictionMode ? (
        <div style={{ width: '100%', position: 'relative' }}>
          {/* 骨架屏：数据加载期间展示 */}
          {!predReady && predHistData.length === 0 && (
            <div
              className="kline-skeleton"
              style={{ width: '100%', height: predMainHeight }}
              aria-hidden="true"
            />
          )}

          {/* 顶部信息栏：OHLC 悬浮读数（等宽数字 / 标签-数值分层 / 小屏可换行） */}
          {predHoveredBar && (
            <div className="ui-ohlc-readout">
              {predHoveredBar.isPrediction ? (
                <span className="ui-ohlc-readout__badge">{uiText('auto.components.110')}</span>
              ) : null}
              <span className="ui-ohlc-readout__item">
                <span className="ui-ohlc-readout__value">{formatTradingDateLabel(predHoveredBar.time)}</span>
              </span>
              <span className="ui-ohlc-readout__item">
                <span className="ui-ohlc-readout__label">{uiText('auto.components.111')}</span>
                <span className="ui-ohlc-readout__value" style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>{predHoveredBar.open.toFixed(2)}</span>
              </span>
              <span className="ui-ohlc-readout__item">
                <span className="ui-ohlc-readout__label">{uiText('auto.components.112')}</span>
                <span className="ui-ohlc-readout__value" style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>{predHoveredBar.high.toFixed(2)}</span>
              </span>
              <span className="ui-ohlc-readout__item">
                <span className="ui-ohlc-readout__label">{uiText('auto.components.113')}</span>
                <span className="ui-ohlc-readout__value" style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>{predHoveredBar.low.toFixed(2)}</span>
              </span>
              <span className="ui-ohlc-readout__item">
                <span className="ui-ohlc-readout__label">{uiText('auto.components.114')}</span>
                <span className="ui-ohlc-readout__value" style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>{predHoveredBar.close.toFixed(2)}</span>
              </span>
              {predHoveredBar.changePct !== undefined && (
                <span className="ui-ohlc-readout__item">
                  <span className="ui-ohlc-readout__value" style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>
                    {predHoveredBar.isUp ? '+' : ''}{predHoveredBar.changePct.toFixed(2)}%
                  </span>
                </span>
              )}
              {predHoveredBar.volume != null && (
                <span className="ui-ohlc-readout__item">
                  <span className="ui-ohlc-readout__label">{uiText('auto.components.115')}</span>
                  <span className="ui-ohlc-readout__value">{fmtVolume(predHoveredBar.volume)}</span>
                </span>
              )}
            </div>
          )}

          {/* 主图容器 */}
          <div className="relative">
            <div ref={mainRef} style={{ width: '100%', height: predMainHeight }} />

            {/* 股票名称水印，位于产标 (TV Logo) 右侧：中文名称 + 代号同时展示 */}
            {(stockName || stockCode) && (
              <div
                className="absolute bottom-[30px] left-[64px] z-10 pointer-events-none select-none flex items-baseline gap-1.5 rounded-md border border-border/25 bg-card/50 px-2 py-1 backdrop-blur-sm"
              >
                {stockName && stockName !== stockCode && (
                  <span className="text-smToken font-bold leading-none text-foreground/85">{stockName}</span>
                )}
                <span className="text-caption font-mono leading-none text-muted-text/80">{stockCode}</span>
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
                  backgroundColor: dark
                    ? 'rgba(60, 30, 20, 0.28)'
                    : 'rgba(200, 160, 140, 0.15)',
                  pointerEvents: 'none',
                  zIndex: 5,
                  borderLeft: dark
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
              height:    predHasVolume ? predVolumeHeight : 0,
              marginTop: predHasVolume ? 1 : 0,
              overflow:  'hidden',
            }}
          />

          {/* MACD副图容器 */}
          <div
            ref={macdRef}
            style={{
              width:     '100%',
              height:    showMACD ? predMacdHeight : 0,
              marginTop: showMACD ? 1 : 0,
              overflow:  'hidden',
            }}
          />

          {/* RSI副图容器 */}
          <div
            ref={rsiRef}
            style={{
              width:     '100%',
              height:    showRSI ? predRsiHeight : 0,
              marginTop: showRSI ? 1 : 0,
              overflow:  'hidden',
            }}
          />

          {/* KDJ副图容器 */}
          <div
            ref={kdjRef}
            style={{
              width:     '100%',
              height:    showKDJ ? predKdjHeight : 0,
              marginTop: showKDJ ? 1 : 0,
              overflow:  'hidden',
            }}
          />
        </div>
      ) : (
      <>
      {/* 紧凑状态条：CES 结论 + T+0 雷达 + 做T实时提醒三合一，压成两行。
          2026-12-18 收紧：① 均价/均价线在 WAIT 态是同一个数（vwap），去重；
          ② 一票否决文案与第2行 timingAdvice 重复，合并为风险徽标 + 单一原因句；
          ③ 四维评分移到 title，正文只留信号短标签；信息不丢、高度再降约 1/3。 */}
      {showCompactStatus && (
        <div
          data-testid="kline-compact-status"
          className="rounded-xl border px-2.5 py-1 flex flex-col gap-0.5"
          style={showCes ? { borderColor: `${ces.color}35`, background: `${ces.color}0A` } : undefined}
        >
          {/* 第1行：动作/结论主密度行（CES 结论+分数+风险，右侧做T动作+日内位置） */}
          <div className="flex items-center gap-x-2 gap-y-0.5 flex-wrap">
            {showCes && (
              <>
                <span className="font-bold text-xs leading-4 shrink-0" style={{ color: ces.color }}>{ces.verdictLabel}</span>
                <span
                  className="font-mono text-caption font-bold px-1 py-px rounded shrink-0"
                  style={{ color: ces.color, background: `${ces.color}1A`, border: `1px solid ${ces.color}35` }}
                >{ces.score}<span className="opacity-60">/100</span></span>
                <span
                  className="text-caption px-1 py-px rounded-full font-medium shrink-0"
                  style={{
                    color: ces.riskLevel === 'low' ? palette('green-05') : ces.riskLevel === 'high' ? palette('red-09') : palette('orange-05'),
                    background: ces.riskLevel === 'low' ? palette('green-05a14') : ces.riskLevel === 'high' ? palette('red-09a14') : palette('orange-05a14'),
                    border: `1px solid ${ces.riskLevel === 'low' ? palette('green-05a35') : ces.riskLevel === 'high' ? palette('red-09a35') : palette('orange-05a35')}`,
                  }}
                  data-tooltip={ces.confidenceLabel}
                >{ces.riskLabel}</span>
              </>
            )}
            {t0LiveStatus && (
              <span className="flex items-center gap-x-1.5 flex-wrap ml-auto">
                <span className="text-caption uppercase tracking-wider opacity-55 font-bold">{uiText('auto.components.117')}</span>
                <span className={`text-xs font-bold ${
                  t0LiveStatus.action === 'B' ? 'text-green-500' :
                  t0LiveStatus.action === 'S' ? 'text-red-500' : ''
                }`}>
                  {t0LiveStatus.action === 'B' ? uiText('auto.components.118') :
                   t0LiveStatus.action === 'S' ? uiText('auto.components.119') : uiText('auto.components.120')}
                </span>
                <span className="text-caption opacity-75">{uiText('auto.components.121')} {t0LiveStatus.dayPosPct.toFixed(0)}%</span>
                {t0LiveStatus.action === 'B' && isSettlementPhaseNow() && (
                  <span className="text-caption px-1 py-px rounded-full font-bold bg-amber-500/15 text-amber-500 border border-amber-500/40">
                    {uiText('auto.components.122')}
                  </span>
                )}
              </span>
            )}
          </div>

          {/* 第2行：唯一原因句 + 关键价位 + 四维信号短标签（评分/依据 hover 可见） */}
          {(showT0Radar || t0LiveStatus || showCes) && (
            <div className="flex items-center gap-x-2.5 gap-y-0.5 flex-wrap text-caption leading-4">
              {showCes && (
                <span className="shrink-0 font-medium truncate max-w-full" style={{ color: ces.color }}
                  data-tooltip={ces.timingAdvice}>
                  📍 {ces.timingAdvice}
                </span>
              )}
              {showT0Radar && t0Result && (
                <span className="text-secondary-text flex items-center gap-1 min-w-0">
                  <span className="opacity-55 font-bold shrink-0">{uiText('auto.components.116')}</span>
                  <span className="truncate" data-tooltip={t0Result.currentDesc}>{t0Result.currentDesc}</span>
                </span>
              )}
              {t0LiveStatus && (
                <span className="flex items-center gap-x-2 flex-wrap">
                  <span>{uiText('auto.components.123')} <span className="font-mono">{t0LiveStatus.dayHigh.toFixed(2)}</span></span>
                  <span>{uiText('auto.components.124')} <span className="font-mono">{t0LiveStatus.dayLow.toFixed(2)}</span></span>
                  <span>{uiText('auto.components.125')} <span className="font-mono">{t0LiveStatus.vwap.toFixed(2)}</span></span>
                  {/* WAIT 态 refPrice 就是 vwap，不再重复渲染「均价线 同一价格」 */}
                  {!(t0LiveStatus.action === 'WAIT' && t0LiveStatus.refLabel === '均价线') && (
                    <span>{t0LiveStatus.refLabel} <span className="font-mono">{t0LiveStatus.refPrice != null ? t0LiveStatus.refPrice.toFixed(2) : '-'}</span></span>
                  )}
                  {t0LiveStatus.reasons.length > 0 && (
                    <span className="opacity-70 truncate max-w-[16rem]" data-tooltip={t0LiveStatus.reasons.join('；')}>
                      {t0LiveStatus.reasons.join('；')}
                    </span>
                  )}
                </span>
              )}
              {showCes && (
                <span className="flex items-center gap-x-2 flex-wrap">
                  {ces.signals.map((sig) => (
                    <span key={sig.label} className="text-secondary-text flex items-center gap-0.5"
                      data-tooltip={`${sig.desc} · ${sig.score}/${sig.maxScore}`}>
                      <span>{sigStatusIcon(sig.status)}</span>
                      <span className="font-medium"
                        style={{ color: sig.status === 'positive' ? palette('green-05') : sig.status === 'negative' ? palette('red-15') : undefined }}
                      >{sig.label}</span>
                    </span>
                  ))}
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {/* 预测警报提示横幅（偶发独立警告，不并入紧凑条） */}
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

      {/* 工具栏 */}
      <div className="flex items-center justify-between gap-2 px-1 overflow-x-auto whitespace-nowrap scrollbar-hide sm:flex-wrap">
        {/* 周期切换 */}
        <div className="flex items-center gap-1 shrink-0 py-1">
          {periods.map((p) => {
            const isActive = p.period === selectedPeriod;
            return (
              <button
                key={p.period} type="button"
                onClick={() => setUncontrolledPeriod(p.period as KLinePeriod)}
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
          {/* 成交量开关 */}
          <button type="button" onClick={() => setShowVolume(!showVolume)}
            className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
              showVolume ? 'bg-blue-500/10 text-blue-400 ring-blue-500/30' : 'text-secondary-text ring-border/40'
            }`}>
            {showVolume ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
            {uiText('auto.components.126')}
          </button>

          {/* 预警设置 */}
          <div className="relative">
            <button
              ref={alertAnchorRef}
              type="button"
              onClick={() => setShowAlertInput(!showAlertInput)}
              aria-label={`${uiText('auto.components.127')}${alertLines.length > 0 ? `(${alertLines.length})` : ''}`}
              aria-haspopup="dialog"
              aria-expanded={showAlertInput}
              className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
                alertLines.length > 0 ? 'bg-yellow-500/10 text-yellow-400 ring-yellow-500/30' : 'text-secondary-text ring-border/40 hover:ring-border'
              }`}>
              {alertLines.length > 0 ? <Bell className="h-3 w-3" /> : <BellOff className="h-3 w-3" />}
              <span className="hidden sm:inline">{uiText('auto.components.127')}{alertLines.length > 0 ? `(${alertLines.length})` : ''}</span>
            </button>
            {/* portal 到 body：图表卡片 overflow:hidden 会裁剪预警设置浮层 */}
            <AnchoredPortal
              open={showAlertInput}
              anchorRef={alertAnchorRef}
              align="right"
              offset={4}
              className="z-popover w-52 rounded-xl border border-border bg-card p-3 shadow-xl"
            >
              <div id={`${alertDialogId}-dialog`} role="dialog" aria-labelledby={`${alertDialogId}-title`}>
                <div id={`${alertDialogId}-title`} className="text-xs font-semibold mb-2">{uiText('auto.components.128')}</div>
                <div className="flex gap-1.5">
                  <label className="sr-only" htmlFor={`${alertDialogId}-price`}>{uiText('auto.components.129')}</label>
                  <input
                    ref={alertInputRef}
                    id={`${alertDialogId}-price`}
                    type="number"
                    min="0"
                    step="0.01"
                    inputMode="decimal"
                    placeholder={uiText('auto.components.129')}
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
                        alertAnchorRef.current?.focus();
                      }
                    }}
                    className="rounded-lg bg-primary/15 px-2 py-1 text-xs text-primary hover:bg-primary/25">
                    {uiText('auto.components.106')}
                  </button>
                </div>
                {alertLines.length > 0 && (
                  <div className="mt-2 space-y-1">
                    {alertLines.map((al) => (
                      <div key={al.id} className="flex items-center justify-between text-xs">
                        <span className="text-yellow-400">¥{al.price.toFixed(2)}</span>
                        <button
                          type="button"
                          aria-label={`删除价格预警 ¥${al.price.toFixed(2)}`}
                          onClick={() => setAlertLines((prev) => prev.filter((a) => a.id !== al.id))}
                          className="text-secondary-text hover:text-red-400"
                        >✕</button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </AnchoredPortal>
          </div>

          {/* 做T */}
          <button type="button" onClick={() => setShowTaoT(!showTaoT)}
            className={`flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium ring-1 transition-all ${
              showTaoT
                ? 'bg-emerald-500/15 text-emerald-400 ring-emerald-500/40'
                : 'text-secondary-text ring-border/40 hover:ring-border hover:text-foreground'
            }`}>
            <TrendingUp className="h-3.5 w-3.5" />
            {uiText('auto.components.130')}
            {showTaoT ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
          </button>

          {/* 全屏 */}
          <button type="button" onClick={() => setIsFullscreen(!isFullscreen)}
            className="flex items-center gap-1 rounded-lg bg-secondary px-2.5 py-1 text-xs font-medium text-secondary-text transition-all hover:bg-hover hover:text-foreground">
            {isFullscreen ? <Minimize className="h-3.5 w-3.5" /> : <Maximize className="h-3.5 w-3.5" />}
            {isFullscreen ? uiText('auto.components.131') : uiText('auto.components.132')}
          </button>
        </div>
      </div>

      {/* 图例说明 */}
      <div className="flex flex-wrap items-center gap-3 px-1 text-xs text-secondary-text">
        {[
          { color: palette('red-22'), shape: '●', label: '大阳线(主力信号)' },
          { color: palette('green-16'), shape: '▲', label: '买点(回踩MA5)' },
          { color: palette('orange-12'), shape: '▼', label: '减仓一半' },
          { color: palette('orange-15'), shape: '▼', label: '跌破警告' },
          { color: palette('red-03'), shape: '▼', label: '清仓信号' },
        ].map((item) => (
          <span key={item.label} className="flex items-center gap-1">
            <span style={{ color: item.color }}>{item.shape}</span>
            {item.label}
          </span>
        ))}
      </div>

      {/* 筹码数据说明：来源与样本量提示（样本偏少时高亮，避免误读估算精度） */}
      {!isPredictionMode && chip?.mainForceDesc ? (
        <div
          data-testid="chip-data-note"
          className={`flex flex-wrap items-center gap-x-1.5 gap-y-0.5 rounded-md border px-1.5 py-1 text-caption leading-snug ${
            /样本偏少|精度有限/.test(chip.mainForceDesc)
              ? 'border-amber-500/35 bg-amber-500/10 text-amber-500'
              : 'border-border/30 bg-background/40 text-muted-text/80'
          }`}
        >
          <span className="shrink-0 font-bold">{uiText('auto.components.133')}</span>
          {chip.source === 'estimated_from_kline' ? (
            <span className="shrink-0 rounded-full border border-border/40 bg-background/60 px-1.5 py-px font-bold">
              {uiText('auto.components.134')}
            </span>
          ) : null}
          <span className="min-w-0">{chip.mainForceDesc}</span>
        </div>
      ) : null}

      {/* 主图区域 */}
      <div className={`relative overflow-hidden rounded-xl border border-border/50 ${isFullscreen ? 'flex-1' : ''}`}>
        <div ref={containerRef} style={{ height: isFullscreen ? '100%' : height }} />
        {/* 筹码分布直方图（筹码峰）：右侧横向柱叠加，随价格轴范围对齐 */}
        {!isPredictionMode && chipHistBars && (
          <div className="absolute inset-y-0 right-0 z-[5] w-12 sm:w-14 pointer-events-none select-none" aria-hidden="true">
            {chipHistBars.map((b) => (
              <div
                key={b.key}
                data-tooltip={`${b.price.toFixed(2)}`}
                style={{
                  position: 'absolute',
                  right: 0,
                  bottom: `${b.yPct}%`,
                  height: `${b.heightPct}%`,
                  width: `${b.widthPct}%`,
                  background: `linear-gradient(to left, ${b.color}, ${b.color.replace(/0\.6\)$/, '0.15)')})`,
                  borderLeft: `1px solid ${b.color.replace(/0\.6\)$/, '0.8)')}`,
                }}
              />
            ))}
          </div>
        )}
        {/* 股票名称水印：左下角固定显示，位于时间轴上方并避开左右价格刻度（含右侧涨跌幅标签） */}
        {(stockName || stockCode) && (
          <div
            data-testid="kline-stock-watermark"
            className="absolute bottom-[30px] left-[64px] z-10 pointer-events-none select-none flex items-baseline gap-1.5 rounded-md border border-border/15 bg-card/25 px-2 py-1 backdrop-blur-[2px] opacity-75"
          >
            {stockName && stockName !== stockCode && (
              <span className="text-smToken font-semibold leading-none text-foreground/60">{stockName}</span>
            )}
            <span className="text-caption font-mono leading-none text-muted-text/55">{stockCode}</span>
          </div>
        )}
        {tooltip && (
          <div
            className="absolute left-2 top-2 z-10 rounded shadow-sm border border-border/50 bg-card/80 px-2 py-1 text-labelToken font-mono tracking-tight backdrop-blur-md cursor-pointer flex flex-wrap items-center gap-x-2.5 gap-y-0.5 max-w-[90%]"
            onClick={handleTooltipClick}
            aria-label={uiText('auto.components.135')}
          >
            <span className="font-semibold text-foreground">{tooltip.date}</span>
            <span><span className="text-secondary-text mr-1">{uiText('auto.components.111')}</span><span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.open.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-1">{uiText('auto.components.112')}</span><span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.high.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-1">{uiText('auto.components.113')}</span><span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.low.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-1">{uiText('auto.components.114')}</span><span className="font-bold" style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.close.toFixed(2)}</span></span>
            <span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.isUp ? '+' : ''}{tooltip.changePct.toFixed(2)}%</span>
            {tooltip.volume != null && tooltip.volume > 0 && (
              <span><span className="text-secondary-text mr-1">{uiText('auto.components.115')}</span><span className="text-foreground">{fmtVolume(tooltip.volume)}</span></span>
            )}
            {tooltip.volumeRatio != null && (
              <span><span className="text-secondary-text mr-0.5">{uiText('auto.components.136')}</span><span className={tooltip.volumeRatio > 2 ? 'text-yellow-400 font-bold' : 'text-foreground'}>{tooltip.volumeRatio.toFixed(2)}x</span></span>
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
                <span className="text-xs font-bold text-emerald-400">{uiText('auto.components.137')}</span>
              </div>
              <span className="flex items-center gap-1 text-caption">
                <span className="font-black text-sm leading-none" style={{ color: palette('green-08') }}>↑</span>
                <span className="text-secondary-text">{uiText('auto.components.138')}</span>
              </span>
              <span className="flex items-center gap-1 text-caption">
                <span className="font-black text-sm leading-none" style={{ color: palette('red-24') }}>↓</span>
                <span className="text-secondary-text">{uiText('auto.components.139')}</span>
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
                  <span className="text-xs font-bold" style={{ color: palette('green-10') }}>{uiText('auto.components.140')}</span>
                  <span className="text-caption px-1 py-0.5 rounded font-medium" style={{ color: palette('green-09'), background: palette('green-11'), border: `1px solid ${palette('green-12')}` }}>{uiText('auto.components.141')}</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-caption">
                    <span className="font-black" style={{ color: palette('green-08') }}>↑</span>
                    <span className="font-semibold" style={{ color: palette('green-08') }}>{uiText('auto.components.142')}</span>
                    <span className="text-secondary-text opacity-70">{uiText('auto.components.143')}</span>
                  </span>
                  <span className="flex items-center gap-0.5 text-caption">
                    <span className="font-black" style={{ color: palette('red-24') }}>↓</span>
                    <span className="font-semibold" style={{ color: palette('red-24') }}>{uiText('auto.components.144')}</span>
                    <span className="text-secondary-text opacity-70">{uiText('auto.components.145')}</span>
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
                  <span className="text-xs font-bold" style={{ color: palette('blue-23') }}>{uiText('auto.components.146')}</span>
                  <span className="text-caption px-1 py-0.5 rounded font-medium" style={{ color: palette('blue-20'), background: palette('blue-24'), border: `1px solid ${palette('blue-25')}` }}>{uiText('auto.components.147')}</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-caption">
                    <span className="font-black" style={{ color: palette('green-08') }}>↑</span>
                    <span className="font-semibold" style={{ color: palette('green-08') }}>{uiText('auto.components.148')}</span>
                    <span className="text-secondary-text opacity-70">{uiText('auto.components.149')}</span>
                  </span>
                  <span className="flex items-center gap-0.5 text-caption">
                    <span className="font-black" style={{ color: palette('red-24') }}>↓</span>
                    <span className="font-semibold" style={{ color: palette('red-24') }}>{uiText('auto.components.150')}</span>
                    <span className="text-secondary-text opacity-70">{uiText('auto.components.145')}</span>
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
                  <span className="text-xs font-bold" style={{ color: palette('red-15') }}>{uiText('auto.components.151')}</span>
                  <span className="text-caption px-1 py-0.5 rounded font-medium" style={{ color: palette('red-05'), background: palette('red-16'), border: `1px solid ${palette('red-17')}` }}>{uiText('auto.components.152')}</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-caption">
                    <span className="font-black" style={{ color: palette('green-08') }}>↑</span>
                    <span className="font-semibold" style={{ color: palette('green-08') }}>{uiText('auto.components.153')}</span>
                    <span className="text-secondary-text opacity-70">{uiText('auto.components.154')}</span>
                  </span>
                  <span className="flex items-center gap-0.5 text-caption">
                    <span className="font-black" style={{ color: palette('red-24') }}>↓</span>
                    <span className="font-semibold" style={{ color: palette('red-24') }}>{uiText('auto.components.155')}</span>
                    <span className="text-secondary-text opacity-70">{uiText('auto.components.156')}</span>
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
                  <span className="text-xs font-bold" style={{ color: palette('orange-05') }}>{uiText('auto.components.157')}</span>
                  <span className="text-caption px-1 py-0.5 rounded font-medium" style={{ color: palette('orange-03'), background: palette('orange-07'), border: `1px solid ${palette('orange-08')}` }}>{uiText('auto.components.158')}</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-caption">
                    <span className="font-black" style={{ color: palette('green-08') }}>↑</span>
                    <span className="font-semibold" style={{ color: palette('green-08') }}>{uiText('auto.components.158')}</span>
                    <span className="text-secondary-text opacity-70">{uiText('auto.components.159')}</span>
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
                  <span className="text-xs font-bold" style={{ color: palette('violet-06') }}>{uiText('auto.components.160')}</span>
                  <span className="text-caption px-1 py-0.5 rounded font-medium" style={{ color: palette('violet-02'), background: palette('violet-07'), border: `1px solid ${palette('violet-08')}` }}>{uiText('auto.components.161')}</span>
                </div>
                <span className="text-caption text-secondary-text opacity-70">{uiText('auto.components.162')}</span>
              </div>
            </div>

            {/* ⑥ 三线开口向下 */}
            <div className="flex items-start gap-2.5 rounded-lg p-2.5 hover:scale-[1.01] transition-all"
              style={{ background: 'rgba(239,68,68,0.08)', border: '1px solid rgba(239,68,68,0.25)' }}>
              <span className="text-base leading-none mt-0.5 shrink-0">🚨</span>
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-1.5 mb-1">
                  <span className="text-xs font-bold" style={{ color: palette('red-09') }}>{uiText('auto.components.163')}</span>
                  <span className="text-caption px-1 py-0.5 rounded font-medium" style={{ color: palette('red-01'), background: palette('red-11'), border: `1px solid ${palette('red-12')}` }}>{uiText('auto.components.164')}</span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="flex items-center gap-0.5 text-caption">
                    <span className="font-black" style={{ color: palette('red-24') }}>↓</span>
                    <span className="font-semibold" style={{ color: palette('red-24') }}>{uiText('auto.components.164')}</span>
                    <span className="text-secondary-text opacity-70">{uiText('auto.components.165')}</span>
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 做T到价提醒浮窗（不遮挡K线图，6秒自动消失，B/S/关键位三态） */}
      {t0Toast && (
        <div
          className={`fixed bottom-20 right-3 z-toast max-w-[280px] rounded-xl border px-3 py-2 shadow-lg backdrop-blur-sm ${
            t0Toast.type === 'B'
              ? 'border-green-500/40 bg-green-500/10 text-green-400'
              : t0Toast.type === 'S'
                ? 'border-red-500/40 bg-red-500/10 text-red-400'
                : 'border-amber-500/40 bg-amber-500/10 text-amber-500'
          }`}
        >
          <div className="flex items-center gap-1.5 text-xs font-bold">
            {t0Toast.type === 'B' ? <TrendingUp className="w-3.5 h-3.5" /> : t0Toast.type === 'S' ? <TrendingDown className="w-3.5 h-3.5" /> : <AlertTriangle className="w-3.5 h-3.5" />}
            <span>{t0Toast.type === 'B' ? uiText('auto.components.167') : t0Toast.type === 'S' ? uiText('auto.components.168') : uiText('auto.components.169')}</span>
            <button
              type="button"
              onClick={() => setT0Toast(null)}
              className="ml-auto rounded px-1 text-muted-text hover:text-foreground"
              aria-label={uiText('auto.components.170')}
            >
              ×
            </button>
          </div>
          <p className="mt-0.5 text-labelToken leading-snug text-foreground/90">{t0Toast.text}</p>
          {t0Toast.reasons && t0Toast.reasons.length > 0 && (
            <p className="mt-0.5 text-caption leading-snug text-muted-text">{t0Toast.reasons.join('；')}</p>
          )}
        </div>
      )}
      </>
      )}
    </div>
  );

  // 全屏态 portal 到 body：避免被带 transform / overflow-hidden 的祖先裁剪或改变 fixed 定位基准，
  // 同时用 --z-drawer 保证高于全局悬浮球（--z-floating）。
  if (isFullscreen && typeof document !== 'undefined') {
    return createPortal(chartContent, document.body);
  }
  return chartContent;
};

export default MultiPeriodKLineChart;
