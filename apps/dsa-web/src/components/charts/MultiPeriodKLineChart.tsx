import type React from 'react';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  createChart, ColorType, CrosshairMode, LineStyle,
  CandlestickSeries, LineSeries, AreaSeries, HistogramSeries, createSeriesMarkers,
  type IChartApi, type IPriceLine, type ISeriesApi, type SeriesType, type Time, type MouseEventParams,
  type SeriesMarker, type HistogramData,
} from 'lightweight-charts';
import type { KLineBar, KLinePeriodData, KLinePeriod, ChipDistributionInfo } from '../../api/kline';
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
import { barDisplayKey, isMinutePeriod, normalizeKLineTime } from '../../utils/klineNormalize';
import { Maximize, Minimize, Eye, EyeOff, Bell, BellOff, AlertTriangle, TrendingUp, TrendingDown, X, ChevronDown, ChevronUp, Info } from 'lucide-react';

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

// ── 预测模式共享配置（由 KLineChart 合并迁移，与多周期模式共用单一实现） ──────────────

/** A 股配色：红 = 上涨，绿 = 下跌 */
const CN_COLORS = {
  up:         '#E53935',
  down:       '#00897B',
  predUp:     '#EF9A9A',
  predDown:   '#80CBC4',
  volume:     '#546E7A',
  predVolume: '#8CA0AB',
};

/** 国际配色（保留备用） */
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

/** MA 均线配置 (预测模式仅保留5日生命线) */
const MA_CONFIG = [
  { period: 5,  color: '#F5A623', label: 'MA5 (生命线)'  },
];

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
        color: close >= open ? upColor + '99' : downColor + '99',
      } as HistogramData & { color: string };
    });
}

/** 分时全天可视范围：左贴首根K线（-0.5）、右贴 15:00（240.5） */
const INTRADAY_FULL_RANGE = { from: -0.5, to: 240.5 } as const;

/** 预测模式默认保留的历史K线数量，右侧完整容纳全部预测K线 */
const PREDICTION_VISIBLE_HISTORY_BARS = 45;

function getPredictionDefaultVisibleRange(historicalCount: number, predictedCount: number) {
  return {
    from: Math.max(0, historicalCount - PREDICTION_VISIBLE_HISTORY_BARS),
    to: historicalCount + predictedCount,
  };
}

function getPredictionOverlayRect(
  timeScale: ReturnType<IChartApi['timeScale']>,
  predictedData: KLineData[],
) {
  const firstPredTime = predictedData[0]?.time as any;
  const lastPredTime = predictedData[predictedData.length - 1]?.time as any;
  if (firstPredTime == null || lastPredTime == null) return null;

  const firstX = timeScale.timeToCoordinate(firstPredTime);
  const lastX = timeScale.timeToCoordinate(lastPredTime);
  if (firstX === null || lastX === null) return null;

  const barSpacing = Math.max(
    1,
    Number((timeScale.options?.() as any)?.barSpacing ?? 6),
  );
  const chartWidth = Number(timeScale.width?.() ?? 0);
  const rawLeft = firstX - barSpacing / 2;
  const rawRight = lastX + barSpacing / 2;
  const left = Math.max(0, rawLeft);
  const right = chartWidth > 0 ? Math.min(chartWidth, rawRight) : rawRight;

  if (right <= left) return null;
  return { left, width: right - left };
}

function formatPredictionDateSpan(predictedData: KLineData[]): string {
  const first = predictedData[0] ? barDisplayKey(predictedData[0] as any) : '';
  const last = predictedData.length > 0 ? barDisplayKey(predictedData[predictedData.length - 1] as any) : '';
  if (!first || !last) return '';

  const shortDate = (value: string) => /^\d{4}-\d{2}-\d{2}/.test(value) ? value.slice(5, 10) : value;
  const firstLabel = shortDate(first);
  const lastLabel = shortDate(last);
  return firstLabel === lastLabel ? firstLabel : `${firstLabel}→${lastLabel}`;
}

/**
 * 生成某交易日全部分时槽位（09:30-11:30 / 13:01-15:00，共 241 个分钟点），
 * 返回其中晚于 lastTime 的空白槽位（whitespace，不带 value）。
 */
