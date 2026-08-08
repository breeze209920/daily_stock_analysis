import React, { useState, useEffect, useCallback, useRef } from 'react';
import { createPortal } from 'react-dom';
import { Maximize2, Minimize2, ChevronDown, ChevronUp, RefreshCw, CheckCircle, AlertTriangle, XCircle, FileText, Globe2 } from 'lucide-react';
import { analysisApi } from '../../api/analysis';
import type { ForecastResponse, ForecastKLineBar } from '../../types/analysis';
import { calcMACD, calcRSI, calcKDJ, calcBOLL, type KLineData } from '../../utils/quantCalculations';
import { KLineChart } from './KLineChart';
import { PredictionGuidePanel } from './PredictionGuidePanel';
import { Button } from './Button';
import { InlineAlert } from './InlineAlert';
import { useRealtimeQuote } from '../../hooks/useRealtimeQuote';
import { useGlobalAlertStore } from '../../stores/globalAlertStore';
import { useUIStore } from '../../stores/uiStore';
import { useT0Store } from '../../stores/t0Store';
import { calcMA5Strategy } from '../../utils/ma5Strategy';
import { klineApi, type KLinePeriod } from '../../api/kline';
import { normalizeKLineBars } from '../../utils/klineNormalize';
import { sendNotification } from '../../utils/notificationUtils';
import { getTodayInShanghai } from '../../utils/format';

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
  };
  ai_judgment?: string;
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
  lookback:        60,
  predLen:         5,
  modelType:       'kronos-mini',
  temperature:     0.01,
  topP:            0.9,
  sampleCount:     1,
  applyPriceLimit: true,
};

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


/** 格式化下一交易日为「M月D日 周X」 */
const WEEKDAY_CN = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
function formatNextTradingDay(dateStr?: string): string {
  if (!dateStr) return '';
  const [y, m, d] = dateStr.split('-').map(Number);
  if (!y || !m || !d) return dateStr;
  return `${m}月${d}日 ${WEEKDAY_CN[new Date(y, m - 1, d).getDay()]}`;
}

