import React, { useState, useEffect, useCallback, useRef } from 'react';
import { createPortal } from 'react-dom';
import { Maximize2, Minimize2, ChevronDown, ChevronUp, RefreshCw, AlertTriangle, FileText, TrendingUp, TrendingDown, Info } from 'lucide-react';
import { analysisApi } from '../../api/analysis';
import { trackedPredictionsApi } from '../../api/trackedPredictions';
import type { ForecastResponse, ForecastKLineBar, ForecastSummary } from '../../types/analysis';
import { calcMACD, calcRSI, calcKDJ, calcBOLL, type KLineData } from '../../utils/quantCalculations';
import { MultiPeriodKLineChart } from '../charts/MultiPeriodKLineChart';
import { PredictionGuidePanel } from './PredictionGuidePanel';
import { Button } from './Button';
import { InlineAlert } from './InlineAlert';
import { NextTradingDayAdvice } from './NextTradingDayAdvice';
import { T0SignalPanel } from './T0SignalPanel';
import { KronosNextDayProjection } from './KronosNextDayProjection';
import { useRealtimeQuote } from '../../hooks/useRealtimeQuote';
import { useGlobalAlertStore } from '../../stores/globalAlertStore';
import { useUIStore } from '../../stores/uiStore';
import { useT0Store } from '../../stores/t0Store';
import { calcMA5Strategy, type MA5StrategyResult } from '../../utils/ma5Strategy';
import { klineApi, type KLinePeriod } from '../../api/kline';
import { normalizeKLineBars } from '../../utils/klineNormalize';
import { sendNotification } from '../../utils/notificationUtils';
import { getShanghaiHour, getTodayInShanghai } from '../../utils/format';
import { loadForecastCache, saveForecastCache } from '../../utils/forecastCache';
import {
  calcIntradayT0Signals,
  backtestIntradayT0Signals,
  getT0LiveStatus,
  findPredictedT0Signals,
  DEFAULT_T0_SIGNAL_PARAMS,
  type T0LiveStatus,
  type T0TradeSignal,
  type T0SignalParams,
} from '../../utils/intradayT0Signals';

const T0_PARAMS_KEY = 'dsa.t0SignalParams';
const T0_ALERT_KEY = 'dsa.t0AlertEnabled';

function loadT0SignalParams(): T0SignalParams {
  try {
    const raw = localStorage.getItem(T0_PARAMS_KEY);
    if (raw) return { ...DEFAULT_T0_SIGNAL_PARAMS, ...(JSON.parse(raw) as Partial<T0SignalParams>) };
  } catch { /* 忽略损坏的本地参数 */ }
  return DEFAULT_T0_SIGNAL_PARAMS;
}

function loadT0AlertEnabled(): boolean {
  try { return localStorage.getItem(T0_ALERT_KEY) === '1'; } catch { return false; }
}

/** 后端快照数据（snake_case 原始格式，用于极速首屏渲染） */
interface ForecastSnapshotData {
  success?: boolean;
  stock_code?: string;
  model_type?: string;
  historical_data?: ForecastKLineBar[];
  predicted_data?: ForecastKLineBar[];
  summary?: {
    last_close?: number;
    pred_final_close?: number;
    pred_change_pct?: number;
    pred_max_close?: number;
    pred_min_close?: number;
    up_days?: number;
    down_days?: number;
    up_ratio?: number;
    // 修复 #7 P1：补全 ForecastSnapshotData.summary 类型，消除 TS2339
    direction?: string;
    next_day_gap_pct?: number;
    max_intraday_amplitude_pct?: number;
    confidence?: number;
    dispersion_pct?: number;
    reliable_horizon?: number;
    expected_profit_ratio?: number;
    data_source?: string;
    next_day_open?: number;
    next_day_high?: number;
    next_day_low?: number;
    next_day_close?: number;
    next_day_change_pct?: number;
    next_day_prob_up?: number;
    next_day_direction?: string;
    next_day_confidence?: number;
    next_day_confidence_components?: Record<string, unknown>;
    next_day_action?: string;
    next_day_action_label?: string;
    next_day_action_reason?: string;
    next_day_range_low?: number;
    next_day_range_high?: number;
    next_day_consensus_score?: number;
    next_day_data_quality_score?: number;
    path_calibrated?: boolean;
    path_calibration_factor?: number;
    bull_bear_ratio?: number;
    bull_score?: number;
    bear_score?: number;
    confidence_components?: Record<string, unknown>;
    horizon_profile?: Record<string, unknown>;
    horizon_forecasts?: Record<string, Record<string, unknown>>;
    interval_width_pct?: number;
    empirical_calibration?: Record<string, Record<string, unknown>>;
    data_freshness?: Record<string, unknown>;
  };
  ai_judgment?: string;
  as_of_date?: string;
  generated_at?: string;
  next_trading_date?: string;
  error?: string;
}

interface PredictionPanelProps {
  stockCode: string;
  initialData?: ForecastSnapshotData;
  /**
   * 当 Kronos 预测完成或实时行情更新时，通知父组件最新价格与涨跌幅。
   * 父组件可用此价格覆盖分析快照中的历史价格，实现两处价格显示同步。
   */
  onPriceUpdate?: (price: number, changePct?: number) => void;
  /** 预测完成后把完整摘要同步给父级，用于页眉展示下一交易日 OHLC。 */
  onForecastUpdate?: (summary: ForecastSummary, nextTradingDate?: string) => void;
  initialAiJudgment?: string;
  signalAttribution?: {
    global_market_impact?: number;
    macro_risk_alignment?: number;
    [key: string]: any;
  };
}


interface PredictionParams {
  lookback:        number;
  predLen:         number;
  modelType:       string;
  temperature:     number;
  topP:            number;
  sampleCount:     number;
  applyPriceLimit: boolean;
}

const DEFAULT_PARAMS: PredictionParams = {
  lookback:        120,
  predLen:         3,
  modelType:       'kronos-mini',
  temperature:     0.3,
  topP:            0.9,
  sampleCount:     3,
  applyPriceLimit: true,
};

const HORIZON_PRESETS: Record<number, Partial<PredictionParams>> = {
  3:  { lookback: 180, temperature: 0.30, topP: 0.88, sampleCount: 5 },
  5:  { lookback: 240, temperature: 0.35, topP: 0.90, sampleCount: 5 },
  7:  { lookback: 300, temperature: 0.42, topP: 0.92, sampleCount: 6 },
  10: { lookback: 360, temperature: 0.48, topP: 0.92, sampleCount: 6 },
  15: { lookback: 400, temperature: 0.52, topP: 0.93, sampleCount: 6 },
  20: { lookback: 400, temperature: 0.55, topP: 0.94, sampleCount: 7 },
};

function forecastCacheScope(params: PredictionParams): string {
  return [
    params.lookback,
    params.predLen,
    params.modelType,
    params.temperature,
    params.topP,
    params.sampleCount,
    params.applyPriceLimit ? 1 : 0,
  ].join(':');
}

export function forecastCacheSession(): string {
  const date = getTodayInShanghai();
  const hour = getShanghaiHour();
  const session = Number.isFinite(hour) && hour >= 15 ? 'postclose' : 'preclose';
  return `${date}:${session}`;
}