function buildIntradayTail(lastTime: number): Array<{ time: number }> {
  const dayStart = Math.floor(lastTime / 86400) * 86400;
  const slots: number[] = [];
  const push = (h: number, m: number) => slots.push(dayStart + (h * 60 + m) * 60);
  for (let h = 9; h <= 11; h++) {
    for (let m = 0; m < 60; m++) {
      if (h === 9 && m < 30) continue;
      if (h === 11 && m > 30) continue;
      push(h, m);
    }
  }
  for (let h = 13; h <= 15; h++) {
    for (let m = 0; m < 60; m++) {
      if (h === 13 && m === 0) continue;
      if (h === 15 && m > 0) continue;
      push(h, m);
    }
  }
  return slots.filter((t) => t > lastTime).map((time) => ({ time }));
}

/** 分时数据尾部补全：在真实分钟K线后追加全天空白槽位，让 X 轴铺满 09:30-15:00 */
function padIntradayTail<T extends { time: Time }>(data: T[]): T[] {
  const last = data[data.length - 1];
  if (!last || typeof last.time !== 'number') return data;
  return [...data, ...buildIntradayTail(last.time)] as T[];
}

/**
 * 分时实时重建（setData）后恢复重建前的可见范围。
 * lightweight-charts 在 fixLeftEdge 下，最后真实K线的索引（baseIndex）随新分钟前移时，
 * 会把可视窗口同步右移（分时线被挤离左缘、15:00 右侧出现空白），且其内部补偿会被
 * minRightOffset 钳制而失效。这里按 baseIndex 增量反向调整 rightOffset，
 * 使视图精确恢复到重建前的位置；用户缩放/拖动过的视图同样被保留。
 */
function restoreIntradayView(ts: ReturnType<IChartApi['timeScale']> | null | undefined, preTo: number | null | undefined): void {
  if (!ts || preTo == null) return;
  try {
    const rPost = ts.getVisibleLogicalRange();
    if (!rPost) return;
    ts.scrollToPosition(preTo - (rPost.to - ts.scrollPosition()), false);
  } catch { /* ignore */ }
}

/**
 * 分时数据铺满全天（预测模式）：
 * - 真实分钟线转成 area 数据 + VWAP 均价线数据；
 * - 尾部追加全天空白槽位（whitespace）铺满 09:30-15:00，X 轴始终展示完整交易日；
 * - 视图首次锁 { -0.5, 240.5 } 后不再重锁，避免行情刷新/用户缩放时"忽然放大"。
 */
function buildIntradaySeriesData(historicalData: any[]) {
  const areaData = historicalData.map((d: any) => ({ time: d.time, value: d.close }));
  let vwapData: any[] = [];
  if (areaData.length === 0) return { areaData, vwapData };

  vwapData = computeVwapSeries(historicalData, (b) => b.time as any);
  return {
    areaData: padIntradayTail(areaData),
    vwapData: padIntradayTail(vwapData),
  };
}

/**
 * K 线时间适配：统一走 klineNormalize 归一化管道（与 PredictionPanel 图表同口径）。
 * - 分钟线 → +08:00 下的 Unix 秒时间戳（历史缺陷：此处按 UTC 解析导致时间轴偏移 8 小时）
 * - 日/周/月线 → YYYY-MM-DD
 */