export const PredictionPanel: React.FC<PredictionPanelProps> = ({ stockCode, initialData, onPriceUpdate, initialAiJudgment, signalAttribution }) => {
  const [loading,      setLoading]      = useState(false);
  const [bgLoading,    setBgLoading]    = useState(false);
  const [error,        setError]        = useState<string | null>(null);
  const [data,         setData]         = useState<ForecastResponse | null>(null);
  const [aiJudgment,   setAiJudgment]   = useState<string | null>(initialAiJudgment || null);
  const [params,       setParams]       = useState<PredictionParams>(DEFAULT_PARAMS);
  const [showAdv,      setShowAdv]      = useState(false);
  const [showT0,       setShowT0]       = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isMobile,     setIsMobile]     = useState(window.innerWidth < 768);
  const [chartHeight,  setChartHeight]  = useState(window.innerWidth < 768 ? 450 : 600);
  
  // 周期切换
  const [selectedPeriod, setSelectedPeriod] = useState<KLinePeriod>('day');
  const [intradayData, setIntradayData] = useState<any[]>([]);
  
  // 量化指标与图层开关 (Control Panel)
  const [showMA, setShowMA] = useState(true);
  const [showFunnel, setShowFunnel] = useState(true);
  const [showPrediction, setShowPrediction] = useState(true);
  const [showMACD, setShowMACD] = useState(false);
  const [showRSI, setShowRSI] = useState(false);
  const [showKDJ, setShowKDJ] = useState(false);
  const [showBOLL, setShowBOLL] = useState(false);

  // 新手模式：隐藏高级参数与副图开关，强制显示均线、禁用置信漏斗
  const { isNoviceMode, notificationsEnabled } = useUIStore();
  const { isT0: isTrackedT0, toggleT0 } = useT0Store();
  const isTracked = isTrackedT0(stockCode);
  const effectiveShowMA = isNoviceMode || showMA;
  const effectiveShowFunnel = isNoviceMode ? false : showFunnel;
  const effectiveShowMACD = isNoviceMode ? false : showMACD;
  const effectiveShowRSI = isNoviceMode ? false : showRSI;
  const effectiveShowKDJ = isNoviceMode ? false : showKDJ;
  const effectiveShowBOLL = isNoviceMode ? false : showBOLL;

  // 用于丢弃过期响应的请求序号（解决竞态：慢请求后返回覆盖快请求结果）
  const requestGenRef = useRef(0);
  // 保存最新 params 的 ref，供不随 params 更新的闭包读取最新值
  const paramsRef = useRef(params);
  useEffect(() => { paramsRef.current = params; }, [params]);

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
    klineApi.getMultiPeriodKLine(stockCode, { periods: [selectedPeriod], withAnnotations: false })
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
      }, { silent: isBackground });
      // 如果在等待期间有更新的请求发出，丢弃本次过期结果
      if (myGen !== requestGenRef.current) return;
      if (result.success) {
        setData(result);
        if (result.aiJudgment) {
          setAiJudgment(result.aiJudgment);
        }
        // 同步实时最新收盘价给父组件
        if (result.summary?.lastClose && result.summary.lastClose > 0) {
          const latestChangePct = realtimeQuoteRef.current?.changePct ?? undefined;
          onPriceUpdate?.(result.summary.lastClose, latestChangePct);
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
  }, [stockCode, onPriceUpdate]);

  useEffect(() => {
    // 优先使用本地快照数据，极速呈现
    if (initialData?.success) {
      const mapped: ForecastResponse = {
        success:        initialData.success,
        stockCode:      initialData.stock_code,
        modelType:      initialData.model_type,
        historicalData: initialData.historical_data,
        predictedData:  initialData.predicted_data,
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
      void fetchPrediction();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stockCode]);

  // 日线全局实时刷新逻辑
  useEffect(() => {
    if (!stockCode) return;
    const REFRESH_INTERVAL = 60000; // 默认 60 秒时时刷新
    const timer = setInterval(() => {
      // 触发后台静默刷新，不打断用户当前操作
      void fetchPrediction(undefined, true);
    }, REFRESH_INTERVAL);
    return () => clearInterval(timer);
  }, [stockCode, fetchPrediction]);

  const summary     = data?.summary;
  // 优先使用实时行情价格，其次使用预测快照中的历史收盘价
  const currentPrice = realtimeQuote?.price ?? summary?.lastClose;
  const currentChangePct = realtimeQuote?.changePct;
  const isUp        = (summary?.predChangePct ?? 0) >= 0;
  const changeClass = isUp ? 'prediction-value-up' : 'prediction-value-down';
  const changeSign  = isUp ? '+' : '';

  // 提炼"上帝视角"决策信号
  // 修复 #5 P0：优先用后端 direction 枚举（up/down/range），fallback 阈值改 65/35，
  // 避免 predLen=5 时 upRatio 只有 {0,20,40,60,80,100} 六个离散值，
  // 阈值恰踩 60/40 边界，导致相邻两次采样逐秒翻转看涨↔看跌。
  let decisionSignal = { label: '震荡观望', color: 'text-gray-500 bg-gray-500/10 border-gray-500/20', icon: '➖' };
  let decisionReason = '市场多空分歧，暂无明确方向';
  if (summary) {
    const backendDir = (summary as any).direction as string | undefined;
    const isBullish = backendDir === 'up'
      || (!backendDir && summary.upRatio >= 65 && summary.predChangePct > 0);
    const isBearish = backendDir === 'down'
      || (!backendDir && (summary.upRatio <= 35 || summary.predChangePct < -2));

    if (isBullish) {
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

  // 计算 MA5 核心策略状态 (如果是分时图则不计算 MA5 策略状态，因为 MA5 策略基于日线)
  let baseHistoricalData = selectedPeriod === 'day' ? data?.historicalData : intradayData;
  const displayPredictedData = selectedPeriod === 'day' ? data?.predictedData : [];
  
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
  
  // MA5 策略为 O(n) 扫描，且入参 map 会新建数组；仅在展示数据引用变化时重算
  const strategy = React.useMemo(() => {
    if (selectedPeriod !== 'day' || !displayHistoricalData || displayHistoricalData.length === 0) return null;
    return calcMA5Strategy(displayHistoricalData.map((d: any) => ({ ...d, date: d.date || d.time })) as any);
  }, [selectedPeriod, displayHistoricalData]);

  // 量化信号矩阵入参：派生数组引用稳定化，配合 QuantSignalMatrix 的 React.memo
  // 避免父组件每次重渲染都新建数组、触发 4 次全量指标重算
  const signalMatrixData = React.useMemo(() => {
    if (!data?.historicalData || data.historicalData.length === 0) return null;
    return data.historicalData.map(d => ({ ...d, time: d.date })) as any as KLineData[];
  }, [data]);
  const statusStyle = strategy ? {
    allowed: { bg: 'bg-green-500/15 border-green-500/40', text: 'text-green-400', icon: <CheckCircle className="h-4 w-4" />, label: '✅ 均线多头 (可以入场)' },
    caution: { bg: 'bg-yellow-500/15 border-yellow-500/40', text: 'text-yellow-400', icon: <AlertTriangle className="h-4 w-4" />, label: '⚠️ 偏离过大 (谨慎观望)' },
    forbidden: { bg: 'bg-red-500/15 border-red-500/40', text: 'text-red-400', icon: <XCircle className="h-4 w-4" />, label: '🚫 破线空头 (禁止入场)' },
  }[strategy.entryStatus] : null;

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
        {!isNoviceMode && (
          <>
            <button onClick={() => setShowMACD(!showMACD)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showMACD ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>MACD</button>
            <button onClick={() => setShowRSI(!showRSI)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showRSI ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>RSI</button>
          </>
        )}
      </div>

      {/* MA5 策略入场状态横幅 */}
      {strategy && statusStyle && (
        <div className={`mx-3 mt-2 flex items-center gap-2 rounded-lg border px-3 py-2 ${statusStyle.bg}`}>
          <span className={statusStyle.text}>{statusStyle.icon}</span>
          <span className={`font-bold text-sm ${statusStyle.text}`}>{statusStyle.label}</span>
          <span className={`text-xs ${statusStyle.text} opacity-80 ml-1`}>{strategy.entryReason}</span>
          <div className="ml-auto flex items-center gap-3 text-xs text-secondary-text hidden sm:flex">
            {strategy.ma5BiasPct != null && (
              <span>偏MA5: <span className={strategy.ma5BiasPct >= 0 ? 'text-red-400' : 'text-green-400'}>{strategy.ma5BiasPct >= 0 ? '+' : ''}{strategy.ma5BiasPct.toFixed(1)}%</span></span>
            )}
            {strategy.consecutiveBelowMA5 > 0 && (
              <span className="text-orange-400">连续破MA5: {strategy.consecutiveBelowMA5}天</span>
            )}
          </div>
        </div>
      )}

      <div className="relative flex-1">
        {loading && (
          <div className="absolute inset-0 z-10 flex items-center justify-center rounded-lg bg-card/70 backdrop-blur-[2px]">
            <div className="flex items-center gap-2.5 rounded-full border border-border bg-card px-4 py-2 text-sm text-muted-text shadow-sm">
              <RefreshCw className="h-4 w-4 animate-spin text-primary" />
              正在推理预测…
            </div>
          </div>
        )}
        
        {/* “上帝视角”决策徽章 — 玻璃拟态重设计 */}
        {!loading && summary && (
          <div className="absolute top-3 left-1/2 -translate-x-1/2 z-10 flex flex-col items-center pointer-events-none w-max max-w-[calc(100%-16px)]">
            {/* 主决策胶囊：更高高斯模糊 + 更透明、更紧凑 */}
            <div className={`flex items-center gap-1.5 sm:gap-2 px-3 sm:px-4 py-[3px] sm:py-1.5 rounded-full border backdrop-blur-[14px] shadow-[0_2px_16px_rgba(0,0,0,0.32)] ${decisionSignal.color}`}>
              <span className="text-sm sm:text-base leading-none">{decisionSignal.icon}</span>
              <span className="font-semibold tracking-wide text-[11px] sm:text-sm leading-tight whitespace-nowrap">
                {/* 手机端精简：隐藏完整日期修饰，只显日期字符串 */}
                <span className="hidden sm:inline">
                  下一交易日{data?.nextTradingDate ? `（${formatNextTradingDay(data.nextTradingDate)}）` : ''}建议：
                </span>
                <span className="sm:hidden">
                  {data?.nextTradingDate ? `${formatNextTradingDay(data.nextTradingDate)} ` : ''}
                </span>
                <span className="font-bold">{decisionSignal.label}</span>
              </span>
            </div>
            {/* 副信息行：胜率、免责、宏观 全部内联一行 */}
            <div className="mt-1 flex items-center gap-1.5 px-2.5 py-[2px] rounded-full bg-black/25 sm:bg-card/65 border border-white/10 sm:border-border/40 backdrop-blur-[18px] shadow-sm text-[9px] sm:text-[10px] text-white/75 sm:text-muted-text max-w-full">
              <span className="truncate">{decisionReason}</span>
              <span className="shrink-0 w-px h-2.5 bg-white/20 sm:bg-border/60"></span>
              <span className="shrink-0 opacity-50">AI 仅供参考</span>
              {(signalAttribution?.global_market_impact || signalAttribution?.macro_risk_alignment) && (
                <>
                  <span className="shrink-0 w-px h-2.5 bg-white/20 sm:bg-border/60"></span>
                  <Globe2 className="shrink-0 w-2.5 h-2.5 text-amber-400/80" />
                  <span className="shrink-0 text-amber-400/80">
                    宏观 {((signalAttribution.global_market_impact || 0) + (signalAttribution.macro_risk_alignment || 0))}%
                  </span>
                </>
              )}
            </div>
          </div>
        )}

        <KLineChart
          historicalData={normalizeKLineBars(displayHistoricalData ?? [], selectedPeriod) as any}
          predictedData={normalizeKLineBars(displayPredictedData ?? [], selectedPeriod) as any}
          height={Math.max(chartHeight - 45, 300)} // 减去Toolbar高度
          cnColorMode={true}
          showMA={effectiveShowMA}
          showFunnel={effectiveShowFunnel}
          showPrediction={showPrediction}
          showVolume={true}
          showMACD={effectiveShowMACD}
          showRSI={effectiveShowRSI}
          showKDJ={effectiveShowKDJ}
          showBOLL={effectiveShowBOLL}
          showCrosshairSync={true}
          predLen={params.predLen}
        />
      </div>
    </div>
  );


  const renderFullscreenPortal = () => {
    if (!isFullscreen) return null;
    return createPortal(
      <div className="fixed inset-0 z-[100] bg-card flex flex-col overflow-hidden">
        <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-card/90 backdrop-blur-sm">
          <div className="font-semibold text-foreground tracking-wide">
            Kronos K线预测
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
            Kronos K线未来 {params.predLen} 个交易日预测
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
                  paramsRef.current = { ...paramsRef.current, predLen: days };
                  setParams((p) => ({ ...p, predLen: days }));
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
            onClick={() => toggleT0(stockCode)}
            className={`whitespace-nowrap px-2 sm:px-3 text-[10px] sm:text-xs h-6 sm:h-7 rounded-lg border transition-colors ${
              isTracked
                ? 'border-orange-500/40 bg-orange-500/10 text-orange-500 font-semibold hover:bg-orange-500/15'
                : 'border-border/60 bg-card/80 text-muted-text hover:text-foreground hover:border-orange-500/30'
            }`}
            aria-pressed={isTracked}
          >
            {isTracked ? '已加T' : '+加T'}
          </button>
          {!isNoviceMode && (
            <button
              className="flex items-center gap-0.5 text-[11px] sm:text-xs text-muted-text hover:text-foreground transition-colors whitespace-nowrap"
              onClick={() => setShowAdv((v) => !v)}
              aria-expanded={showAdv}
              aria-label={showAdv ? '收起参数' : '展开高级参数'}
            >
              {showAdv ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
              {showAdv ? '收起' : '高级'}
            </button>
          )}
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
          {([10, 15, 20] as const).map((days) => (
            <Button
              key={days}
              onClick={() => {
                paramsRef.current = { ...paramsRef.current, predLen: days };
                setParams((p) => ({ ...p, predLen: days }));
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
          <div className="rounded-xl bg-dsa-accent/5 border border-dsa-accent/20 p-4 relative overflow-hidden group">
            <div className="absolute top-0 left-0 w-1 h-full bg-dsa-accent/60"></div>
            <div className="flex items-start gap-3">
              <div className="mt-0.5 text-dsa-accent shrink-0">
                <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M13 10V3L4 14h7v7l9-11h-7z" />
                </svg>
              </div>
              <div>
                <h4 className="text-xs font-semibold text-dsa-accent uppercase tracking-wider mb-1.5 opacity-80">
                  {isNoviceMode ? 'AI 大白话解读' : 'AI 综合趋势判定'}
                </h4>
                <p className="text-sm text-dsa-text-primary leading-relaxed whitespace-pre-wrap">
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
