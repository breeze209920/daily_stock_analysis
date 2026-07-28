import React, { useState, useEffect, useCallback, useRef } from 'react';
import { createPortal } from 'react-dom';
import { Maximize2, Minimize2, ChevronDown, ChevronUp, RefreshCw, CheckCircle, AlertTriangle, XCircle, FileText } from 'lucide-react';
import { analysisApi } from '../../api/analysis';
import type { ForecastResponse, ForecastKLineBar } from '../../types/analysis';
import { calcMACD, calcRSI, calcKDJ, calcBOLL, type KLineData } from '../../utils/quantCalculations';
import { KLineChart } from './KLineChart';
import { PredictionGuidePanel } from './PredictionGuidePanel';
import { Button } from './Button';
import { InlineAlert } from './InlineAlert';
import { useRealtimeQuote } from '../../hooks/useRealtimeQuote';
import { useGlobalAlertStore } from '../../stores/globalAlertStore';
import { calcMA5Strategy } from '../../utils/ma5Strategy';
import { klineApi, type KLinePeriod } from '../../api/kline';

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

const QuantSignalMatrix: React.FC<{ data: KLineData[] }> = ({ data }) => {
  if (!data || data.length === 0) return null;

  const macdData = calcMACD(data);
  const rsiData = calcRSI(data, 14);
  const kdjData = calcKDJ(data, 9);
  const bollData = calcBOLL(data, 20);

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
};