function toChartTime(dateStr: string, isMinute: boolean): Time {
  return normalizeKLineTime(dateStr, isMinute ? '5min' : 'day') as Time;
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
  const [showMA10, setShowMA10] = useState(true);
  const [showMA20, setShowMA20] = useState(true);
  const [showVolume, setShowVolume] = useState(true);
  const [alertPrice, setAlertPrice] = useState('');
  const [showAlertInput, setShowAlertInput] = useState(false);
  const [alertLines, setAlertLines] = useState<Array<{ price: number; id: string }>>([]);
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

  // ── 预测模式 State（KLineChart 合并迁移） ─────────────────────────────
  const [predReady, setPredReady] = useState(false);
  const [predOverlay, setPredOverlay] = useState({ left: 0, width: 0, visible: false });
  const [hoveredMAValues, setHoveredMAValues] = useState<Record<number, number | null>>({});
  const [showMAInfo, setShowMAInfo] = useState(false);
  const [predHoveredBar, setPredHoveredBar] = useState<{
    time: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume?: number;
    changePct?: number;
    isUp: boolean;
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
  }, [activePData, selectedPeriod, quote?.price, quote?.volume]);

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

  // T+0 网格雷达随实时行情重算（历史信号标记仍由数据渲染效果保留，不整图重建）
  useEffect(() => {
    if (selectedPeriod === '1min' && isT0Enabled && liveT0Bars.length > 0) {
      const base = liveT0Bars[0]?.open ?? 1;
      setT0Result(calcT0Signals(liveT0Bars, base, 0.005));
    } else if (!isT0Enabled) {
      setT0Result(null);
    }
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
      layout: { background: { type: ColorType.Solid, color: bgColor }, textColor, fontSize: 11 },
      grid: { vertLines: { color: gridColor, style: LineStyle.SparseDotted }, horzLines: { color: gridColor, style: LineStyle.SparseDotted } },
      crosshair: { 
        mode: CrosshairMode.Normal,
        vertLine: { width: 1, color: dark ? '#555' : '#aaa', style: LineStyle.Dashed, labelBackgroundColor: dark ? '#333' : '#666' },
        horzLine: { width: 1, color: dark ? '#555' : '#aaa', style: LineStyle.Dashed, labelBackgroundColor: dark ? '#333' : '#666' }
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

    const validBars = activePData.bars.filter((b) => b.open != null && b.close != null);
    
    // 如果是分时线 (1min)，则渲染为主线图 + 均价线
    if (selectedPeriod === '1min') {
      const basePrice = validBars.length > 0 ? validBars[0].open! : 1;

      const areaSeries = chart.addSeries(AreaSeries, {
        lineColor: '#2196f3',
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
      
      const areaData = padIntradayTail(validBars.map((b) => ({ time: toChartTime(b.date, true), value: b.close! })));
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
      // 主题适配：深色用亮金 #FFD700，浅色用深琥珀 #D97706（浅背景对比度更高，避免看不清）
      const vwapSeries = chart.addSeries(LineSeries, {
        color: dark ? '#FFD700' : '#D97706',
        lineWidth: 2,
        lineStyle: LineStyle.Solid,
        priceLineVisible: false,
        lastValueVisible: true,
        title: '均价',
      });
      vwapRef.current = vwapSeries;
      // 统一 VWAP 算法（按日重置、按时间去重）——与 PredictionPanel 图表共用
      const finalVwapData = padIntradayTail(computeVwapSeries(validBars, (b) => toChartTime(b.date!, true)));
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
          price: Math.max(...validBars.map((b) => b.high ?? b.close ?? 0)),
          color: '#ef4444',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: '日内高',
        });
        dayLowLineRef.current = areaSeries.createPriceLine({
          price: Math.min(...validBars.map((b) => b.low ?? b.close ?? 0)),
          color: '#10b981',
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
    allMarkers.push(...buildMa5Markers(activePData.bars, (date) => toChartTime(date, isMinute)));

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
          text: '',
          size: sig.rule === 'open_up' || sig.rule === 'open_down' ? 1.5 : 1,
        });
      });
    }

    // ── T+0 智能决策标记（仅1分钟且开启T0）──
    if (isT0Enabled && t0Result && isMinute) {
      t0Result.signals.forEach((sig) => {
        let color = '#888';
        let shape: 'circle' | 'arrowUp' | 'arrowDown' = 'circle';
        if (sig.type === 'SELL_T') { color = '#ef4444'; shape = 'arrowDown'; }
        if (sig.type === 'BUY_T') { color = '#10b981'; shape = 'arrowUp'; }
        if (sig.type === 'WATCH_SPIKE') { color = '#f59e0b'; shape = 'circle'; }
        if (sig.type === 'BACK_VWAP') { color = '#3b82f6'; shape = 'circle'; }
        
        allMarkers.push({
          time: toChartTime(sig.date, true),
          position: shape === 'arrowDown' ? 'aboveBar' : 'belowBar',
          shape, color, text: '', size: 1.5
        });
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
  }, [activePData, strategy, showMA10, showMA20, selectedPeriod, dark, alertLines, stockCode, stockName, chip, showTaoT, costPrice, upColor, downColor, isPredictionMode, isT0Enabled]);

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

  // 成交量副图渲染（多周期模式）
  useEffect(() => {
    if (isPredictionMode) return;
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
    const volSeries = vc.addSeries(HistogramSeries, { priceFormat: { type: 'volume' }, color: '#26a69a' });
    volSeriesRef.current = volSeries;
    const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
    const volData = volBars.map((b) => ({
      time: toChartTime(b.date, isMinute),
      value: b.volume!,
      color: (b.close! >= b.open!) ? `${upColor}b0` : `${downColor}b0`,
    }));
    volSeries.setData(selectedPeriod === '1min' ? padIntradayTail(volData) : volData);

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
  const predTextUpColor = cnColorMode ? '#E53935' : '#26A69A';
  const predTextDownColor = cnColorMode ? '#00897B' : '#EF5350';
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
        lineColor: '#2196f3',
        topColor: 'rgba(33, 150, 243, 0.4)',
        bottomColor: 'rgba(33, 150, 243, 0.0)',
        lineWidth: 2,
        priceLineVisible: true,
      });
      predHistSeriesRef.current = histSeries;

      // 均价线 (VWAP)：无论当前是否已有数据都先创建 Series，
      // 修复"直接切分时无均线、从5分/15分切回分时才显示"的首帧竞态
      const vwapSeries = chart.addSeries(LineSeries, {
        color: dark ? '#FFD700' : '#D97706',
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
        if (markers.length > 0) {
          try { createSeriesMarkers(histSeries, markers); } catch { /**/ }
        }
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

      // 预测拐点标注（局部顶/底）
      if (colors.up && colors.down) {
        const predMarkers = buildPredMarkers(predictedData, colors);
        if (predMarkers.length > 0) {
          try { createSeriesMarkers(predSeries, predMarkers); } catch { /**/ }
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
      // 避免先贴住当天再跳一次造成闪烁
      chart.timeScale().fitContent();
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
      const bollMid = chart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false });
      bollMid.setData(bollData.mid);
      predBollMidRef.current = bollMid;

      const bollUp = chart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false });
      bollUp.setData(bollData.up);
      predBollUpRef.current = bollUp;

      const bollDown = chart.addSeries(LineSeries, { color: '#8B5CF6', lineWidth: 1, crosshairMarkerVisible: false });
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
        layout: { background: { type: ColorType.Solid, color: chartTheme.bg }, textColor: chartTheme.text, fontSize: 11 },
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

      const difSeries = macdChart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false });
      difSeries.setData(padMacd(macdData.dif));
      predMacdDifRef.current = difSeries;

      const deaSeries = macdChart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false });
      deaSeries.setData(padMacd(macdData.dea));
      predMacdDeaRef.current = deaSeries;

      const histSeriesForMacd = macdChart.addSeries(HistogramSeries, { color: '#26A69A' });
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
        layout: { background: { type: ColorType.Solid, color: chartTheme.bg }, textColor: chartTheme.text, fontSize: 11 },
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
      const s6 = rsiChart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false });
      s6.setData(padRsi(rsi6Data));
      predRsi6Ref.current = s6;

      const s12 = rsiChart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false });
      s12.setData(padRsi(rsi12Data));
      predRsi12Ref.current = s12;

      const s24 = rsiChart.addSeries(LineSeries, { color: '#8B5CF6', lineWidth: 1, crosshairMarkerVisible: false });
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
        layout: { background: { type: ColorType.Solid, color: chartTheme.bg }, textColor: chartTheme.text, fontSize: 11 },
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
      const kSeries = kdjChart.addSeries(LineSeries, { color: '#F59E0B', lineWidth: 1, crosshairMarkerVisible: false });
      kSeries.setData(padKdj(kdjData.k));
      predKdjKRef.current = kSeries;

      const dSeries = kdjChart.addSeries(LineSeries, { color: '#06B6D4', lineWidth: 1, crosshairMarkerVisible: false });
      dSeries.setData(padKdj(kdjData.d));
      predKdjDRef.current = dSeries;

      const jSeries = kdjChart.addSeries(LineSeries, { color: '#8B5CF6', lineWidth: 1, crosshairMarkerVisible: false });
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
        setHoveredMAValues({});
        setPredHoveredBar(null);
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

        if (showTaoTProp) {
          const taoTSigs = calcTaoTSignals(histData as any);
          const TAOT_ENTRY_COLOR = '#10d9a0';
          const TAOT_EXIT_COLOR = '#ff6b6b';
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
                ? (isBuy ? '#22d3ee' : '#fb923c')
                : (isBuy ? '#10b981' : '#ef4444'),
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

          try { createSeriesMarkers(predHistSeriesRef.current, finalMarkers); } catch (e) { console.warn('createSeriesMarkers error:', e); }
        } else {
          try { createSeriesMarkers(predHistSeriesRef.current, []); } catch { /**/ }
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

        // 预测拐点标注
        if (colors.up && colors.down) {
          const predMarkers = buildPredMarkers(predictedData, colors);
          try { createSeriesMarkers(predSeriesRef.current, predMarkers); } catch { /**/ }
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
  }, [historicalData, predictedData, predReady, isPredictionMode, predLen, showMA, showBOLL, showMACD, showRSI, showKDJ, showPrediction, showFunnel, showTaoTProp, t0Signals, predHasVolume, predColors.up, predColors.down, predColors.predUp, predColors.predDown, predColors.predVolume, selectedPeriod]);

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
            {predHoveredBar && (
              <div className="flex items-center gap-2.5 text-[11px] font-mono tracking-tight bg-card/60 px-2 py-0.5 rounded shadow-sm backdrop-blur-md border border-border/50">
                <span className="font-semibold text-foreground">{predHoveredBar.time}</span>
                <span>
                  <span className="text-secondary-text mr-1">开</span>
                  <span style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>{predHoveredBar.open.toFixed(2)}</span>
                </span>
                <span>
                  <span className="text-secondary-text mr-1">高</span>
                  <span style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>{predHoveredBar.high.toFixed(2)}</span>
                </span>
                <span>
                  <span className="text-secondary-text mr-1">低</span>
                  <span style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>{predHoveredBar.low.toFixed(2)}</span>
                </span>
                <span>
                  <span className="text-secondary-text mr-1">收</span>
                  <span className="font-bold" style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>{predHoveredBar.close.toFixed(2)}</span>
                </span>
                {predHoveredBar.changePct !== undefined && (
                  <span style={{ color: predHoveredBar.isUp ? predTextUpColor : predTextDownColor }}>
                    {predHoveredBar.isUp ? '+' : ''}{predHoveredBar.changePct.toFixed(2)}%
                  </span>
                )}
                {predHoveredBar.volume != null && (
                  <span className="text-secondary-text">
                    <span className="mr-1">量</span>{fmtVolume(predHoveredBar.volume)}
                  </span>
                )}
              </div>
            )}

            {/* MA 均线图例 + 悬停值 */}
            {showMA && !showBOLL && selectedPeriod !== '1min' && (
              <div className="flex items-center gap-3">
                {MA_CONFIG.map(({ period, color, label }) => (
                  <span key={period} className="flex items-center gap-1.5 text-[11px] font-medium text-muted-text">
                    <span
                      style={{
                        display: 'inline-block',
                        width:          '14px',
                        height:         '2px',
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
                            <li><span className="font-medium" style={{ color: predTextUpColor }}>看涨 (多头排列)</span>：MA5 &gt; MA10 &gt; MA20，上行阻力小。</li>
                            <li><span className="font-medium" style={{ color: predTextDownColor }}>看跌 (空头排列)</span>：MA20 &gt; MA10 &gt; MA5，市场抛压重。</li>
                          </ul>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* 主图容器 */}
          <div className="relative">
            {/* 同花顺风格：顶部预测标识与标尺，与预测区背景等宽 */}
            {predictedData.length > 0 && predHistData.length > 0 && predOverlay.visible && (() => {
              const lastHist = predHistData[predHistData.length - 1];
              const lastPred = predictedData[predictedData.length - 1];
              const lastPredClose = Number(lastPred?.close);
              const diff = Number.isFinite(lastPredClose) ? lastPredClose - lastHist.close : 0;
              const isUp = diff >= 0;
              const dateSpan = formatPredictionDateSpan(predictedData);

              return (
                <div className="absolute top-2 left-0 w-full pointer-events-none z-10 h-4 text-[10px] sm:text-xs opacity-70">
                  <div className="absolute left-0 flex items-center pr-2 text-muted-text/80" style={{ width: predOverlay.left > 0 ? predOverlay.left : '50%' }}>
                    <div className="w-2 border-l border-muted-text/50 h-2"></div>
                    <div className="flex-1 border-t border-muted-text/50"></div>
                    <span className="px-2 whitespace-nowrap">对比周期{Math.min(20, predHistData.length)}日</span>
                    <div className="flex-1 border-t border-muted-text/50"></div>
                  </div>
                  <div className="absolute flex items-center pl-2" style={{ left: predOverlay.left > 0 ? predOverlay.left : '50%', width: predOverlay.width > 0 ? predOverlay.width : '50%', color: isUp ? predTextUpColor : predTextDownColor }}>
                    <div className="flex-1 border-t border-current/50"></div>
                    <span className="px-2 whitespace-nowrap font-bold">
                      {dateSpan ? <span className="hidden sm:inline mr-1 opacity-80">{dateSpan}</span> : null}
                      {predLen ?? predictedData.length}日预测
                    </span>
                    <div className="flex-1 border-t border-current/50"></div>
                    <div className="w-2 border-r border-current/50 h-2"></div>
                  </div>
                </div>
              );
            })()}

            <div ref={mainRef} style={{ width: '100%', height: predMainHeight }} />

            {/* 股票名称水印，位于产标 (TV Logo) 右侧 */}
            {(stockName || stockCode) && (
              <div
                className="absolute bottom-[32px] left-[65px] pointer-events-none z-10 text-muted-text/30 font-bold text-base sm:text-lg select-none uppercase tracking-wider"
              >
                {stockName || stockCode}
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

      {/* 做T 实时动态提醒：日内高位/低位位置 + 动作建议，随行情 3s 刷新 */}
      {t0LiveStatus && (
        <div className={`rounded-xl border px-3 py-2 flex items-start gap-2 ${
          t0LiveStatus.action === 'B' ? 'bg-green-500/10 border-green-500/40 text-green-500' :
          t0LiveStatus.action === 'S' ? 'bg-red-500/10 border-red-500/40 text-red-500' :
          'bg-secondary/10 border-border/40 text-secondary-text'
        }`}>
          <div className="relative flex items-center justify-center shrink-0 mt-0.5">
            {t0LiveStatus.action !== 'WAIT' && (
              <span className={`absolute w-3 h-3 rounded-full animate-ping opacity-75 ${
                t0LiveStatus.action === 'B' ? 'bg-green-500' : 'bg-red-500'
              }`}></span>
            )}
            <AlertTriangle className="h-4 w-4 relative z-10" />
          </div>
          <div className="flex flex-col min-w-0 gap-0.5">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-[10px] uppercase tracking-wider opacity-60 font-bold">做T实时提醒</span>
              <span className={`text-sm font-bold ${
                t0LiveStatus.action === 'B' ? 'text-green-500' :
                t0LiveStatus.action === 'S' ? 'text-red-500' : ''
              }`}>
                {t0LiveStatus.action === 'B' ? '🔻 低吸（B）' :
                 t0LiveStatus.action === 'S' ? '🔺 高抛（S）' : '⏸ 观望'}
              </span>
              <span className="text-xs opacity-80">日内位置 {t0LiveStatus.dayPosPct.toFixed(0)}%</span>
              {t0LiveStatus.action === 'B' && isSettlementPhaseNow() && (
                <span className="text-[10px] px-1.5 py-0.5 rounded-full font-bold bg-amber-500/15 text-amber-500 border border-amber-500/40">
                  尾盘纪律：禁开新T仓
                </span>
              )}
            </div>
            <div className="text-xs opacity-90 flex flex-wrap gap-x-3">
              <span>日高 <span className="font-mono">{t0LiveStatus.dayHigh.toFixed(2)}</span></span>
              <span>日低 <span className="font-mono">{t0LiveStatus.dayLow.toFixed(2)}</span></span>
              <span>均价 <span className="font-mono">{t0LiveStatus.vwap.toFixed(2)}</span></span>
              <span>{t0LiveStatus.refLabel} <span className="font-mono">{t0LiveStatus.refPrice != null ? t0LiveStatus.refPrice.toFixed(2) : '-'}</span></span>
            </div>
            {t0LiveStatus.reasons.length > 0 && (
              <div className="text-xs opacity-70">{t0LiveStatus.reasons.join('；')}</div>
            )}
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
              <span className="text-xs text-secondary-text">均线:</span>
              <span className="inline-flex items-center gap-1 rounded-full bg-orange-500/10 px-2 py-0.5 text-xs font-bold text-orange-400 ring-1 ring-orange-500/30">MA5</span>
              <button type="button" onClick={() => setShowMA10(!showMA10)}
                className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
                  showMA10 ? 'bg-purple-500/10 text-purple-400 ring-purple-500/30' : 'text-secondary-text ring-border/40 hover:ring-border'
                }`}>
                {showMA10 ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />} <span>MA10</span>
              </button>
              <button type="button" onClick={() => setShowMA20(!showMA20)}
                className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
                  showMA20 ? 'bg-cyan-500/10 text-cyan-400 ring-cyan-500/30' : 'text-secondary-text ring-border/40 hover:ring-border'
                }`}>
                {showMA20 ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />} <span>MA20</span>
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
            <span><span className="text-secondary-text mr-1">开</span><span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.open.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-1">高</span><span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.high.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-1">低</span><span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.low.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-1">收</span><span className="font-bold" style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.close.toFixed(2)}</span></span>
            <span style={{ color: tooltip.isUp ? upColor : downColor }}>{tooltip.isUp ? '+' : ''}{tooltip.changePct.toFixed(2)}%</span>
            {tooltip.volume != null && tooltip.volume > 0 && (
              <span><span className="text-secondary-text mr-1">量</span><span className="text-foreground">{fmtVolume(tooltip.volume)}</span></span>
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

      {/* 做T到价提醒浮窗（不遮挡K线图，6秒自动消失，B/S/关键位三态） */}
      {t0Toast && (
        <div
          className={`fixed bottom-20 right-3 z-[95] max-w-[280px] rounded-xl border px-3 py-2 shadow-lg backdrop-blur-sm ${
            t0Toast.type === 'B'
              ? 'border-green-500/40 bg-green-500/10 text-green-400'
              : t0Toast.type === 'S'
                ? 'border-red-500/40 bg-red-500/10 text-red-400'
                : 'border-amber-500/40 bg-amber-500/10 text-amber-500'
          }`}
        >
          <div className="flex items-center gap-1.5 text-xs font-bold">
            {t0Toast.type === 'B' ? <TrendingUp className="w-3.5 h-3.5" /> : t0Toast.type === 'S' ? <TrendingDown className="w-3.5 h-3.5" /> : <AlertTriangle className="w-3.5 h-3.5" />}
            <span>{t0Toast.type === 'B' ? '做T买点提醒（B）' : t0Toast.type === 'S' ? '做T卖点提醒（S）' : '日内关键位提醒'}</span>
            <button
              type="button"
              onClick={() => setT0Toast(null)}
              className="ml-auto rounded px-1 text-muted-text hover:text-foreground"
              aria-label="关闭提醒"
            >
              ×
            </button>
          </div>
          <p className="mt-0.5 text-[11px] leading-snug text-foreground/90">{t0Toast.text}</p>
          {t0Toast.reasons && t0Toast.reasons.length > 0 && (
            <p className="mt-0.5 text-[10px] leading-snug text-muted-text">{t0Toast.reasons.join('；')}</p>
          )}
        </div>
      )}
      </>
      )}
    </div>
  );
};

export default MultiPeriodKLineChart;