function parseDateOnly(value?: string | null): Date | null {
  const dateText = String(value ?? '').slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dateText)) return null;
  const date = new Date(`${dateText}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

function formatDateOnly(date: Date): string {
  return date.toISOString().slice(0, 10);
}

function buildFutureTradingDates(
  lastHistoryDate: string,
  count: number,
  nextTradingDate?: string | null,
): string[] {
  if (count <= 0) return [];

  const lastHistory = parseDateOnly(lastHistoryDate);
  if (!lastHistory) return [];

  const backendNext = parseDateOnly(nextTradingDate);
  const start = backendNext && backendNext.getTime() > lastHistory.getTime()
    ? backendNext
    : new Date(lastHistory.getTime() + 24 * 60 * 60 * 1000);

  const dates: string[] = [];
  const cursor = new Date(start.getTime());
  while (dates.length < count) {
    const weekday = cursor.getUTCDay();
    if (weekday !== 0 && weekday !== 6) {
      dates.push(formatDateOnly(cursor));
    }
    cursor.setUTCDate(cursor.getUTCDate() + 1);
  }
  return dates;
}

const MODEL_OPTIONS = [
  { value: 'kronos-mini',  label: 'Kronos-mini（4.1M 极速）' },
  { value: 'kronos-small', label: 'Kronos-small（24.7M 均衡）' },
  { value: 'kronos-base',  label: 'Kronos-base（102M 精准）' },
];

/** 预测来源分层徽标：AI 大模型 / 本系统引擎 / 最简兜底 */
const TIER_META: Record<string, { label: string; className: string }> = {
  kronos: { label: 'AI 预测', className: 'bg-blue-500/10 text-blue-500 border-blue-500/25' },
  engine: { label: '本系统引擎', className: 'bg-violet-500/10 text-violet-500 border-violet-500/25' },
  fallback: { label: '兜底', className: 'bg-gray-500/10 text-gray-500 border-gray-500/25' },
};

/** 摘要指标卡片 */
const MetricCard: React.FC<{
  label: string;
  value: string;
  className?: string;
}> = ({ label, value, className = '' }) => (
  <div
    className={`rounded-xl border p-3.5 text-center flex flex-col justify-center transition-all duration-200 hover:shadow-sm ${className}`}
  >
    <div className="text-[11px] text-muted-text mb-1.5 font-medium tracking-wide">{label}</div>
    <div className="text-lg font-bold font-mono animate-count-up">{value}</div>
  </div>
);

const QuantSignalMatrix: React.FC<{ data: KLineData[] | null }> = React.memo(({ data }) => {
  // 四项指标均为 O(n) 全量计算，父组件高频重渲染（实时行情 tick、开关切换）时
  // 仅在 data 引用变化时重算，避免每个渲染周期重复 4 次全量扫描；
  // 空数据先走空值分支，保证 hook 调用顺序恒定（不能在早退 return 之后才调用）
  const { macdData, rsiData, kdjData, bollData } = React.useMemo(
    () => {
      if (!data || data.length === 0) {
        return {
          macdData: { dif: [], dea: [], macd: [] },
          rsiData: [],
          kdjData: { k: [], d: [], j: [] },
          bollData: { mid: [], up: [], down: [] },
        };
      }
      return {
        macdData: calcMACD(data),
        rsiData: calcRSI(data, 14),
        kdjData: calcKDJ(data, 9),
        bollData: calcBOLL(data, 20),
      };
    },
    [data],
  );

  if (!data || data.length === 0) return null;

  const lastMacd = macdData.macd.length > 0 ? (macdData.macd[macdData.macd.length - 1].value as number) : 0;
  const lastRsi = rsiData.length > 0 ? (rsiData[rsiData.length - 1].value as number) : 50;
  const lastK = kdjData.k.length > 0 ? (kdjData.k[kdjData.k.length - 1].value as number) : 50;
  const lastJ = kdjData.j.length > 0 ? (kdjData.j[kdjData.j.length - 1].value as number) : 50;
  const lastClose = Number(data[data.length - 1].close ?? 0);
  const lastBollMid = bollData.mid.length > 0 ? (bollData.mid[bollData.mid.length - 1].value as number) : lastClose;
  const lastBollUp = bollData.up.length > 0 ? (bollData.up[bollData.up.length - 1].value as number) : lastClose;
  const lastBollDown = bollData.down.length > 0 ? (bollData.down[bollData.down.length - 1].value as number) : lastClose;

  const macdSignal = lastMacd > 0 ? '看多' : '看空';
  const macdColor = lastMacd > 0 ? 'text-red-500 bg-red-500/10 border-red-500/20' : 'text-green-500 bg-green-500/10 border-green-500/20';

  const rsiSignal = lastRsi > 70 ? '超买' : lastRsi < 30 ? '超卖' : '震荡';
  const rsiColor = lastRsi > 70 ? 'text-yellow-500 bg-yellow-500/10 border-yellow-500/20' : lastRsi < 30 ? 'text-red-500 bg-red-500/10 border-red-500/20' : 'text-gray-400 bg-gray-500/10 border-gray-500/20';

  const kdjSignal = lastJ > lastK ? '看多' : '看空';
  const kdjColor = lastJ > lastK ? 'text-red-500 bg-red-500/10 border-red-500/20' : 'text-green-500 bg-green-500/10 border-green-500/20';

  let bollSignal = lastClose > lastBollMid ? '偏多' : '偏空';
  let bollColor = lastClose > lastBollMid ? 'text-red-500 bg-red-500/10 border-red-500/20' : 'text-green-500 bg-green-500/10 border-green-500/20';
  if (lastClose > lastBollUp) {
    bollSignal = '触及上轨';
    bollColor = 'text-yellow-500 bg-yellow-500/10 border-yellow-500/20';
  } else if (lastClose < lastBollDown) {
    bollSignal = '触及下轨';
    bollColor = 'text-blue-400 bg-blue-500/10 border-blue-500/20';
  }

  const renderSignal = (name: string, val: string, signal: string, colorCls: string) => (
    <div className="flex flex-col items-center justify-center py-2 px-3 rounded-lg border bg-card/30 transition-all hover:bg-card/60">
      <span className="text-[10px] text-muted-text font-medium mb-1 uppercase tracking-wider">{name}</span>
      <span className="text-sm font-bold font-mono text-foreground mb-1.5">{val}</span>
      <span className={`text-[10px] px-2 py-0.5 rounded-full border ${colorCls}`}>
        {signal}
      </span>
    </div>
  );

  return (
    <div className="grid grid-cols-4 gap-2 px-5 py-3 border-b border-border bg-background/5">
      {renderSignal('MACD', lastMacd.toFixed(2), macdSignal, macdColor)}
      {renderSignal('RSI(14)', lastRsi.toFixed(1), rsiSignal, rsiColor)}
      {renderSignal('KDJ', `${lastK.toFixed(1)}/${lastJ.toFixed(1)}`, kdjSignal, kdjColor)}
      {renderSignal('BOLL', lastClose.toFixed(2), bollSignal, bollColor)}
    </div>
  );
});


export const PredictionPanel: React.FC<PredictionPanelProps> = ({
  stockCode,
  initialData,
  onPriceUpdate,
  onForecastUpdate,
  initialAiJudgment,
  signalAttribution,
}) => {
  const [params,       setParams]       = useState<PredictionParams>(DEFAULT_PARAMS);
  const [cacheSession, setCacheSession] = useState(() => forecastCacheSession());
  useEffect(() => {
    const timer = window.setInterval(() => {
      const next = forecastCacheSession();
      setCacheSession((current) => current === next ? current : next);
    }, 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const cacheScope = React.useMemo(
    () => `${forecastCacheScope(params)}:${cacheSession}`,
    [params, cacheSession],
  );
  const cachedForecast = React.useMemo(
    () => loadForecastCache<ForecastResponse>(stockCode, cacheScope),
    [stockCode, cacheScope],
  );
  const [loading,      setLoading]      = useState(false);
  const [bgLoading,    setBgLoading]    = useState(false);
  const [error,        setError]        = useState<string | null>(null);
  const [data,         setData]         = useState<ForecastResponse | null>(() => cachedForecast);
  const [aiJudgment,   setAiJudgment]   = useState<string | null>(
    () => initialAiJudgment || cachedForecast?.aiJudgment || null,
  );
  const [showAdv,      setShowAdv]      = useState(false);
  const [showT0,       setShowT0]       = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isMobile,     setIsMobile]     = useState(window.innerWidth < 768);
  const [chartHeight,  setChartHeight]  = useState(window.innerWidth < 768 ? 450 : 600);
  
  // 周期切换
  const [selectedPeriod, setSelectedPeriod] = useState<KLinePeriod>('day');
  const [intradayData, setIntradayData] = useState<any[]>([]);
  const [fastHistoricalData, setFastHistoricalData] = useState<any[]>([]);
  
  // 量化指标与图层开关 (Control Panel)
  const [showMA, setShowMA] = useState(true);
  const [showFunnel, setShowFunnel] = useState(true);
  const [showPrediction, setShowPrediction] = useState(true);
  const [showMACD, setShowMACD] = useState(false);
  const [showRSI, setShowRSI] = useState(false);
  const [showKDJ, setShowKDJ] = useState(false);
  const [showBOLL, setShowBOLL] = useState(false);
  // 分时做T信号参数（localStorage 持久化，可自定义）
  const [t0Params, setT0Params] = useState<T0SignalParams>(loadT0SignalParams);
  useEffect(() => {
    try { localStorage.setItem(T0_PARAMS_KEY, JSON.stringify(t0Params)); } catch { /* ignore */ }
  }, [t0Params]);

  // 做T到价提醒开关 + 站内浮窗 + 去重记录
  const [t0AlertEnabled, setT0AlertEnabled] = useState<boolean>(loadT0AlertEnabled);
  const [t0Toast, setT0Toast] = useState<{ type: 'B' | 'S'; text: string; reasons?: string[] } | null>(null);
  const t0AlertedRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    try { localStorage.setItem(T0_ALERT_KEY, t0AlertEnabled ? '1' : '0'); } catch { /* ignore */ }
  }, [t0AlertEnabled]);
  useEffect(() => {
    if (!t0Toast) return;
    const timer = window.setTimeout(() => setT0Toast(null), 6000);
    return () => window.clearTimeout(timer);
  }, [t0Toast]);

  const { notificationsEnabled } = useUIStore();
  const { isT0: isTrackedT0, toggleT0 } = useT0Store();
  const isTracked = isTrackedT0(stockCode);

  // 用于丢弃过期响应的请求序号（解决竞态：慢请求后返回覆盖快请求结果）
  const requestGenRef = useRef(0);
  // 上一个 stockCode，用于在 stockCode 变化时清空旧数据（避免旧股 K 线/摘要/分时残留）
  const prevStockCodeRef = useRef<string | null>(null);
  // 保存最新 params 的 ref，供不随 params 更新的闭包读取最新值
  const paramsRef = useRef(params);
  useEffect(() => { paramsRef.current = params; }, [params]);
  // MA5 策略快照最新值（供 fetchPrediction 透传后端协调注入；避免 useCallback 闭包旧值）
  const strategyRef = useRef<MA5StrategyResult | null>(null);

  // 实时行情 Hook：非历史快照时才启用轮询
  const isHistoricalSnapshot = React.useMemo(() => {
    if (!initialData?.historical_data?.length) return false;
    const lastBar = initialData.historical_data[initialData.historical_data.length - 1];
    if (!lastBar?.date) return false;
    
    const todayStr = getTodayInShanghai().substring(0, 10);
    const snapStr = typeof lastBar.date === 'string' ? lastBar.date.substring(0, 10) : '';
    return snapStr && snapStr < todayStr;
  }, [initialData]);

  // 实时行情 Hook：非历史快照时才启用轮询
  const { quote: realtimeQuote } = useRealtimeQuote(stockCode, { enabled: !isHistoricalSnapshot });
  const realtimeQuoteRef = useRef(realtimeQuote);
  useEffect(() => { realtimeQuoteRef.current = realtimeQuote; }, [realtimeQuote]);

  // 当实时行情到达时，立即同步价格给父组件（不等待 Kronos 预测完成）
  useEffect(() => {
    if (!isHistoricalSnapshot && realtimeQuote?.price && realtimeQuote.price > 0) {
      onPriceUpdate?.(realtimeQuote.price, realtimeQuote.changePct ?? undefined);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [realtimeQuote?.price, realtimeQuote?.changePct]);

  // 获取分时数据
  useEffect(() => {
    if (selectedPeriod === 'day') return;
    // 竞态守卫：快速切换周期时丢弃过期响应，避免旧周期数据覆盖新周期
    let cancelled = false;
    klineApi.getMultiPeriodKLine(stockCode, {
      periods: [selectedPeriod],
      withAnnotations: false,
      fast: true,
    })
      .then(res => {
        if (cancelled) return;
        const p = res.periods.find(x => x.period === selectedPeriod);
        if (p) {
          setIntradayData(p.bars);
        }
      })
      .catch(err => { if (!cancelled) console.error(err); });
    return () => { cancelled = true; };
  }, [selectedPeriod, stockCode]);

  // 日线历史先走 fast 路径，避免 Kronos 推理、实时行情和筹码接口阻塞首屏。
  useEffect(() => {
    if (!stockCode) return;
    let cancelled = false;
    let revalidateTimer: number | undefined;
    const params = { periods: ['day'] as KLinePeriod[], withAnnotations: false, fast: true };
    const cached = klineApi.getCachedMultiPeriodKLine(stockCode, params);
    const cachedBars = cached?.periods.find((item) => item.period === 'day')?.bars;
    if (cachedBars?.length) {
      setFastHistoricalData(cachedBars);
    }
    const load = (skipCache = false) => {
      klineApi.getMultiPeriodKLine(stockCode, params, { skipCache })
        .then((response) => {
          if (cancelled) return;
          const period = response.periods.find((item) => item.period === 'day');
          if (period?.bars.length) setFastHistoricalData(period.bars);
          if (period?.isPartial && !revalidateTimer) {
            revalidateTimer = window.setTimeout(() => load(true), 10_000);
          }
        })
        .catch(() => { /* 预测响应仍可提供历史 K 线 */ });
    };
    load();
    return () => {
      cancelled = true;
      if (revalidateTimer) window.clearTimeout(revalidateTimer);
    };
  }, [stockCode]);

  // 页面隐藏且开启通知时，检测到买入信号立即推送（不打断用户浏览）
  useEffect(() => {
    if (document.hidden && notificationsEnabled) {
      const summary = data?.summary as ForecastResponse['summary'] & { direction?: string } | undefined;
      const dir = summary?.direction;
      const bullish = dir === 'up'
        || (!dir && (summary?.upRatio ?? 0) >= 65 && (summary?.predChangePct ?? 0) > 0)
        || /买入信号/.test(aiJudgment ?? '');
      if (bullish) {
        sendNotification(
          `${stockCode} 最新信号`,
          `检测到买入信号：${aiJudgment ?? '建议逢低买入，详情请查看预测面板'}`,
        );
      }
    }
  }, [data, aiJudgment, notificationsEnabled, stockCode]);

  // 全屏及响应式高度动态计算
  useEffect(() => {
    const handleResize = () => {
      const mobile = window.innerWidth < 768;
      setIsMobile(mobile);
      if (isFullscreen) {
        setChartHeight(window.innerHeight - 56);
      } else {
        setChartHeight(mobile ? 450 : 600);
      }
    };
    handleResize();
    window.addEventListener('resize', handleResize);
    
    if (isFullscreen) {
      document.body.style.overflow = 'hidden';
    } else {
      document.body.style.overflow = '';
    }
    
    return () => {
      window.removeEventListener('resize', handleResize);
      document.body.style.overflow = '';
    };
  }, [isFullscreen]);

  /**
   * 发起预测请求。
   * @param predLen 预测天数
   * @param isBackground 是否为后台刷新（不显示全局遮罩）
   * @param retryCount 当前重试次数
   */
  const fetchPrediction = useCallback(async (predLen?: number, isBackground = false, retryCount = 0) => {
    // 记录本次请求的 generation，并立即递增全局序号
    const myGen = ++requestGenRef.current;
    const p = paramsRef.current;
    const effectivePredLen = predLen ?? p.predLen;

    if (isBackground) {
      setBgLoading(true);
    } else {
      setLoading(true);
    }
    
    // 如果是第一次后台请求出错正在重试，不清除错误提示，以保持 "正在重试" 的展示
    if (!isBackground || retryCount === 0) {
      setError(null);
    }
    
    try {
      const result = await analysisApi.forecast({
        stockCode,
        lookback:        p.lookback,
        predLen:         effectivePredLen,
        modelType:       p.modelType,
        temperature:     p.temperature,
        topP:            p.topP,
        sampleCount:     p.sampleCount,
        applyPriceLimit: p.applyPriceLimit,
        ma5Strategy: strategyRef.current ? {
          entryStatus:         strategyRef.current.entryStatus,
          entryReason:         strategyRef.current.entryReason,
          ma5BiasPct:          strategyRef.current.ma5BiasPct,
          consecutiveBelowMA5: strategyRef.current.consecutiveBelowMA5,
        } : undefined,
      }, { silent: isBackground });
      // 如果在等待期间有更新的请求发出，丢弃本次过期结果
      if (myGen !== requestGenRef.current) return;
      if (result.success) {
        setData(result);
        saveForecastCache(
          stockCode,
          result,
          forecastCacheScope({ ...p, predLen: effectivePredLen }),
        );
        if (result.aiJudgment) {
          setAiJudgment(result.aiJudgment);
        }
        // 同步实时最新收盘价给父组件
        if (result.summary?.lastClose && result.summary.lastClose > 0) {
          const latestChangePct = realtimeQuoteRef.current?.changePct ?? undefined;
          onPriceUpdate?.(result.summary.lastClose, latestChangePct);
        }
        if (result.summary) {
          onForecastUpdate?.(result.summary, result.nextTradingDate);
        }
        if (isBackground) setError(null); // 后台刷新成功，清除可能存在的重试提示
      } else {
        const errMsg = result.error || '获取预测失败，请检查股票代码或稍后重试';
        if (isBackground && retryCount < 3) {
          setError(`数据更新失败，正在尝试重新连接 (${retryCount + 1}/3)...`);
          setTimeout(() => void fetchPrediction(predLen, true, retryCount + 1), 3000);
          return;
        }
        setError(errMsg);
        // 后台刷新失败仅面板内提示，不弹全局弹窗打扰（手动操作失败才弹）
        if (!isBackground) {
          useGlobalAlertStore.getState().showAlert('network_error', undefined);
        }
      }
    } catch (err: unknown) {
      if (myGen !== requestGenRef.current) return;
      const errMsg = err instanceof Error ? err.message : '网络错误，无法连接预测服务';
      if (isBackground && retryCount < 3) {
        setError(`网络异常，正在尝试重新连接 (${retryCount + 1}/3)...`);
        setTimeout(() => void fetchPrediction(predLen, true, retryCount + 1), 3000);
        return;
      }
      setError(errMsg);
      // 后台刷新失败仅面板内提示，不弹全局弹窗打扰（手动操作失败才弹）
      if (!isBackground) {
        useGlobalAlertStore.getState().showAlert('network_error', undefined);
      }
    } finally {
      if (myGen === requestGenRef.current) {
        if (isBackground) {
          setBgLoading(false);
        } else {
          setLoading(false);
        }
      }
    }
  }, [stockCode, onPriceUpdate, onForecastUpdate]);

  useEffect(() => {
    // 切换个股：立即清空前一个股的状态，避免旧 K 线/摘要/分时数据与新股票信息粘连
    const prevCode = prevStockCodeRef.current;
    if (prevCode !== null && prevCode !== stockCode) {
      const cached = loadForecastCache<ForecastResponse>(stockCode, cacheScope);
      setData(cached);
      setAiJudgment(cached?.aiJudgment || null);
      setError(null);
      setIntradayData([]);
      setFastHistoricalData([]);
      setSelectedPeriod('day');
      t0AlertedRef.current = new Set();
      // 递增请求序号，丢弃旧股在途请求的过期响应
      requestGenRef.current++;
    }
    prevStockCodeRef.current = stockCode;
    // 优先使用本地快照数据，极速呈现
    if (initialData?.success) {
      const mapped: ForecastResponse = {
        success:        initialData.success,
        stockCode:      initialData.stock_code,
        modelType:      initialData.model_type,
        historicalData: initialData.historical_data,
        predictedData:  initialData.predicted_data,
        nextTradingDate: (initialData as any).next_trading_date,
        asOfDate: initialData.as_of_date,
        generatedAt: initialData.generated_at,
        summary: initialData.summary ? {
          lastClose:               initialData.summary.last_close               ?? 0,
          predFinalClose:          initialData.summary.pred_final_close          ?? 0,
          predChangePct:           initialData.summary.pred_change_pct           ?? 0,
          predMaxClose:            initialData.summary.pred_max_close            ?? 0,
          predMinClose:            initialData.summary.pred_min_close            ?? 0,
          upDays:                  initialData.summary.up_days                   ?? 0,
          downDays:                initialData.summary.down_days                 ?? 0,
          upRatio:                 initialData.summary.up_ratio                  ?? 0,
          // 修复 #7 P1：补全漏掉的 6 个 summary 字段，direction 缺失导致决策信号无法用后端判据
          direction:               initialData.summary.direction as 'up' | 'down' | 'range' | undefined,
          nextDayGapPct:           initialData.summary.next_day_gap_pct,
          maxIntradayAmplitudePct: initialData.summary.max_intraday_amplitude_pct,
          confidence:              initialData.summary.confidence,
          dispersionPct:           initialData.summary.dispersion_pct,
          reliableHorizon:         (initialData.summary as any).reliable_horizon,
          expectedProfitRatio:     (initialData.summary as any).expected_profit_ratio,
          dataSource:              (initialData.summary as any).data_source,
          directionRevised:        (initialData.summary as any).direction_revised,
          directionReviseReason:   (initialData.summary as any).direction_revise_reason ?? null,
          nextDayOpen:              initialData.summary.next_day_open,
          nextDayHigh:              initialData.summary.next_day_high,
          nextDayLow:               initialData.summary.next_day_low,
          nextDayClose:             initialData.summary.next_day_close,
          nextDayChangePct:         initialData.summary.next_day_change_pct,
          nextDayProbUp:            initialData.summary.next_day_prob_up,
          nextDayDirection:         initialData.summary.next_day_direction as 'up' | 'down' | 'range' | undefined,
          nextDayConfidence:        initialData.summary.next_day_confidence,
          nextDayConfidenceComponents: initialData.summary.next_day_confidence_components,
          nextDayAction:            initialData.summary.next_day_action as 'buy' | 'sell' | 'hold' | undefined,
          nextDayActionLabel:       initialData.summary.next_day_action_label,
          nextDayActionReason:      initialData.summary.next_day_action_reason,
          nextDayRangeLow:          initialData.summary.next_day_range_low,
          nextDayRangeHigh:         initialData.summary.next_day_range_high,
          nextDayConsensusScore:    initialData.summary.next_day_consensus_score,
          nextDayDataQualityScore:  initialData.summary.next_day_data_quality_score,
          pathCalibrated:           initialData.summary.path_calibrated,
          pathCalibrationFactor:    initialData.summary.path_calibration_factor,
          bullBearRatio:            initialData.summary.bull_bear_ratio,
          bullScore:                initialData.summary.bull_score,
          bearScore:                initialData.summary.bear_score,
          confidenceComponents:     initialData.summary.confidence_components,
          horizonProfile:           initialData.summary.horizon_profile,
          horizonForecasts:         initialData.summary.horizon_forecasts,
          intervalWidthPct:         initialData.summary.interval_width_pct,
          empiricalCalibration:    initialData.summary.empirical_calibration,
          dataFreshness:            initialData.summary.data_freshness,
        } : undefined,
        // 修复 #8 P1：补全 quality 对象映射，快照阶段质检面板不再为空
        quality:        (initialData as any).quality ?? undefined,
        aiJudgment:     initialData.ai_judgment,
        engineTier:     (initialData as any).engine_tier,
        engineSignal:   (initialData as any).engine_signal,
        degradedReason: (initialData as any).degraded_reason,
      };
      setData(mapped);
      if (initialData.ai_judgment) {
        setAiJudgment(initialData.ai_judgment);
      } else if (initialAiJudgment) {
        setAiJudgment(initialAiJudgment);
      }
      setError(null);
    } else if (initialAiJudgment) {
      setAiJudgment(initialAiJudgment);
    }
    // 自动在后台触发刷新
    if (stockCode) {
      void fetchPrediction(undefined, Boolean(cachedForecast || data));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stockCode]);

  // 日线全局实时刷新逻辑
  useEffect(() => {
    if (!stockCode) return;
    // 保持盘中 60 秒状态刷新；服务端 5 分钟结果缓存会吸收重复请求，
    // 只有缓存过期或参数变化时才重新执行 Kronos 推理。
    const REFRESH_INTERVAL = 60000;
    const timer = setInterval(() => {
      if (document.hidden) return;
      // 触发后台静默刷新，不打断用户当前操作
      void fetchPrediction(undefined, true);
    }, REFRESH_INTERVAL);
    return () => clearInterval(timer);
  }, [stockCode, fetchPrediction]);

  const summary     = data?.summary;
  const handleToggleMonitor = () => {
    const adding = !isTracked;
    toggleT0(stockCode);
    if (!adding || !summary) return;

    const direction = summary.nextDayActionLabel
      || (summary.direction === 'up' ? '看多' : summary.direction === 'down' ? '看空' : '震荡');
    const horizon3 = summary.horizonForecasts?.['3d'];
    const horizon5 = summary.horizonForecasts?.['5d'];
    const confidence = summary.confidence != null ? `${summary.confidence.toFixed(0)}%` : '--';
    void trackedPredictionsApi.addTrackedPrediction({
      code: stockCode,
      name: data?.stockName || (initialData as any)?.stock_name || stockCode,
      predictionPrice: Number(summary.lastClose || 0),
      predictionScore: Number(summary.confidence || 0),
      shortTermPrediction: `${params.predLen}日${direction}｜校准置信度${confidence}｜3日${horizon3?.changePct?.toFixed(2) ?? '--'}%`,
      midTermPrediction: horizon5 ? `5日${horizon5.changePct >= 0 ? '+' : ''}${horizon5.changePct.toFixed(2)}%` : '5日待预测',
      reason: `甲乙分析周期校准：证据分${summary.confidenceComponents?.evidenceScore?.toFixed(0) ?? '--'}，加权多空${summary.bullBearRatio?.toFixed(1) ?? '--'}，同步加入做T监控。`,
      screeningTag: '甲乙分析',
    }).catch(() => {});
  };
  // 优先使用实时行情价格，其次使用预测快照中的历史收盘价
  const currentPrice = realtimeQuote?.price ?? summary?.lastClose;
  const currentChangePct = realtimeQuote?.changePct;
  const isUp        = (summary?.predChangePct ?? 0) >= 0;
  const changeClass = isUp ? 'prediction-value-up' : 'prediction-value-down';
  const changeSign  = isUp ? '+' : '';

  // 提炼下一交易日直接交易动作（结果唯一：低吸/高抛/观望）
  // 修复 #5 P0：优先用后端 direction 枚举（up/down/range），fallback 阈值改 65/35，
  // 避免 predLen=5 时 upRatio 只有 {0,20,40,60,80,100} 六个离散值，
  // 阈值恰踩 60/40 边界，导致相邻两次采样逐秒翻转看涨↔看跌。
  const { decisionSignal, decisionReason } = React.useMemo(() => {
    let decisionSignal = { label: '震荡观望', color: 'text-gray-500 bg-gray-500/10 border-gray-500/20', icon: '➖' };
    let decisionReason = '市场多空分歧，暂无明确方向';
    if (summary) {
      const nextDayAction = summary.nextDayAction;
      if (nextDayAction === 'buy') {
        return {
          decisionSignal: { label: '逢低买入', color: 'text-red-500 bg-red-500/10 border-red-500/20', icon: '🚀' },
          decisionReason: summary.nextDayActionReason || '次日模型与技术面形成共振，等待回踩确认后低吸',
        };
      }
      if (nextDayAction === 'sell') {
        return {
          decisionSignal: { label: '逢高抛出', color: 'text-green-500 bg-green-500/10 border-green-500/20', icon: '⚠️' },
          decisionReason: summary.nextDayActionReason || '次日风险占优，反弹至压力位优先控制仓位',
        };
      }
      if (nextDayAction === 'hold') {
        return {
          decisionSignal: { label: '震荡观望', color: 'text-gray-500 bg-gray-500/10 border-gray-500/20', icon: '➖' },
          decisionReason: summary.nextDayActionReason || '次日方向不确定，等待开盘量价确认',
        };
      }

      const backendDir = (summary as any).direction as string | undefined;
      // 预测精准性专项：后端已按技术面共识校准方向，被降级的强方向不再给出买入/卖出结论
      const directionRevised = (summary as any).directionRevised === true
        || (summary as any).direction_revised === true;
      const reviseReason = (summary as any).directionReviseReason
        ?? (summary as any).direction_revise_reason
        ?? '';
      const isBullish = !directionRevised && (backendDir === 'up'
        || (!backendDir && summary.upRatio >= 65 && summary.predChangePct > 0));
      const isBearish = !directionRevised && (backendDir === 'down'
        || (!backendDir && (summary.upRatio <= 35 || summary.predChangePct < -2)));

      if (directionRevised) {
        decisionSignal = { label: '震荡观望', color: 'text-gray-500 bg-gray-500/10 border-gray-500/20', icon: '➖' };
        decisionReason = reviseReason
          ? `方向信号被技术面共识否决：${reviseReason}（AI 仅供参考）`
          : '方向信号与多因子技术面共振不足，降级观望（AI 仅供参考）';
      } else if (isBullish) {
        decisionSignal = { label: '逢低买入', color: 'text-red-500 bg-red-500/10 border-red-500/20', icon: '🚀' };
        decisionReason = `预测胜率高达 ${summary.upRatio}%，存在上行空间`;
      } else if (isBearish) {
        decisionSignal = { label: '逢高抛出', color: 'text-green-500 bg-green-500/10 border-green-500/20', icon: '⚠️' };
        decisionReason = `下行风险较大，建议规避防守`;
      }
      if (aiJudgment?.includes('持续净流入')) {
        decisionReason = '主力资金流入，趋势向好';
      } else if (aiJudgment?.includes('净流出')) {
        decisionReason = '主力资金流出，抛压明显';
      }
    }
    return { decisionSignal, decisionReason };
  }, [summary, aiJudgment]);

  // 计算 MA5 核心策略状态 (如果是分时图则不计算 MA5 策略状态，因为 MA5 策略基于日线)
  let baseHistoricalData = selectedPeriod === 'day'
    ? (data?.historicalData?.length ? data.historicalData : fastHistoricalData)
    : intradayData;
  const displayPredictedData = React.useMemo(
    () => {
      if (selectedPeriod !== 'day') return [];

      const predicted = data?.predictedData ?? [];
      const history = data?.historicalData?.length ? data.historicalData : fastHistoricalData;
      const lastHistoryDate = history
        ?.map((bar) => String(bar.date ?? '').slice(0, 10))
        .filter(Boolean)
        .sort()
        .at(-1);
      const onlyFutureBars = lastHistoryDate
        ? predicted.filter((bar) => String(bar.date ?? '').slice(0, 10) > lastHistoryDate)
        : predicted;
      const requestedLen = Math.max(1, Math.trunc(Number(params.predLen) || DEFAULT_PARAMS.predLen));
      const completeFutureWindow = onlyFutureBars.slice(0, requestedLen);
      if (!lastHistoryDate || completeFutureWindow.length >= requestedLen) {
        return completeFutureWindow;
      }

      const futureDates = buildFutureTradingDates(
        lastHistoryDate,
        requestedLen,
        data?.nextTradingDate,
      );
      const sourceBars = predicted.slice(0, requestedLen);
      return futureDates
        .map((date, index) => sourceBars[index] ? { ...sourceBars[index], date } : { date } as ForecastKLineBar);
    },
    [
      selectedPeriod,
      data,
      fastHistoricalData,
      params.predLen,
    ],
  );
  
  if (baseHistoricalData && baseHistoricalData.length > 0 && realtimeQuote?.price) {
    const bars = [...baseHistoricalData];
    const lastBar = { ...bars[bars.length - 1] };
    
    // 修复 #11 P1：改用 tradeDate（交易日期）而非 updatedAt（服务端当前时间），
    // 避免盘前 08:30 updatedAt 已是今天，但 lastBar.date 为昨日，导致 shouldUpdate=false
    const quoteDate = (realtimeQuote as any).tradeDate || realtimeQuote.updatedAt?.split('T')[0];
    const shouldUpdate = selectedPeriod !== 'day' ||
      (quoteDate && lastBar.date?.startsWith(quoteDate));
      
    if (shouldUpdate) {
      const newClose = realtimeQuote.price ?? (lastBar.close || 0);
      lastBar.close = newClose;
      lastBar.high = Math.max(lastBar.high || newClose, newClose);
      lastBar.low = Math.min(lastBar.low || newClose, newClose);
      if (realtimeQuote.volume) lastBar.volume = realtimeQuote.volume;
      bars[bars.length - 1] = lastBar;
    }
    baseHistoricalData = bars as any;
  }
  
  const displayHistoricalData = baseHistoricalData;

  // 分时做T信号：仅在分时周期计算，随行情刷新实时重算（<3s 内更新）
  const t0Signals = React.useMemo(() => {
    if (selectedPeriod !== '1min' || !displayHistoricalData || displayHistoricalData.length === 0) return [];
    const bars = normalizeKLineBars(displayHistoricalData, '1min') as any[];
    return calcIntradayT0Signals(bars, t0Params);
  }, [selectedPeriod, displayHistoricalData, t0Params]);

  // 分时做T历史回测：信号后 5 分钟收益统计（验证过去交易时段信号有效性）
  const t0Backtest = React.useMemo(() => {
    if (selectedPeriod !== '1min' || !displayHistoricalData || displayHistoricalData.length === 0) return null;
    const bars = normalizeKLineBars(displayHistoricalData, '1min') as any[];
    return backtestIntradayT0Signals(bars, t0Params, 5);
  }, [selectedPeriod, displayHistoricalData, t0Params]);

  // 实时动态状态：基于最新分时K线（含实时价）判定当前是否可 B/S 操作，随行情 3s 刷新
  const t0LiveStatus = React.useMemo<T0LiveStatus | null>(() => {
    if (selectedPeriod !== '1min' || !displayHistoricalData || displayHistoricalData.length === 0) return null;
    const bars = normalizeKLineBars(displayHistoricalData, '1min') as any[];
    return getT0LiveStatus(bars, t0Params);
  }, [selectedPeriod, displayHistoricalData, t0Params]);

  // 日线预测K线前瞻信号：Kronos 预测区间的 预B/预S 点位（用于到价提醒与图表标注）
  const t0Predicted = React.useMemo(() => {
    if (selectedPeriod !== 'day') return { predicted: [] as T0TradeSignal[], all: [] as T0TradeSignal[] };
    const hist = (displayHistoricalData ?? []) as any[];
    const pred = (displayPredictedData ?? []) as any[];
    if (hist.length === 0 || pred.length === 0) return { predicted: [], all: [] };
    return findPredictedT0Signals(
      normalizeKLineBars(hist, 'day') as any[],
      normalizeKLineBars(pred, 'day') as any[],
      t0Params,
    );
  }, [selectedPeriod, displayHistoricalData, displayPredictedData, t0Params]);

  // 到价提醒：实时价进入预测点位/实时满足条件 → 站内浮窗 + 系统通知（每个信号只提醒一次）
  useEffect(() => {
    if (!t0AlertEnabled) return;
    const price = realtimeQuote?.price;
    if (!price || price <= 0) return;

    const pushAlert = (type: 'B' | 'S', text: string, reasons?: string[]) => {
      const key = `${stockCode}:${type}:${Math.round(price * 100)}:${Date.now()}`;
      if (t0AlertedRef.current.has(key)) return;
      t0AlertedRef.current.add(key);
      if (t0AlertedRef.current.size > 200) {
        t0AlertedRef.current = new Set(Array.from(t0AlertedRef.current).slice(-100));
      }
      setT0Toast({ type, text, reasons });
      if (notificationsEnabled) {
        sendNotification(
          `${stockCode} 做T提醒`,
          `${text}（AI 仅供参考）`,
        );
      }
    };

    // 1) 预测K线点位：价格进入触发价 ±0.35% 区间即提示
    t0Predicted.predicted.forEach((sig) => {
      if (sig.score < t0Params.minScore) return;
      const ratio = Math.abs(price - sig.price) / sig.price;
      if (ratio > 0.0035) return;
      const isBuy = sig.type === 'BUY';
      pushAlert(
        isBuy ? 'B' : 'S',
        `${stockCode} 到预测${isBuy ? 'B' : 'S'}点 ${sig.price.toFixed(2)}元，可考虑${isBuy ? '低吸' : '高抛'}`,
        sig.reasons,
      );
    });

    // 2) 分时实时状态：条件实时满足即提示（动态提示而非事后报结果）
    if (t0LiveStatus && t0LiveStatus.action !== 'WAIT' && t0LiveStatus.score >= t0Params.minScore) {
      const isBuy = t0LiveStatus.action === 'B';
      pushAlert(
        isBuy ? 'B' : 'S',
        `${stockCode} 现价 ${price.toFixed(2)}元，满足${isBuy ? '低吸（B）' : '高抛（S）'}条件`,
        t0LiveStatus.reasons,
      );
    }
  }, [t0AlertEnabled, realtimeQuote?.price, t0Predicted.predicted, t0LiveStatus, t0Params.minScore, stockCode, notificationsEnabled]);

  // 图表做T标记：分时=真实信号；日线=预测点位（预B/预S）
  const t0ChartSignals = selectedPeriod === '1min' ? t0Signals : t0Predicted.predicted;
  
  // MA5 策略为 O(n) 扫描，且入参 map 会新建数组；仅在展示数据引用变化时重算
  const strategy = React.useMemo(() => {
    if (selectedPeriod !== 'day' || !displayHistoricalData || displayHistoricalData.length === 0) return null;
    return calcMA5Strategy(displayHistoricalData.map((d: any) => ({ ...d, date: d.date || d.time })) as any);
  }, [selectedPeriod, displayHistoricalData]);
  // 同步最新策略到 ref，供后台刷新请求透传后端协调注入
  strategyRef.current = strategy;

  // 量化信号矩阵入参：派生数组引用稳定化，配合 QuantSignalMatrix 的 React.memo
  // 避免父组件每次重渲染都新建数组、触发 4 次全量指标重算
  const signalMatrixData = React.useMemo(() => {
    if (!data?.historicalData || data.historicalData.length === 0) return null;
    return data.historicalData.map(d => ({ ...d, time: d.date })) as any as KLineData[];
  }, [data]);
  const renderChartArea = () => (
    <div className={`relative flex-1 w-full h-full flex flex-col`}>
      {/* 极简图层控制台 (Toolbar) */}
      <div className="flex items-center gap-1.5 sm:gap-2 px-3 py-2 bg-card/50 border-b border-border/50 text-[11px] sm:text-xs overflow-x-auto whitespace-nowrap [&::-webkit-scrollbar]:hidden [-ms-overflow-style:none] [scrollbar-width:none]">
        <span className="text-muted-text font-medium shrink-0">周期:</span>
        <button onClick={() => setSelectedPeriod('day')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === 'day' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>日K</button>
        <button onClick={() => setSelectedPeriod('1min')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === '1min' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>分时</button>
        <button onClick={() => setSelectedPeriod('5min')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === '5min' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>5分</button>
        <button onClick={() => setSelectedPeriod('15min')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === '15min' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>15分</button>
        <button onClick={() => setSelectedPeriod('60min')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === '60min' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>60分</button>
        
        <div className="w-px h-3 bg-border mx-1 shrink-0"></div>
        <span className="text-muted-text font-medium shrink-0">图层:</span>
        <button onClick={() => setShowMA(!showMA)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showMA ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>均线</button>
        {selectedPeriod === 'day' && (
          <>
            <button onClick={() => setShowPrediction(!showPrediction)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showPrediction ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>预测 K线</button>
            <button onClick={() => setShowFunnel(!showFunnel)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showFunnel ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>置信漏斗</button>
          </>
        )}
        <div className="w-px h-3 bg-border mx-1 shrink-0"></div>
        <button onClick={() => setShowMACD(!showMACD)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showMACD ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>MACD</button>
        <button onClick={() => setShowRSI(!showRSI)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showRSI ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>RSI</button>
      </div>

      {/* 下一交易日操盘建议 + MA5 参数 合并模块（单一卡片，不遮挡K线图） */}
      {!loading && summary && (
        <NextTradingDayAdvice
          decisionSignal={decisionSignal}
          decisionReason={decisionReason}
          nextTradingDate={data?.nextTradingDate}
          ma5BiasPct={strategy?.ma5BiasPct ?? null}
          consecutiveBelowMA5={strategy?.consecutiveBelowMA5 ?? 0}
          globalMarketImpact={signalAttribution?.global_market_impact}
          macroRiskAlignment={signalAttribution?.macro_risk_alignment}
        />
      )}

      {/* 做T信号面板：分时=实时动态+B买/S卖；日线=预测点位（预B/预S）+ 到价提醒 */}
      {(selectedPeriod === '1min' || (selectedPeriod === 'day' && t0Predicted.predicted.length > 0)) && (
        <T0SignalPanel
          signals={t0Signals}
          backtest={t0Backtest}
          params={t0Params}
          onParamsChange={setT0Params}
          liveStatus={t0LiveStatus}
          predictedSignals={t0Predicted.predicted}
          predictionSummary={summary}
          quotePrice={realtimeQuote?.price ?? null}
          alertEnabled={t0AlertEnabled}
          onToggleAlert={setT0AlertEnabled}
        />
      )}

      <div className="relative flex-1">
        {loading && !displayHistoricalData?.length && (
          <div className="absolute inset-0 z-10 flex items-center justify-center rounded-lg bg-card/70 backdrop-blur-[2px]">
            <div className="flex items-center gap-2.5 rounded-full border border-border bg-card px-4 py-2 text-sm text-muted-text shadow-sm">
              <RefreshCw className="h-4 w-4 animate-spin text-primary" />
              正在推理预测…
            </div>
          </div>
        )}
        
        <MultiPeriodKLineChart
          stockCode={stockCode}
          periods={[]}
          activePeriod={selectedPeriod}
          historicalData={normalizeKLineBars(displayHistoricalData ?? [], selectedPeriod) as any}
          predictedData={normalizeKLineBars(displayPredictedData ?? [], selectedPeriod) as any}
          height={Math.max(chartHeight - 45, 300)} // 减去Toolbar高度
          cnColorMode={true}
          showMA={showMA}
          showFunnel={showFunnel}
          showPrediction={showPrediction}
          showMACD={showMACD}
          showRSI={showRSI}
          showKDJ={showKDJ}
          showBOLL={showBOLL}
          showCrosshairSync={true}
          t0Signals={t0ChartSignals}
          predLen={params.predLen}
          stockName={data?.stockName || (initialData as any)?.stock_name || stockCode}
        />

        {/* 做T到价提醒浮窗（不遮挡K线图，6秒自动消失） */}
        {t0Toast && (
          <div
            className={`fixed bottom-20 right-3 z-[95] max-w-[280px] rounded-xl border px-3 py-2 shadow-lg backdrop-blur-sm ${
              t0Toast.type === 'B'
                ? 'border-green-500/40 bg-green-500/10 text-green-400'
                : 'border-red-500/40 bg-red-500/10 text-red-400'
            }`}
          >
            <div className="flex items-center gap-1.5 text-xs font-bold">
              {t0Toast.type === 'B' ? <TrendingUp className="w-3.5 h-3.5" /> : <TrendingDown className="w-3.5 h-3.5" />}
              <span>{t0Toast.type === 'B' ? '做T买点提醒（B）' : '做T卖点提醒（S）'}</span>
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
      </div>
    </div>
  );


  const renderFullscreenPortal = () => {
    if (!isFullscreen) return null;
    return createPortal(
      <div className="fixed inset-0 z-[100] bg-card flex flex-col overflow-hidden">
        <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-card/90 backdrop-blur-sm">
          <div className="font-semibold text-foreground tracking-wide">
            甲乙分析 K线预测
            <span className="ml-2 font-mono text-sm text-muted-text">{stockCode}</span>
            {isMobile && <span className="ml-3 text-xs text-muted-text font-normal">建议横屏查看</span>}
          </div>
          <button
            onClick={() => setIsFullscreen(false)}
            className="p-1.5 rounded-lg bg-background border border-border/60 text-muted-text hover:text-foreground transition-colors"
            aria-label="关闭全屏"
          >
            <Minimize2 className="w-4 h-4" />
          </button>
        </div>
        {renderChartArea()}
      </div>,
      document.body
    );
  };

  return (
    <div className="mt-6 rounded-xl border border-border bg-card overflow-hidden animate-slide-in-up">

      {/* ── 标题栏 ──────────────────────────────────────── */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 sm:px-5 py-2.5 sm:py-3 border-b border-border bg-card/50">
        <div className="flex items-center gap-1.5 sm:gap-2 flex-shrink-0 min-w-0">
          <span className="text-[13px] sm:text-sm font-semibold text-foreground tracking-wide whitespace-nowrap">
            甲乙分析 K线未来 {params.predLen} 个交易日预测
          </span>
          {data && (
            <>
              {data.engineTier ? (
                <span className={`inline-flex items-center px-1.5 py-0.5 rounded border text-[9px] font-bold whitespace-nowrap ${
                  TIER_META[data.engineTier]?.className ?? 'bg-muted/40 text-muted-text border-border/30'
                }`}>
                  {TIER_META[data.engineTier]?.label ?? data.engineTier}
                </span>
              ) : null}
              {data.engineSignal?.score != null && (
                <span
                  aria-label={`本系统引擎 v3.x 信号：${data.engineSignal.score} 分 ${data.engineSignal.actionCn ?? ''}（${data.engineSignal.bias ?? ''}）· 情绪高潮旗标 ${data.engineSignal.climaxFlags ?? 0}/4（${data.engineSignal.climaxDetail ?? '无'}）· 周线 ${data.engineSignal.weeklyTrend ?? '未知'}`}
                  className="inline-flex items-center px-1.5 py-0.5 rounded border border-violet-500/25 bg-violet-500/10 text-violet-500 text-[9px] font-bold whitespace-nowrap"
                >
                  引擎 {data.engineSignal.score} {data.engineSignal.actionCn ?? ''} · 高潮 {data.engineSignal.climaxFlags ?? 0}/4
                </span>
              )}
              <span className="text-[9px] sm:text-[10px] text-muted-text font-mono truncate max-w-[60px] sm:max-w-none hidden xs:inline-block">
                {data.modelType ?? params.modelType}
              </span>
            </>
          )}
        </div>
          <div className="flex items-center gap-1 mr-1">
            {([3, 5, 7] as const).map((days) => (
              <Button
                key={days}
                onClick={() => {
                  const preset = HORIZON_PRESETS[days] ?? {};
                  paramsRef.current = { ...paramsRef.current, ...preset, predLen: days };
                  setParams((p) => ({ ...p, ...preset, predLen: days }));
                  void fetchPrediction(days);
                }}
                disabled={loading}
                variant={params.predLen === days ? 'primary' : 'secondary'}
                size="sm"
                className="px-2 text-[10px] sm:text-xs h-6 sm:h-7 min-w-[32px]"
              >
                {days}日
              </Button>
            ))}
          </div>
          <Button
            onClick={() => setShowT0((v) => !v)}
            variant={showT0 ? 'secondary' : 'outline'}
            size="sm"
            className="whitespace-nowrap px-2 sm:px-3 text-[10px] sm:text-xs h-6 sm:h-7"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            做T
          </Button>
          <button
            onClick={handleToggleMonitor}
            className={`whitespace-nowrap px-2 sm:px-3 text-[10px] sm:text-xs h-6 sm:h-7 rounded-lg border transition-colors ${
              isTracked
                ? 'border-orange-500/40 bg-orange-500/10 text-orange-500 font-semibold hover:bg-orange-500/15'
                : 'border-border/60 bg-card/80 text-muted-text hover:text-foreground hover:border-orange-500/30'
            }`}
            aria-pressed={isTracked}
            title={
              summary
                ? `${params.predLen}日预测置信度 ${summary.confidence?.toFixed(0) ?? '--'}%，加入后自动联动预B/预S做T提醒`
                : `加入监控并启用${params.predLen}日预测与做T点位联动`
            }
          >
            {isTracked ? '已加监控' : '+入监控'}
          </button>
          <button
            className="flex items-center gap-0.5 text-[11px] sm:text-xs text-muted-text hover:text-foreground transition-colors whitespace-nowrap"
            onClick={() => setShowAdv((v) => !v)}
            aria-expanded={showAdv}
            aria-label={showAdv ? '收起参数' : '展开高级参数'}
          >
            {showAdv ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
            {showAdv ? '收起' : '高级'}
          </button>
          <button
            onClick={() => setIsFullscreen(!isFullscreen)}
            className="flex items-center gap-1 px-2 py-1 text-[11px] sm:text-xs rounded-lg border border-border/60 bg-card/80 text-muted-text hover:text-foreground transition-colors shadow-sm"
            aria-label={isFullscreen ? '退出全屏' : '全屏显示'}
          >
            {isFullscreen ? <Minimize2 className="w-3.5 h-3.5" /> : <Maximize2 className="w-3.5 h-3.5" />}
            {isFullscreen ? '退出' : '全屏'}
          </button>
          <Button
            onClick={() => void fetchPrediction()}
            disabled={loading}
            variant="primary"
            size="sm"
            className="whitespace-nowrap px-2 sm:px-3 text-[11px] sm:text-xs h-7 sm:h-8"
          >
            {loading ? (
              <>
                <RefreshCw className="mr-1 h-3.5 w-3.5 animate-spin" />
                预测中…
              </>
            ) : bgLoading ? (
              <>
                <RefreshCw className="mr-1 h-3.5 w-3.5 animate-spin text-white/80" />
                同步中…
              </>
            ) : (
              <>
                <RefreshCw className="mr-1 h-3.5 w-3.5" />
                预测走势
              </>
            )}
          </Button>
        </div>

      {/* ── 参数区（可折叠，带动画） ─────────────────── */}
      <div
        aria-hidden={!showAdv}
        inert={!showAdv}
        style={{
          maxHeight:  showAdv ? '560px' : '0',
          overflow:   'hidden',
          transition: 'max-height 0.32s cubic-bezier(0.4, 0, 0.2, 1)',
        }}
      >
        {/* 基础参数行 */}
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3 px-5 py-3.5 border-b border-border text-sm bg-background/40">
          <label className="flex items-center gap-2 text-muted-text">
            模型：
            <select
              className="bg-card border border-border/70 focus:border-primary/50 focus:ring-1 focus:ring-primary/30 rounded-lg px-2.5 py-1.5 text-foreground text-sm outline-none transition-all shadow-sm cursor-pointer"
              value={params.modelType}
              onChange={(e) => setParams((p) => ({ ...p, modelType: e.target.value }))}
            >
              {MODEL_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </label>

          <label className="flex items-center gap-2 text-muted-text">
            历史K线：
            <input
              type="number" min={20} max={2048} step={50}
              className="w-20 bg-card border border-border/70 focus:border-primary/50 focus:ring-1 focus:ring-primary/30 rounded-lg px-2.5 py-1.5 text-foreground text-sm outline-none transition-all"
              value={params.lookback}
              onChange={(e) => setParams((p) => ({ ...p, lookback: Number(e.target.value) }))}
            />
          </label>

          <label className="flex items-center gap-2 text-muted-text">
            预测天数：
            <input
              type="number" min={1} max={500} step={1}
              className="w-20 bg-card border border-border/70 focus:border-primary/50 focus:ring-1 focus:ring-primary/30 rounded-lg px-2.5 py-1.5 text-foreground text-sm outline-none transition-all"
              value={params.predLen}
              onChange={(e) => setParams((p) => ({ ...p, predLen: Number(e.target.value) }))}
            />
          </label>

          <label className="flex items-center gap-2 text-muted-text cursor-pointer hover:text-foreground transition-colors">
            <input
              type="checkbox"
              className="w-4 h-4 rounded border-border/60 bg-card text-primary focus:ring-primary/50 focus:ring-offset-0 cursor-pointer accent-primary"
              checked={params.applyPriceLimit}
              onChange={(e) => setParams((p) => ({ ...p, applyPriceLimit: e.target.checked }))}
            />
            A股涨跌停限制
          </label>
        </div>

        {/* 高级参数行 */}
        <div className="flex flex-wrap gap-4 px-5 py-3 border-b border-border text-sm bg-background/20">
          <label className="flex items-center gap-1.5 text-muted-text">
            Temperature：
            <input
              type="number" min={0.1} max={2.0} step={0.1}
              className="w-16 bg-card border border-border/70 rounded-lg px-2 py-1 text-foreground text-sm outline-none focus:border-primary/50 transition-all"
              value={params.temperature}
              onChange={(e) => setParams((p) => ({ ...p, temperature: Number(e.target.value) }))}
            />
          </label>

          <label className="flex items-center gap-1.5 text-muted-text">
            Top-P：
            <input
              type="number" min={0.1} max={1.0} step={0.05}
              className="w-16 bg-card border border-border/70 rounded-lg px-2 py-1 text-foreground text-sm outline-none focus:border-primary/50 transition-all"
              value={params.topP}
              onChange={(e) => setParams((p) => ({ ...p, topP: Number(e.target.value) }))}
            />
          </label>

          <label className="flex items-center gap-1.5 text-muted-text">
            采样次数：
            <input
              type="number" min={1} max={10} step={1}
              className="w-14 bg-card border border-border/70 rounded-lg px-2 py-1 text-foreground text-sm outline-none focus:border-primary/50 transition-all"
              value={params.sampleCount}
              onChange={(e) => setParams((p) => ({ ...p, sampleCount: Number(e.target.value) }))}
            />
            <span className="text-xs text-muted-text">次均值（越多越稳定）</span>
          </label>
        </div>
        
        {/* 量化指标控制行 */}
        <div className="flex flex-wrap gap-4 px-5 py-3 border-b border-border text-sm bg-background/10">
          <label className="flex items-center gap-2 text-muted-text cursor-pointer hover:text-foreground transition-colors">
            <input
              type="checkbox"
              className="w-4 h-4 rounded border-border/60 bg-card text-primary focus:ring-primary/50 focus:ring-offset-0 cursor-pointer accent-primary"
              checked={showMACD}
              onChange={(e) => setShowMACD(e.target.checked)}
            />
            MACD
          </label>
          <label className="flex items-center gap-2 text-muted-text cursor-pointer hover:text-foreground transition-colors">
            <input
              type="checkbox"
              className="w-4 h-4 rounded border-border/60 bg-card text-primary focus:ring-primary/50 focus:ring-offset-0 cursor-pointer accent-primary"
              checked={showRSI}
              onChange={(e) => setShowRSI(e.target.checked)}
            />
            RSI
          </label>
          <label className="flex items-center gap-2 text-muted-text cursor-pointer hover:text-foreground transition-colors">
            <input
              type="checkbox"
              className="w-4 h-4 rounded border-border/60 bg-card text-primary focus:ring-primary/50 focus:ring-offset-0 cursor-pointer accent-primary"
              checked={showKDJ}
              onChange={(e) => setShowKDJ(e.target.checked)}
            />
            KDJ
          </label>
          <label className="flex items-center gap-2 text-muted-text cursor-pointer hover:text-foreground transition-colors">
            <input
              type="checkbox"
              className="w-4 h-4 rounded border-border/60 bg-card text-primary focus:ring-primary/50 focus:ring-offset-0 cursor-pointer accent-primary"
              checked={showBOLL}
              onChange={(e) => setShowBOLL(e.target.checked)}
            />
            BOLL通道
          </label>
        </div>

        {/* 快捷预测周期按钮 */}
        <div className="flex flex-wrap items-center gap-2 px-5 py-3 border-b border-border text-sm bg-background/10">
          <span className="text-muted-text shrink-0">快捷预测：</span>
          {([3, 5, 7, 10, 15, 20] as const).map((days) => (
            <Button
              key={days}
              onClick={() => {
                const preset = HORIZON_PRESETS[days] ?? {};
                paramsRef.current = { ...paramsRef.current, ...preset, predLen: days };
                setParams((p) => ({ ...p, ...preset, predLen: days }));
                void fetchPrediction(days);
              }}
              disabled={loading}
              variant={params.predLen === days ? 'primary' : 'secondary'}
              size="sm"
              className="px-2 text-[10px] sm:text-xs h-6 sm:h-7 min-w-[32px]"
            >
              {days}日
            </Button>
          ))}
        </div>
      </div>

      {/* ── 错误提示 ──────────────────────────────────── */}
      {error && (
        <div className="px-5 py-3">
          <InlineAlert variant="danger" message={error} />
        </div>
      )}

      {/* ── 摘要卡片（涨跌渐变背景） ──────────────────── */}
      {summary && (
        <>
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 px-5 py-4 border-b border-border bg-background/20">
          <div
            className="rounded-xl border p-3.5 text-center flex flex-col justify-center transition-all duration-200 hover:shadow-sm border-border/50 bg-card/50"
          >
            <div className="text-[11px] text-muted-text mb-1.5 font-medium tracking-wide">当前收盘</div>
            <div
              className="text-lg font-bold font-mono animate-count-up"
              style={currentChangePct !== undefined && currentChangePct !== null
                ? { color: currentChangePct > 0 ? 'var(--home-price-up)' : currentChangePct < 0 ? 'var(--home-price-down)' : undefined }
                : undefined
              }
            >
              {currentPrice?.toFixed(2) ?? '--'}
              {currentChangePct !== undefined && currentChangePct !== null && (
                <span className="ml-1 text-xs font-medium">
                  ({currentChangePct >= 0 ? '+' : ''}{currentChangePct.toFixed(2)}%)
                </span>
              )}
            </div>
          </div>
          <MetricCard
            label="预测终值"
            value={summary.predFinalClose?.toFixed(2) ?? '--'}
            className={changeClass}
          />
          <MetricCard
            label="区间涨跌幅"
            value={`${changeSign}${summary.predChangePct?.toFixed(2) ?? '--'}%`}
            className={changeClass}
          />
          <MetricCard
            label="多空比"
            value={`${summary.upDays ?? '--'}阳 / ${summary.downDays ?? '--'}阴`}
            className="border-border/50 bg-card/50"
          />
          <MetricCard
            label="置信度"
            value={summary.confidence != null ? `${summary.confidence}%` : '--'}
            className="border-border/50 bg-card/50"
          />
        </div>
        {showAdv && summary?.horizonForecasts && Object.keys(summary.horizonForecasts).length > 0 && (
          <div
            data-testid="prediction-horizon-calibration"
            className="px-5 py-4 border-b border-border bg-background/10"
          >
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold text-foreground">周期校准与证据分解</div>
              <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-muted-text">
                {summary.bullBearRatio != null && (
                  <span className="rounded border border-border/50 bg-card/60 px-1.5 py-0.5">
                    加权多空 <span className="font-mono font-semibold text-foreground">{summary.bullBearRatio.toFixed(1)}</span>
                  </span>
                )}
                {summary.confidenceComponents?.evidenceScore != null && (
                  <span className="rounded border border-border/50 bg-card/60 px-1.5 py-0.5">
                    证据分 <span className="font-mono font-semibold text-foreground">{summary.confidenceComponents.evidenceScore.toFixed(1)}</span>
                  </span>
                )}
                {summary.intervalWidthPct != null && (
                  <span className="rounded border border-border/50 bg-card/60 px-1.5 py-0.5">
                    区间宽度 <span className="font-mono font-semibold text-foreground">{summary.intervalWidthPct.toFixed(2)}%</span>
                  </span>
                )}
                {summary.empiricalCalibration?.[`${params.predLen}d`]?.empiricalFactor != null && (
                  <span className="rounded border border-border/50 bg-card/60 px-1.5 py-0.5">
                    历史校准因子 <span className="font-mono font-semibold text-foreground">
                      {summary.empiricalCalibration[`${params.predLen}d`]?.empiricalFactor?.toFixed(2)}
                    </span>
                  </span>
                )}
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {Object.values(summary.horizonForecasts)
                .sort((left, right) => left.horizon - right.horizon)
                .map((item) => (
                  <div key={item.horizon} className="rounded-lg border border-border/40 bg-card/45 px-2.5 py-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] font-semibold text-foreground">{item.label}</span>
                      <span className="font-mono text-[10px] text-muted-text">{item.confidence.toFixed(0)}%</span>
                    </div>
                    <div className={`mt-1 font-mono text-sm font-bold ${item.changePct >= 0 ? 'text-danger' : 'text-success'}`}>
                      {item.predClose.toFixed(2)}
                      <span className="ml-1 text-[10px]">
                        {item.changePct >= 0 ? '+' : ''}{item.changePct.toFixed(2)}%
                      </span>
                    </div>
                    <div className="mt-1 text-[9px] text-muted-text">
                      区间 {item.intervalLow.toFixed(2)}~{item.intervalHigh.toFixed(2)}
                    </div>
                  </div>
                ))}
            </div>
          </div>
        )}
        {/* 降级说明：有限历史模式等（后端 degraded_reason）以浅色提示紧贴置信度，避免只看到被封顶的数值 */}
        {data?.degradedReason && (
          <div className="px-5 pb-3 bg-background/20 border-b border-border">
            <p className="inline-flex items-start gap-1.5 text-[11px] leading-relaxed text-muted-text">
              <Info className="mt-px h-3 w-3 shrink-0" />
              <span>{data.degradedReason}</span>
            </p>
          </div>
        )}
        {summary.dataFreshness?.isStale && (
          <div className="px-5 pb-3 bg-background/20 border-b border-border">
            <p className="inline-flex items-start gap-1.5 text-[11px] leading-relaxed text-amber-500">
              <AlertTriangle className="mt-px h-3 w-3 shrink-0" />
              <span>
                历史数据落后有效交易日
                {summary.dataFreshness.lagTradingDays != null ? ` ${summary.dataFreshness.lagTradingDays} 个交易日` : ''}
                ，系统已按 “{summary.dataFreshness.effectiveTradingDate || data?.nextTradingDate || '下一交易日'}” 切换预测窗口，请等待行情源补齐后再复核。
              </span>
            </p>
          </div>
        )}
        {summary.dispersionPct != null && summary.dispersionPct >= 5 && (
          <div className="px-5 pb-3 bg-background/20 border-b border-border">
            <span className="inline-flex items-center gap-1 text-[11px] font-medium text-amber-500 bg-amber-500/10 border border-amber-500/20 rounded-full px-2.5 py-1">
              <AlertTriangle className="h-3 w-3" />
              样本离散度 {summary.dispersionPct.toFixed(1)}%，预测区间偏宽，请控制仓位谨慎参考
            </span>
          </div>
        )}
        </>
      )}
      
      {/* ── 量化信号矩阵 ────────────────────────────── */}
      {data?.historicalData && data.historicalData.length > 0 && (
        <QuantSignalMatrix data={signalMatrixData} />
      )}

      {summary && (
        <KronosNextDayProjection
          summary={summary}
          nextTradingDate={data?.nextTradingDate || data?.predictedData?.find((bar) => {
            const lastHistoricalDate = data?.historicalData?.at(-1)?.date;
            return bar.date && lastHistoricalDate && bar.date > lastHistoricalDate;
          })?.date}
          asOfDate={data?.asOfDate || data?.historicalData?.at(-1)?.date}
          generatedAt={data?.generatedAt}
          className="mx-5 mb-4"
        />
      )}

      {/* ── K 线图区域 ─────────────────────────────────── */}
      {data?.historicalData && data.historicalData.length > 0 && (
        <>
          {isFullscreen ? renderFullscreenPortal() : (
            <div className="relative px-4 pt-4 pb-2">
              {renderChartArea()}
            </div>
          )}
        </>
      )}

      {/* ── T+0 系统分析面板（可折叠，与「做T」按钮联动） ── */}
      {showT0 && (
        <div className="px-5 pt-4 pb-2 border-b border-border bg-background/20">
          <div className="flex items-center gap-1.5 mb-3 text-primary font-semibold text-sm">
            <RefreshCw className="h-4 w-4" /> 做T系统分析
            <span className="text-[10px] font-normal text-muted-text">操盘纪律与日内高抛低吸细则</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {/* 五大规则底部看板 */}
            <div className="rounded-lg bg-card/60 border border-border/50 p-3 shadow-sm">
              <div className="flex items-center gap-1.5 mb-2 text-primary font-semibold text-xs uppercase tracking-wider">
                <FileText className="h-4 w-4" /> 操盘系统五大规则 (趋势与底仓)
              </div>
              <div className="grid grid-cols-1 gap-y-2 text-[11px] text-muted-text">
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">① 不参与:</span><span>没有涨超5%的阳线一律不参与。</span></div>
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">② 买入点:</span><span>大阳线后回落触碰MA5，不跌破即为绝佳买点。</span></div>
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">③ 远离卖:</span><span>股价向上远离MA5过大时，先卖出一半锁定利润。</span></div>
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">④ 跌破减:</span><span>收盘(14:50)跌破MA5，立即减掉一半仓位。</span></div>
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">⑤ 破线清:</span><span>跌破MA5后连续3天无法站回，必须全部清仓。</span></div>
              </div>
            </div>

            {/* 当天做T细则看板 */}
            <div className="rounded-lg bg-card/60 border border-border/50 p-3 shadow-sm hover:border-orange-500/30 transition-colors">
              <div className="flex items-center justify-between mb-2">
                <div className="flex items-center gap-1.5 text-orange-500 font-semibold text-xs uppercase tracking-wider">
                  <RefreshCw className="h-4 w-4" /> 当天做T规则 (日内高抛低吸)
                </div>
                <span className="text-[10px] bg-orange-500/10 text-orange-500 px-1.5 py-0.5 rounded border border-orange-500/20">绝不隔夜</span>
              </div>
              <div className="grid grid-cols-1 gap-y-2 text-[11px] text-muted-text">
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">✅ 低吸(正T):</span><span>回踩分时均价线/支撑且5分钟止跌企稳。</span></div>
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">❌ 高抛(反T):</span><span>冲高触碰压力位，大幅偏离均价且量价背离。</span></div>
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">⚠️ 纪律约束:</span><span>14:40后停止新开T仓；破支撑0.8%无条件止损。</span></div>
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">⚖️ 仓位限制:</span><span>单次做T动用资金绝不超过底仓 30%-50%。</span></div>
                <div className="flex items-start gap-1"><span className="text-foreground shrink-0">⏰ 核心窗口:</span><span>10:00-11:30, 13:00-14:30为主交易期。</span></div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ── 空状态 / 首次加载 ─────────────────────────── */}
      {!data && !error && (
        <div className="flex flex-col items-center justify-center py-14 px-6 text-muted-text">
          {loading ? (
            <>
              <RefreshCw className="h-8 w-8 animate-spin text-primary mb-3" />
              <div className="text-sm font-medium text-foreground">Kronos 推理中，请稍候…</div>
              <div className="mt-1 text-xs text-muted-text">首次加载模型约需 10–30 秒</div>
            </>
          ) : (
            <>
              <div className="w-14 h-14 rounded-2xl bg-primary/10 border border-primary/20 flex items-center justify-center mb-3">
                <svg className="w-7 h-7 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M13 7h8m0 0v8m0-8l-8 8-4-4-6 6" />
                </svg>
              </div>
              <div className="text-sm text-center text-foreground font-medium">选择模型参数后点击预测</div>
              <div className="text-xs text-muted-text text-center mt-1">
                使用 <span className="font-medium text-primary">Kronos</span> 时序大模型生成未来 K 线预测
              </div>
            </>
          )}
        </div>
      )}

      {/* ── AI 综合趋势判定 ────────────────────────────── */}
      {aiJudgment && (
        <div className="px-5 pb-5">
          <div className="rounded-xl bg-accent/5 border border-accent/20 p-4 relative overflow-hidden group">
            <div className="absolute top-0 left-0 w-1 h-full bg-accent/60"></div>
            <div className="flex items-start gap-3">
              <div className="mt-0.5 text-accent shrink-0">
                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M13 10V3L4 14h7v7l9-11h-7z" />
                </svg>
              </div>
              <div>
                <h4 className="text-xs font-semibold text-accent uppercase tracking-wider mb-1.5 opacity-80">
                  AI 综合趋势判定
                </h4>
                <p className="text-sm text-foreground leading-relaxed whitespace-pre-wrap">
                  {aiJudgment}
                </p>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ── 预测剧本与关键价位 ────────────────────────── */}
      {data?.scenario && (
        <div className="px-5 pb-2">
          <div className="rounded-xl border border-border/60 bg-background/25 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <h4 className="text-xs font-semibold text-foreground uppercase tracking-wider">预测剧本与关键价位</h4>
              {data.scenario.advice && (
                <span className="text-[11px] font-medium text-red-500 bg-red-500/10 border border-red-500/20 rounded-full px-2.5 py-1">
                  {data.scenario.advice.bias} · {data.scenario.advice.action}
                </span>
              )}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 mb-3">
              {(data.scenario.scenarios ?? []).map((s) => (
                <div key={s.tag} className="rounded-lg border border-border/50 bg-card/50 p-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold text-foreground">{s.label}</span>
                    {s.prob != null && (
                      <span className="text-[10px] font-mono text-muted-text bg-background/60 rounded px-1.5 py-0.5 border border-border/40">{s.prob}%</span>
                    )}
                  </div>
                  <p className="mt-1 text-[11px] text-muted-text leading-relaxed">{s.desc}</p>
                </div>
              ))}
            </div>
            {data.scenario.keyLevels && (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <div className="rounded-lg bg-card/40 border border-border/40 px-2.5 py-2">
                  <div className="text-[10px] text-muted-text mb-0.5">预测区间</div>
                  <div className="text-[12px] font-mono font-semibold text-foreground">
                    {data.scenario.keyLevels.predLow?.toFixed(2)} ~ {data.scenario.keyLevels.predHigh?.toFixed(2)}
                  </div>
                </div>
                <div className="rounded-lg bg-card/40 border border-border/40 px-2.5 py-2">
                  <div className="text-[10px] text-muted-text mb-0.5">支撑位</div>
                  <div className="text-[12px] font-mono font-semibold text-foreground">
                    {data.scenario.keyLevels.support?.map((v) => v.toFixed(2)).join(' / ') ?? '--'}
                  </div>
                </div>
                <div className="rounded-lg bg-card/40 border border-border/40 px-2.5 py-2">
                  <div className="text-[10px] text-muted-text mb-0.5">压力位</div>
                  <div className="text-[12px] font-mono font-semibold text-foreground">
                    {data.scenario.keyLevels.resistance?.map((v) => v.toFixed(2)).join(' / ') ?? '--'}
                  </div>
                </div>
                <div className="rounded-lg bg-card/40 border border-border/40 px-2.5 py-2">
                  <div className="text-[10px] text-muted-text mb-0.5">VWAP 参考</div>
                  <div className="text-[12px] font-mono font-semibold text-foreground">
                    {data.scenario.keyLevels.vwapEst != null ? `≈ ${data.scenario.keyLevels.vwapEst.toFixed(2)}` : '--'}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ── 模型在该股历史自评估 ──────────────────────── */}
      {data?.evaluation?.metrics?.directionAccuracy != null && (
        <div className="px-5 pb-2">
          <div className="rounded-xl border border-border/60 bg-background/25 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
              <h4 className="text-xs font-semibold text-foreground uppercase tracking-wider">模型在该股历史自评估</h4>
              <div className="flex items-baseline gap-1.5">
                <span className="text-2xl font-bold font-mono text-primary">{data.evaluation.metrics.directionAccuracy}%</span>
                <span className="text-[11px] text-muted-text">方向准确率</span>
              </div>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
              {data.evaluation.metrics.nextDayHitRate != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2.5 py-2">
                  <div className="text-muted-text mb-0.5">次日命中率</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.metrics.nextDayHitRate}%</div>
                </div>
              )}
              {data.evaluation.metrics.overallMape != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2.5 py-2">
                  <div className="text-muted-text mb-0.5">整体 MAPE</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.metrics.overallMape}%</div>
                </div>
              )}
              {data.evaluation.metrics.overallBiasPct != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2.5 py-2">
                  <div className="text-muted-text mb-0.5">整体偏差</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.metrics.overallBiasPct}%</div>
                </div>
              )}
              {data.evaluation.metrics.profitFactor != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2.5 py-2">
                  <div className="text-muted-text mb-0.5">盈利因子</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.metrics.profitFactor}</div>
                </div>
              )}
              {data.evaluation.evaluatedSteps != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2.5 py-2">
                  <div className="text-muted-text mb-0.5">回测步数</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.evaluatedSteps} 步</div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ── 技术指标与预测解析指南面板 ────────────────────────────── */}
      <PredictionGuidePanel />

      {/* ── 免责声明及图例 ──────────────────────────────────── */}
      <div className="px-5 py-4 border-t border-border bg-background/20 flex flex-col gap-3">
        <div className="flex items-center gap-3 text-[11px] text-muted-text mt-1">
          <span className="font-medium">图例说明：</span>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-0.5 rounded-full" style={{ backgroundColor: '#F5A623' }}></span>
            <span>MA5 (生命线)</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full text-[10px] leading-none flex items-center justify-center bg-red-500 text-white">●</span>
            <span>大阳线</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full text-[10px] leading-none flex items-center justify-center text-green-500">▲</span>
            <span>买入点</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full text-[10px] leading-none flex items-center justify-center text-orange-500">▼</span>
            <span>减仓</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full text-[10px] leading-none flex items-center justify-center text-blue-500">▼</span>
            <span>清仓</span>
          </div>
        </div>
        <p className="text-[11px] text-muted-text/80 leading-relaxed mt-1">
          ⚠️ 以上预测结果由 Kronos AI 概率模型生成，仅供技术研究与参考，不构成任何投资建议。市场存在不确定性，请谨慎决策。
        </p>
      </div>
    </div>
  );
};