export const PredictionPanel: React.FC<PredictionPanelProps> = ({ stockCode, initialData, onPriceUpdate, initialAiJudgment }) => {
  const [loading,      setLoading]      = useState(false);
  const [bgLoading,    setBgLoading]    = useState(false);
  const [error,        setError]        = useState<string | null>(null);
  const [data,         setData]         = useState<ForecastResponse | null>(null);
  const [aiJudgment,   setAiJudgment]   = useState<string | null>(initialAiJudgment || null);
  const [params,       setParams]       = useState<PredictionParams>(DEFAULT_PARAMS);
  const [showAdv,      setShowAdv]      = useState(false);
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

  // 用于丢弃过期响应的请求序号（解决竞态：慢请求后返回覆盖快请求结果）
  const requestGenRef = useRef(0);
  // 保存最新 params 的 ref，供不随 params 更新的闭包读取最新值
  const paramsRef = useRef(params);
  useEffect(() => { paramsRef.current = params; }, [params]);

  // 实时行情 Hook：点击股票时立即触发刷新，将"当前收盘"替换为最新实时价格
  const { quote: realtimeQuote } = useRealtimeQuote(stockCode, { enabled: true });
  const realtimeQuoteRef = useRef(realtimeQuote);
  useEffect(() => { realtimeQuoteRef.current = realtimeQuote; }, [realtimeQuote]);

  // 当实时行情到达时，立即同步价格给父组件（不等待 Kronos 预测完成）
  useEffect(() => {
    if (realtimeQuote?.price && realtimeQuote.price > 0) {
      onPriceUpdate?.(realtimeQuote.price, realtimeQuote.changePct ?? undefined);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [realtimeQuote?.price, realtimeQuote?.changePct]);

  // 获取分时数据
  useEffect(() => {
    if (selectedPeriod !== 'day') {
      klineApi.getMultiPeriodKLine(stockCode, { periods: [selectedPeriod], withAnnotations: false }).then(res => {
        const p = res.periods.find(x => x.period === selectedPeriod);
        if (p) {
          setIntradayData(p.bars);
        }
      }).catch(err => console.error(err));
    }
  }, [selectedPeriod, stockCode]);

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
      });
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
        useGlobalAlertStore.getState().showAlert('network_error', undefined);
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
      useGlobalAlertStore.getState().showAlert('network_error', undefined);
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
          lastClose:      initialData.summary.last_close      ?? 0,
          predFinalClose: initialData.summary.pred_final_close ?? 0,
          predChangePct:  initialData.summary.pred_change_pct  ?? 0,
          predMaxClose:   initialData.summary.pred_max_close   ?? 0,
          predMinClose:   initialData.summary.pred_min_close   ?? 0,
          upDays:         initialData.summary.up_days          ?? 0,
          downDays:       initialData.summary.down_days        ?? 0,
          upRatio:        initialData.summary.up_ratio         ?? 0,
        } : undefined,
        aiJudgment:     initialData.ai_judgment,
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

  // 提炼“上帝视角”决策信号
  let decisionSignal = { label: '震荡观望', color: 'text-gray-500 bg-gray-500/10 border-gray-500/20', icon: '➖' };
  let decisionReason = '市场多空分歧，暂无明确方向';
  if (summary) {
    if (summary.upRatio >= 60 && summary.predChangePct > 0) {
      decisionSignal = { label: '逢低买入', color: 'text-red-500 bg-red-500/10 border-red-500/20', icon: '🚀' };
      decisionReason = `预测胜率高达 ${summary.upRatio}%，存在上行空间`;
    } else if (summary.upRatio <= 40 || summary.predChangePct < -2) {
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
    
    // 如果是日线，确保日期匹配再更新
    const shouldUpdate = selectedPeriod !== 'day' || 
      (realtimeQuote.updatedAt && lastBar.date?.startsWith(realtimeQuote.updatedAt.split('T')[0]));
      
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
  
  const strategy = (selectedPeriod === 'day' && displayHistoricalData) 
    ? calcMA5Strategy(displayHistoricalData.map((d: any) => ({ ...d, date: d.date || d.time })) as any) 
    : null;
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
        <button onClick={() => setShowMACD(!showMACD)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showMACD ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>MACD</button>
        <button onClick={() => setShowRSI(!showRSI)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showRSI ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>RSI</button>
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
        
        {/* “上帝视角”决策徽章 */}
        {!loading && summary && (
          <div className="absolute top-4 left-1/2 -translate-x-1/2 z-10 flex flex-col items-center pointer-events-none">
            <div className={`flex items-center gap-2 px-4 py-1.5 rounded-full border shadow-sm backdrop-blur-md ${decisionSignal.color}`}>
              <span className="text-base">{decisionSignal.icon}</span>
              <span className="font-bold tracking-widest text-sm">明日建议：{decisionSignal.label}</span>
            </div>
            <div className="mt-1.5 px-3 py-1 bg-card/80 border border-border/50 rounded-full text-[11px] text-muted-text shadow-sm backdrop-blur-sm flex items-center gap-2">
              <span>{decisionReason}</span>
              <span className="w-px h-2 bg-border"></span>
              <span className="opacity-60">AI概率推演，仅供参考</span>
            </div>
          </div>
        )}

        <KLineChart
           
          historicalData={(displayHistoricalData ?? []).map((d: any) => {
            const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
            let t = d.date || d.time;
            if (isMinute && typeof t === 'string' && t.includes(' ')) {
              const parts = t.split(' ');
              t = (new Date(`${parts[0]}T${parts[1] || '00:00'}:00Z`).getTime() / 1000);
            } else if (typeof t === 'string') {
              t = t.split(' ')[0];
            }
            return { ...d, time: t };
          }) as any}
           
          predictedData={(displayPredictedData ?? []).map((d: any) => {
            const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
            let t = d.date || d.time;
            if (isMinute && typeof t === 'string' && t.includes(' ')) {
              const parts = t.split(' ');
              t = (new Date(`${parts[0]}T${parts[1] || '00:00'}:00Z`).getTime() / 1000);
            } else if (typeof t === 'string') {
              t = t.split(' ')[0];
            }
            return { ...d, time: t };
          }) as any}
          height={Math.max(chartHeight - 45, 300)} // 减去Toolbar高度
          cnColorMode={true}
          showMA={showMA}
          showFunnel={showFunnel}
          showPrediction={showPrediction}
          showVolume={true}
          showMACD={showMACD}
          showRSI={showRSI}
          showKDJ={showKDJ}
          showBOLL={showBOLL}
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
            Kronos K线未来 {params.predLen} 天预测
          </span>
          {data && (
            <span className="text-[9px] sm:text-[10px] text-muted-text font-mono truncate max-w-[60px] sm:max-w-none hidden xs:inline-block">
              {data.modelType ?? params.modelType}
            </span>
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
        style={{
          maxHeight:  showAdv ? '400px' : '0',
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
      </div>

      {/* ── 错误提示 ──────────────────────────────────── */}
      {error && (
        <div className="px-5 py-3">
          <InlineAlert variant="danger" message={error} />
        </div>
      )}

      {/* ── 摘要卡片（涨跌渐变背景） ──────────────────── */}
      {summary && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 px-5 py-4 border-b border-border bg-background/20">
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
        </div>
      )}
      
      {/* ── 量化信号矩阵 ────────────────────────────── */}
      {data?.historicalData && data.historicalData.length > 0 && (
         
        <QuantSignalMatrix data={data.historicalData.map(d => ({ ...d, time: d.date })) as any} />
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
                <h4 className="text-xs font-semibold text-dsa-accent uppercase tracking-wider mb-1.5 opacity-80">AI 综合趋势判定</h4>
                <p className="text-sm text-dsa-text-primary leading-relaxed whitespace-pre-wrap">
                  {aiJudgment}
                </p>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ── 技术指标与预测解析指南面板 ────────────────────────────── */}
      <PredictionGuidePanel />

      {/* ── 免责声明及图例 ──────────────────────────────────── */}
      <div className="px-5 py-4 border-t border-border bg-background/20 flex flex-col gap-3">
        {/* 操盘系统与做T看板 */}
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
