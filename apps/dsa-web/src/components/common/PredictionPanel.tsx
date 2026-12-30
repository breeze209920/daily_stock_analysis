import React, { useState, useEffect, useCallback, useRef } from 'react';
import { createPortal } from 'react-dom';
import useSWR from 'swr';
import { Maximize2, Minimize2, ChevronDown, ChevronUp, RefreshCw, AlertTriangle, TrendingUp, TrendingDown, Info, Target, MoreHorizontal } from 'lucide-react';
import { analysisApi } from '../../api/analysis';
import { trackedPredictionsApi } from '../../api/trackedPredictions';
import { jiayiScoreApi } from '../../api/jiayiScore';
import type { JiayiPrediction } from '../../api/jiayiScore';
import type { ForecastResponse, ForecastKLineBar, ForecastSummary } from '../../types/analysis';
import { calcMACD, calcRSI, calcKDJ, calcBOLL, type KLineData } from '../../utils/quantCalculations';
import { MultiPeriodKLineChart } from '../charts/MultiPeriodKLineChart';
import { PredictionGuidePanel } from './PredictionGuidePanel';
import { Button } from './Button';
import { Tooltip } from './Tooltip';
import { InlineAlert } from './InlineAlert';
import { Popover } from './Popover';
import { JiayiScoreCard } from './JiayiScoreCard';
import { NextTradingDayAdvice } from './NextTradingDayAdvice';
import { T0SignalPanel } from './T0SignalPanel';
import { KronosNextDayProjection } from './KronosNextDayProjection';
import { KronosSecondDayProjection } from './KronosSecondDayProjection';
import { NextDayForecastHistory } from './NextDayForecastHistory';
import { useRealtimeQuote } from '../../hooks/useRealtimeQuote';
import { useGlobalAlertStore } from '../../stores/globalAlertStore';
import { useUIStore } from '../../stores/uiStore';
import { useT0Store } from '../../stores/t0Store';
import { calcMA5Strategy, type MA5StrategyResult } from '../../utils/ma5Strategy';
import { klineApi, type KLinePeriod } from '../../api/kline';
import { normalizeKLineBars } from '../../utils/klineNormalize';
import { sendNotification } from '../../utils/notificationUtils';
import { playBeep } from '../../utils/beep';
import { getCapitalAccumulation, type CapitalAccumulationAnalysis } from '../../api/capitalAccumulation';
import { simApi } from '../../api/sim';
import type { SimPosition } from '../../types/sim';
import { AccumulationBuyPrepCard } from '../holdings/AccumulationBuyPrepCard';
import { buildAccumulationBuyPlan, pickActionableZone } from '../../utils/accumulationBuyPlan';
import { getTodayInShanghai } from '../../utils/format';
import { loadForecastCache, saveForecastCache } from '../../utils/forecastCache';
import { alignPredictedPathToProjection } from '../../utils/nextDayProjection';
import {
  calcIntradayT0Signals,
  backtestIntradayT0Signals,
  getT0LiveStatus,
  findPredictedT0Signals,
  type T0LiveStatus,
  type T0TradeSignal,
  type T0SignalParams,
} from '../../utils/intradayT0Signals';
import { uiText } from '../../i18n/translate';
import {
  BALANCE_THRESHOLD_PX,
  decideConsoleBalanceStep,
  nextCompactLevel,
  pickBalanceFoldTarget,
} from './predict/consoleBalance';
import type { ConsoleBalanceStep, ConsoleCompactLevel } from './predict/consoleBalance';
import {
  DEFAULT_PARAMS,
  HORIZON_PRESETS,
  T0_ALERT_KEY,
  T0_PARAMS_KEY,
  buildFutureTradingDates,
  forecastCacheScope,
  forecastCacheSession,
  isForecastCacheUsable,
  loadT0AlertEnabled,
  loadT0SignalParams,
} from './predict/forecastSession';
import type { PredictionParams } from './predict/forecastSession';

// 纯逻辑已拆到 ./predict/，这里保留同名 re-export，既有调用方（含单测）导入路径不变。
export {
  BALANCE_THRESHOLD_PX,
  decideConsoleBalanceStep,
  nextCompactLevel,
  pickBalanceFoldTarget,
} from './predict/consoleBalance';
export type { ConsoleBalanceInput, ConsoleBalanceStep, ConsoleCompactLevel } from './predict/consoleBalance';
export { forecastCacheSession } from './predict/forecastSession';
import { palette } from '../../theme/tokens';

/**
 * 窄屏「更多」浮层内的菜单项排版。
 * 触控热区（≥44×44）由 index.css 的移动端全局规则兜底，这里只负责排布与视觉。
 */
const MENU_ITEM_CLASS = 'flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-xs text-secondary-text transition-colors hover:bg-surface hover:text-foreground';

/** 主力吸筹强度徽标样式：与图表圆点配色保持一致 */
const ACCUM_GRADE_STYLES: Record<string, string> = {
  weak: 'border-sky-500/40 bg-sky-500/10 text-sky-400',
  medium: 'border-violet-500/40 bg-violet-500/10 text-violet-400',
  strong: 'border-fuchsia-500/40 bg-fuchsia-500/10 text-fuchsia-400',
};
const ACCUM_GRADE_LABELS: Record<string, string> = { weak: '弱', medium: '中', strong: '强' };
const ACCUM_VERDICT_LABELS: Record<string, string> = {
  validated: '验证有效',
  neutral: '中性',
  failed: '验证失败',
  pending: '待验证',
};
const ACCUM_ALERT_STORAGE_PREFIX = 'dsa:capital-accum-alert:';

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
    next_day_prob_raw?: number;
    next_day_prob_calibration?: string;
    next_day_direction?: string;
    next_day_confidence?: number;
    next_day_confidence_components?: Record<string, unknown>;
    next_day_action?: string;
    next_day_action_label?: string;
    next_day_action_reason?: string;
    next_day_range_low?: number;
    next_day_range_high?: number;
    next_day_range_level?: number;
    next_day_range_source?: string;
    next_day_rel_strength_pct?: number;
    next_day_rel_strength_rank?: number;
    next_day_rel_strength_band?: string;
    next_day_rel_strength_n?: number;
    next_day_rel_strength_industry_pct?: number;
    next_day_rel_strength_industry_rank?: number;
    next_day_rel_strength_industry_band?: string;
    next_day_rel_strength_industry_n?: number;
    next_day_rel_strength_industry_name?: string;
    next_day_consensus_score?: number;
    next_day_data_quality_score?: number;
    path_calibrated?: boolean;
    path_calibration_factor?: number;
    bull_bear_ratio?: number;
    bull_score?: number;
    bear_score?: number;
    confidence_components?: Record<string, unknown>;
    horizon_profile?: Record<string, unknown>;
    horizon_forecasts?: ForecastSummary['horizonForecasts'];
    interval_width_pct?: number;
    empirical_calibration?: Record<string, Record<string, unknown>>;
    data_freshness?: Record<string, unknown>;
    // 与 ForecastSummary 对齐的修订标记：快照阶段也要直读，避免调用点用 as any 抹掉类型
    direction_revised?: boolean;
    direction_revise_reason?: string | null;
  };
  ai_judgment?: string;
  as_of_date?: string;
  generated_at?: string;
  next_trading_date?: string;
  stock_name?: string;
  // 与 ForecastResponse 对齐：快照里同样携带这些字段，调用点无需 as any
  quality?: ForecastResponse['quality'];
  engine_tier?: ForecastResponse['engineTier'];
  engine_signal?: ForecastResponse['engineSignal'];
  degraded_reason?: ForecastResponse['degradedReason'];
  error?: string;
}

interface PredictionPanelProps {
  stockCode: string;
  /** 个股中文名称：父级已知时传入，用于 K 线图内「名称 + 代号」标识（浏览态尤其需要）。 */
  stockName?: string;
  /**
   * 浏览态（未分析个股）只跑本系统确定性引擎：不排 Kronos 重推理、也不在
   * 8s 后静默升级。
   *
   * 背景：Kronos 首次加载 + 推理在弱机器 / 并发分析时容易撞到后端 90s 硬上限，
   * 面板会直接报「K 线预测超时（>90s）」。浏览态只要求秒开看到行情、凯利与
   * 引擎信号；重推理留在报告页（那里用户已经在等报告，有心理预期）。
   */
  quickOnly?: boolean;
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
  /**
   * 「四价预测 · 甲乙K线分析」卡片插槽：渲染在「近一月预测 vs 实际」之后。
   *
   * 由报告页算好决策对象后传进来（同一份对象也供概览卡使用），保证两处口径一致；
   * 面板本身不重复构建决策，避免同一只票出现两套四价。
   */
  fourPriceConsoleSlot?: React.ReactNode;
  /**
   * 「策略点位」四价（理想买入 / 二次买入 / 止损 / 止盈）。
   *
   * 原先由报告页的独立卡片 `ReportStrategy`（策略点位 · 狙击点位）渲染，
   * 与这里的预测最高/最低、入场状态、次日盘中高度重叠；现并入本面板决策条，
   * 报告页不再单独挂一张卡。
   */
  strategyLevels?: {
    idealBuy?: string;
    secondaryBuy?: string;
    stopLoss?: string;
    takeProfit?: string;
  } | null;
  /**
   * 概览区插槽（市场情绪 / 操作建议 / 趋势预测 / 核心洞察 + 名称价格）。
   *
   * 由报告页把 `ReportOverview`（bare + heroOnly）塞进来，使「概览 + 预测」
   * 成为同一个模块，而不是上下两张卡各说一遍。
   *
   * 也接受 render prop：`directionAside` 是本面板算好的「长线方向」卡，
   * 报告页把它递给 ReportOverview 放在核心洞察右侧（左右合并），
   * 从而不必把预测天数 / 方向状态复制到报告页。
   */
  heroSlot?:
    | React.ReactNode
    | ((ctx: {
        predLen: number;
        directionAside: React.ReactNode;
      }) => React.ReactNode);
}


/** Convert the report's embedded snake_case snapshot to the panel contract. */
function mapInitialForecast(initialData?: ForecastSnapshotData): ForecastResponse | null {
  if (!initialData?.success) return null;
  return {
    success: initialData.success,
    stockCode: initialData.stock_code,
    stockName: initialData.stock_name,
    modelType: initialData.model_type,
    historicalData: initialData.historical_data,
    predictedData: initialData.predicted_data,
    nextTradingDate: initialData.next_trading_date,
    asOfDate: initialData.as_of_date,
    generatedAt: initialData.generated_at,
    summary: initialData.summary ? {
      lastClose: initialData.summary.last_close ?? 0,
      predFinalClose: initialData.summary.pred_final_close ?? 0,
      predChangePct: initialData.summary.pred_change_pct ?? 0,
      predMaxClose: initialData.summary.pred_max_close ?? 0,
      predMinClose: initialData.summary.pred_min_close ?? 0,
      upDays: initialData.summary.up_days ?? 0,
      downDays: initialData.summary.down_days ?? 0,
      upRatio: initialData.summary.up_ratio ?? 0,
      direction: initialData.summary.direction as 'up' | 'down' | 'range' | undefined,
      nextDayGapPct: initialData.summary.next_day_gap_pct,
      maxIntradayAmplitudePct: initialData.summary.max_intraday_amplitude_pct,
      confidence: initialData.summary.confidence,
      dispersionPct: initialData.summary.dispersion_pct,
      reliableHorizon: initialData.summary.reliable_horizon,
      expectedProfitRatio: initialData.summary.expected_profit_ratio,
      dataSource: initialData.summary.data_source,
      directionRevised: initialData.summary.direction_revised,
      directionReviseReason: initialData.summary.direction_revise_reason ?? null,
      nextDayOpen: initialData.summary.next_day_open,
      nextDayHigh: initialData.summary.next_day_high,
      nextDayLow: initialData.summary.next_day_low,
      nextDayClose: initialData.summary.next_day_close,
      nextDayChangePct: initialData.summary.next_day_change_pct,
      nextDayProbUp: initialData.summary.next_day_prob_up,
      nextDayProbRaw: initialData.summary.next_day_prob_raw,
      nextDayProbCalibration: initialData.summary.next_day_prob_calibration,
      nextDayDirection: initialData.summary.next_day_direction as 'up' | 'down' | 'range' | undefined,
      nextDayConfidence: initialData.summary.next_day_confidence,
      nextDayConfidenceComponents: initialData.summary.next_day_confidence_components,
      nextDayAction: initialData.summary.next_day_action as 'buy' | 'sell' | 'hold' | undefined,
      nextDayActionLabel: initialData.summary.next_day_action_label,
      nextDayActionReason: initialData.summary.next_day_action_reason,
      nextDayRangeLow: initialData.summary.next_day_range_low,
      nextDayRangeHigh: initialData.summary.next_day_range_high,
      nextDayRangeLevel: initialData.summary.next_day_range_level,
      nextDayRangeSource: initialData.summary.next_day_range_source,
      nextDayRelStrengthPct: initialData.summary.next_day_rel_strength_pct,
      nextDayRelStrengthRank: initialData.summary.next_day_rel_strength_rank,
      nextDayRelStrengthBand: initialData.summary.next_day_rel_strength_band,
      nextDayRelStrengthN: initialData.summary.next_day_rel_strength_n,
      nextDayRelStrengthIndustryPct: initialData.summary.next_day_rel_strength_industry_pct,
      nextDayRelStrengthIndustryRank: initialData.summary.next_day_rel_strength_industry_rank,
      nextDayRelStrengthIndustryBand: initialData.summary.next_day_rel_strength_industry_band,
      nextDayRelStrengthIndustryN: initialData.summary.next_day_rel_strength_industry_n,
      nextDayRelStrengthIndustryName: initialData.summary.next_day_rel_strength_industry_name,
      nextDayConsensusScore: initialData.summary.next_day_consensus_score,
      nextDayDataQualityScore: initialData.summary.next_day_data_quality_score,
      pathCalibrated: initialData.summary.path_calibrated,
      pathCalibrationFactor: initialData.summary.path_calibration_factor,
      bullBearRatio: initialData.summary.bull_bear_ratio,
      bullScore: initialData.summary.bull_score,
      bearScore: initialData.summary.bear_score,
      confidenceComponents: initialData.summary.confidence_components,
      horizonProfile: initialData.summary.horizon_profile,
      horizonForecasts: initialData.summary.horizon_forecasts,
      intervalWidthPct: initialData.summary.interval_width_pct,
      empiricalCalibration: initialData.summary.empirical_calibration,
      dataFreshness: initialData.summary.data_freshness,
    } : undefined,
    quality: initialData.quality ?? undefined,
    aiJudgment: initialData.ai_judgment,
    engineTier: initialData.engine_tier,
    engineSignal: initialData.engine_signal,
    degradedReason: initialData.degraded_reason,
  };
}

const MODEL_OPTIONS = [
  { value: 'kronos-mini',  label: 'Kronos-mini（4.1M 极速）' },
  { value: 'kronos-small', label: 'Kronos-small（24.7M 均衡）' },
  { value: 'kronos-base',  label: 'Kronos-base（102M 精准）' },
];

/** 预测来源分层徽标：AI 大模型 / 本系统引擎 / 随机游走 / 最简兜底 */
const TIER_META: Record<string, { label: string; className: string }> = {
  kronos: { label: 'AI 预测', className: 'bg-blue-500/10 text-blue-500 border-blue-500/25' },
  engine: { label: '本系统引擎', className: 'bg-forecast/10 text-forecast border-forecast/25' },
  random: { label: '随机游走', className: 'bg-purple-500/10 text-purple-500 border-purple-500/25' },
  fallback: { label: '兜底', className: 'bg-gray-500/10 text-gray-500 border-gray-500/25' },
};

/** 数据性质标识：实时（绿色脉动点）/ 预测（紫色点）。
 *  short 用于四列窄指标卡：只保留首字「实」，避免「实时」二字把标签挤出卡片外。 */
const DataTag: React.FC<{ kind: 'realtime' | 'forecast'; className?: string; short?: boolean }> = ({ kind, className = '', short = false }) => (
  <span
    className={`inline-flex shrink-0 items-center gap-1 rounded-full border py-px text-caption font-bold leading-none ${
      kind === 'realtime'
        ? 'border-success/25 bg-success/10 text-success'
        : 'border-forecast/25 bg-forecast/10 text-forecast'
    } ${short ? 'px-1' : 'px-1.5'} ${className}`}
  >
    <span className={`h-1 w-1 rounded-full ${kind === 'realtime' ? 'animate-pulse bg-success' : 'bg-forecast'}`} />
    {short && kind === 'realtime' ? '实' : kind === 'realtime' ? uiText('auto.components.407') : uiText('auto.components.110')}
  </span>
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
    <div className="flex min-w-0 flex-col items-center justify-center rounded-lg border bg-card/30 px-1.5 py-1.5 transition-all hover:bg-card/60">
      <span className="mb-1 inline-flex max-w-full items-center justify-center gap-0.5 text-caption font-medium uppercase tracking-normal text-muted-text">
        <span className="min-w-0 truncate">{name}</span>
        <DataTag kind="realtime" short />
      </span>
      <span className="mb-1.5 font-mono text-sm font-bold text-foreground">{val}</span>
      <span className={`rounded-full border px-2 py-0.5 text-caption ${colorCls}`}>
        {signal}
      </span>
    </div>
  );

  // 外层边框 / 底色 / 内边距由宿主行提供：本矩阵与「策略点位」左右合并成一行
  return (
    <div className="grid min-w-0 grid-cols-4 gap-1.5">
      {renderSignal('MACD', lastMacd.toFixed(2), macdSignal, macdColor)}
      {renderSignal('RSI(14)', lastRsi.toFixed(1), rsiSignal, rsiColor)}
      {renderSignal('KDJ', `${lastK.toFixed(1)}/${lastJ.toFixed(1)}`, kdjSignal, kdjColor)}
      {renderSignal('BOLL', lastClose.toFixed(2), bollSignal, bollColor)}
    </div>
  );
});


// 是否在「预测剧本与关键价位」卡上展示「{偏多/偏弱} · {逢低买入/逢高抛出}」交易建议徽章。
// 2026-10-07 置 false：1 日回测（100 只 / 792 条）显示次日方向 / 动作无预测力（方向甚至相反），
// 故改为中性的「非交易信号」标注。数据字段 scenario.advice 仍保留在响应中，未做删除。
// 采用开关而非删除以保留回滚能力；置 true 即可恢复原徽章。
const ENABLE_SCENARIO_ADVICE_BADGE = false;

// 是否在标题栏展示「引擎 {评分} {动作} · 高潮 {n}/4」引擎 v3.x 信号徽标。
// 2026-10-07 置 false：其中「评分 / 动作」属交易语义，与后端 ai_judgment 同步下线，
// 改为中性的「非交易信号」标注。engineSignal 结构化字段仍保留在响应中，未做删除。
// 采用开关而非删除以保留回滚能力；置 true 即可恢复原徽标。
const ENABLE_ENGINE_SIGNAL_CHIP = false;

// 面板内各处「非交易信号」标注是否渲染。
// 2026-10-07 置 false：收敛为仅在标题栏保留一处全局声明，避免同一面板出现多个重复标签。
// 采用开关而非删除以保留回滚能力；置 true 即可恢复「下一交易日建议」主徽标与「短线动作」卡标注。
const SHOW_INLINE_NON_TRADING_LABELS = false;

// 后台刷新失败后的重试退避（跨境弱网下瞬时丢包常见，3s 固定间隔容易连败三轮）：
// 3s → 8s → 15s，总窗口约 26s，覆盖一次链路抖动或 API 重启冷启动。
const BACKGROUND_RETRY_DELAYS_MS = [3000, 8000, 15000];

export const PredictionPanel: React.FC<PredictionPanelProps> = ({
  stockCode,
  stockName,
  quickOnly = false,
  initialData,
  onPriceUpdate,
  onForecastUpdate,
  initialAiJudgment,
  signalAttribution,
  fourPriceConsoleSlot,
  strategyLevels,
  heroSlot,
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
  const cachedForecast = React.useMemo(() => {
    const cached = loadForecastCache<ForecastResponse>(stockCode, cacheScope);
    return cached && isForecastCacheUsable(cached) ? cached : null;
  }, [stockCode, cacheScope]);
  const initialForecast = React.useMemo(
    () => mapInitialForecast(initialData),
    [initialData],
  );
  const [loading,      setLoading]      = useState(false);
  const [bgLoading,    setBgLoading]    = useState(false);
  const [loadingStage, setLoadingStage] = useState<'fast' | 'kronos' | null>(null);
  const [error,        setError]        = useState<string | null>(null);
  const [data,         setData]         = useState<ForecastResponse | null>(
    () => cachedForecast ?? initialForecast,
  );
  const [aiJudgment,   setAiJudgment]   = useState<string | null>(
    () => initialAiJudgment || cachedForecast?.aiJudgment || null,
  );
  const [showAdv,      setShowAdv]      = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isMobile,     setIsMobile]     = useState(window.innerWidth < 768);
  const [chartHeight,  setChartHeight]  = useState(window.innerWidth < 768 ? 450 : 600);

  // 两栏高度找平：量过真实像素后决定是否搬动下下交易日预测、是否需要纵向压缩。
  // 结论按布局签名绑定，换股 / 换参数后旧结论自动失效，不需要额外的重置 effect。
  const [balancePlan, setBalancePlan] = useState<{
    signature: string;
    secondMovedRight: boolean;
    /** 已进入纵向压缩的一栏 */
    compactSide: 'none' | 'left' | 'right';
    /** 压缩档位：0 未压、1 收间距、2 收间距 + 字号 */
    compactLevel: ConsoleCompactLevel;
    /** 压缩前的绝对高度差，用于判断压缩是否真的有效 */
    compactBaseDiff: number;
  } | null>(null);
  const leftColumnRef = useRef<HTMLDivElement | null>(null);
  const rightColumnRef = useRef<HTMLDivElement | null>(null);
  // 同一份布局已经试过的找平动作，防止「收起→展开→收起」来回搬
  const balanceTriedRef = useRef<{ signature: string; tried: ConsoleBalanceStep[] }>({
    signature: '',
    tried: [],
  });
  // 已被折叠隐藏的块，换股 / 换参数时要还原
  const balanceFoldedRef = useRef<HTMLElement[]>([]);
  const balanceFoldedSignatureRef = useRef('');
  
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

  // ── 主力吸筹监测：区间标注 + 早期信号弹窗/声音预警 ─────────────────────
  const [accumulation, setAccumulation] = useState<CapitalAccumulationAnalysis | null>(null);
  const [accumToast, setAccumToast] = useState<{ text: string; grade: string } | null>(null);
  useEffect(() => {
    if (!accumToast) return;
    const timer = window.setTimeout(() => setAccumToast(null), 8000);
    return () => window.clearTimeout(timer);
  }, [accumToast]);

  // ── 主力吸筹「准备买入」预案：从吸筹区间 + 四价动态预测收敛成一份可确认的下单预案 ──
  // 账户与持仓共用交易台的 SWR key，避免再建一套账户状态；失败时静默降级为「账户未就绪」。
  const [buyPrepOpen, setBuyPrepOpen] = useState(false);
  const [buyPrepDone, setBuyPrepDone] = useState<string | null>(null);
  useEffect(() => {
    if (!buyPrepDone) return;
    const timer = window.setTimeout(() => setBuyPrepDone(null), 5000);
    return () => window.clearTimeout(timer);
  }, [buyPrepDone]);
  // 只有用户点开「准备买入」才取账户/持仓：避免每个个股详情页都多发两个请求，
  // 也让未使用模拟盘的用户完全不感知该链路（失败不触发全局告警）。
  const { data: simAccount } = useSWR(buyPrepOpen ? 'sim-account' : null, () => simApi.getAccount(), {
    revalidateOnFocus: false,
    shouldRetryOnError: false,
  });
  const accountId = simAccount?.id ?? null;
  const { data: simPositionsRaw } = useSWR(
    buyPrepOpen && accountId ? ['sim-positions', accountId] : null,
    () => simApi.listPositions(accountId as number),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  const simPositions: SimPosition[] = React.useMemo(
    () => (Array.isArray(simPositionsRaw) ? simPositionsRaw : []),
    [simPositionsRaw],
  );

  const { notificationsEnabled } = useUIStore();
  const { isT0: isTrackedT0, toggleT0 } = useT0Store();
  const isTracked = isTrackedT0(stockCode);

  // 甲乙综合评分：与「甲乙K线分析」同源展示（同一评分链路），5 分钟定时刷新；
  // 数据时间取快照 meta.generatedAt，让用户看到评分新鲜度。
  const { data: scoreLookup } = useSWR(
    stockCode ? ['jiayi-score-stocks', stockCode] : null,
    () => jiayiScoreApi.getStocks([stockCode]),
    { refreshInterval: 5 * 60 * 1000, dedupingInterval: 5 * 60 * 1000, revalidateOnFocus: false },
  );
  const jiayiScoreItem = stockCode ? scoreLookup?.items?.[stockCode] ?? null : null;

  // 用于丢弃过期响应的请求序号（解决竞态：慢请求后返回覆盖快请求结果）
  const requestGenRef = useRef(0);
  // 加载态按「手动 / 后台」各自编号：全局 gen 只负责数据先后（旧结果丢弃），
  // 但加载态必须分模式清理——否则手动请求被后台请求顶掉后，按钮会永远停在「预测中…」。
  const manualGenRef = useRef(0);
  const bgGenRef = useRef(0);
  const activeRequestCountRef = useRef(0);
  const retryTimerRef = useRef<number | null>(null);
  const backgroundUpgradeTimerRef = useRef<number | null>(null);
  // 上一个 stockCode，用于在 stockCode 变化时清空旧数据（避免旧股 K 线/摘要/分时残留）
  const prevStockCodeRef = useRef<string | null>(null);
  // 保存最新 params 的 ref，供不随 params 更新的闭包读取最新值
  const paramsRef = useRef(params);
  useEffect(() => { paramsRef.current = params; }, [params]);
  // MA5 策略快照最新值（供 fetchPrediction 透传后端协调注入；避免 useCallback 闭包旧值）
  const strategyRef = useRef<MA5StrategyResult | null>(null);
  const fetchPredictionRef = useRef<(
    predLen?: number,
    isBackground?: boolean,
    retryCount?: number,
    fastOnly?: boolean,
  ) => Promise<void>>(
    async () => undefined,
  );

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

  // 主力吸筹区间：日线面板可见时拉取一次，之后 30s 增量刷新（盘中可感知当日吸筹信号）。
  // 仅在首次出现某个「起点日期」的信号时弹窗 + 声音，避免刷新重复打扰。
  useEffect(() => {
    if (!stockCode) return;
    let cancelled = false;
    const load = async (refresh: boolean) => {
      try {
        const result = await getCapitalAccumulation(stockCode, {
          limit: 320,
          includeRealtime: !isHistoricalSnapshot,
          refresh,
        });
        if (cancelled) return;
        setAccumulation(result);
        const signal = result.earlySignal;
        if (!signal || isHistoricalSnapshot) return;
        const startDate = signal.zonePreview?.startDate ?? signal.triggerDate;
        let seen = '';
        try { seen = localStorage.getItem(`${ACCUM_ALERT_STORAGE_PREFIX}${stockCode}`) ?? ''; } catch { /* ignore */ }
        if (seen === startDate) return;
        try { localStorage.setItem(`${ACCUM_ALERT_STORAGE_PREFIX}${stockCode}`, startDate); } catch { /* ignore */ }
        playBeep({ frequency: 660, endFrequency: 1320, duration: 0.35 });
        sendNotification(`${stockCode} 主力吸筹预警`, signal.message);
        setAccumToast({ text: signal.message, grade: signal.zonePreview?.grade ?? 'weak' });
      } catch {
        /* 吸筹监测失败不影响预测主流程 */
      }
    };
    load(false);
    const timer = window.setInterval(() => load(true), 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [stockCode, isHistoricalSnapshot]);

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
    const params = { periods: ['day'] as KLinePeriod[], withAnnotations: false, fast: true, fullHistory: true };
    const cached = klineApi.getCachedMultiPeriodKLine(stockCode, params);
    const cachedBars = cached?.periods?.find((item) => item.period === 'day')?.bars;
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
    // 本地日线可能在分析任务停更时落后：每 5 分钟静默重取一次全量历史，
    // 让图表日期自动跟上最新交易日，无需手动刷新页面（后端有 5 分钟缓存）。
    const historyTimer = window.setInterval(() => load(true), 300_000);
    return () => {
      cancelled = true;
      if (revalidateTimer) window.clearTimeout(revalidateTimer);
      window.clearInterval(historyTimer);
    };
  }, [stockCode]);

  // 页面隐藏且开启通知时，检测到买入信号立即推送（不打断用户浏览）
  useEffect(() => {
    // 交易类信号推送已下线（2026-10-06）：1 日回测（100 只 / 792 条）显示次日方向 / 动作
    // 无预测力、方向甚至相反，故不再推送「检测到买入信号」等交易类通知。
    // 采用开关而非删除以保留回滚能力；置 true 即可恢复原逻辑。
    const ENABLE_BULLISH_SIGNAL_PUSH = false;
    if (!ENABLE_BULLISH_SIGNAL_PUSH) return;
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
  const fetchPrediction = useCallback(async (
    predLen?: number,
    isBackground = false,
    retryCount = 0,
    fastOnly = false,
  ) => {
    if (isBackground && activeRequestCountRef.current > 0) {
      return;
    }
    activeRequestCountRef.current += 1;
    // 记录本次请求的 generation，并立即递增全局序号
    const myGen = ++requestGenRef.current;
    // 加载态用「同模式」序号判定：后台请求顶掉手动请求时，手动 loading 仍能被正确清掉
    const myModeGen = isBackground ? ++bgGenRef.current : ++manualGenRef.current;
    const p = paramsRef.current;
    const effectivePredLen = predLen ?? p.predLen;
    // 浏览态一律走确定性引擎（含 60s 后台刷新与手动刷新），避免撞后端 90s 推理上限
    const effectiveFastOnly = fastOnly || quickOnly;

    if (!isBackground && !effectiveFastOnly && backgroundUpgradeTimerRef.current) {
      window.clearTimeout(backgroundUpgradeTimerRef.current);
      backgroundUpgradeTimerRef.current = null;
    }

    if (isBackground) {
      setBgLoading(true);
    } else {
      setLoading(true);
      setLoadingStage(effectiveFastOnly ? 'fast' : 'kronos');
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
        fastOnly: effectiveFastOnly,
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
        if (effectiveFastOnly && !isBackground && !quickOnly) {
          // 首屏先展示本地引擎的快速结果；Kronos 在用户已经看到内容后再静默升级。
          if (backgroundUpgradeTimerRef.current) {
            window.clearTimeout(backgroundUpgradeTimerRef.current);
          }
          backgroundUpgradeTimerRef.current = window.setTimeout(() => {
            backgroundUpgradeTimerRef.current = null;
            void fetchPredictionRef.current(undefined, true, 0, false);
          }, 8_000);
        }
        if (isBackground) setError(null); // 后台刷新成功，清除可能存在的重试提示
      } else {
        const errMsg = result.error || '获取预测失败，请检查股票代码或稍后重试';
        if (isBackground && retryCount < 3) {
          setError(`数据更新失败，正在尝试重新连接 (${retryCount + 1}/3)...`);
          if (retryTimerRef.current) window.clearTimeout(retryTimerRef.current);
          retryTimerRef.current = window.setTimeout(
            () => void fetchPredictionRef.current(predLen, true, retryCount + 1),
            BACKGROUND_RETRY_DELAYS_MS[retryCount] ?? BACKGROUND_RETRY_DELAYS_MS[BACKGROUND_RETRY_DELAYS_MS.length - 1],
          );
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
        if (retryTimerRef.current) window.clearTimeout(retryTimerRef.current);
        retryTimerRef.current = window.setTimeout(
          () => void fetchPredictionRef.current(predLen, true, retryCount + 1),
          BACKGROUND_RETRY_DELAYS_MS[retryCount] ?? BACKGROUND_RETRY_DELAYS_MS[BACKGROUND_RETRY_DELAYS_MS.length - 1],
        );
        return;
      }
      setError(errMsg);
      // 后台刷新失败仅面板内提示，不弹全局弹窗打扰（手动操作失败才弹）
      if (!isBackground) {
        useGlobalAlertStore.getState().showAlert('network_error', undefined);
      }
    } finally {
      activeRequestCountRef.current = Math.max(0, activeRequestCountRef.current - 1);
      // 只清自己这一模式的加载态；被更新请求顶掉时也必须清，否则按钮会卡在「预测中…」
      if (isBackground) {
        if (myModeGen === bgGenRef.current) setBgLoading(false);
      } else if (myModeGen === manualGenRef.current) {
        setLoading(false);
        setLoadingStage(null);
      }
    }
  }, [stockCode, quickOnly, onPriceUpdate, onForecastUpdate]);

  useEffect(() => {
    fetchPredictionRef.current = fetchPrediction;
  }, [fetchPrediction]);

  useEffect(() => () => {
    if (retryTimerRef.current) window.clearTimeout(retryTimerRef.current);
    if (backgroundUpgradeTimerRef.current) {
      window.clearTimeout(backgroundUpgradeTimerRef.current);
    }
  }, []);

  useEffect(() => {
    // 切换个股：立即清空前一个股的状态，避免旧 K 线/摘要/分时数据与新股票信息粘连
    const prevCode = prevStockCodeRef.current;
    if (prevCode !== null && prevCode !== stockCode) {
      if (retryTimerRef.current) {
        window.clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
      if (backgroundUpgradeTimerRef.current) {
        window.clearTimeout(backgroundUpgradeTimerRef.current);
        backgroundUpgradeTimerRef.current = null;
      }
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
        nextTradingDate: initialData.next_trading_date,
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
          reliableHorizon:         initialData.summary.reliable_horizon,
          expectedProfitRatio:     initialData.summary.expected_profit_ratio,
          dataSource:              initialData.summary.data_source,
          directionRevised:        initialData.summary.direction_revised,
          directionReviseReason:   initialData.summary.direction_revise_reason ?? null,
          nextDayOpen:              initialData.summary.next_day_open,
          nextDayHigh:              initialData.summary.next_day_high,
          nextDayLow:               initialData.summary.next_day_low,
          nextDayClose:             initialData.summary.next_day_close,
          nextDayChangePct:         initialData.summary.next_day_change_pct,
          nextDayProbUp:            initialData.summary.next_day_prob_up,
          nextDayProbRaw:           initialData.summary.next_day_prob_raw,
          nextDayProbCalibration:   initialData.summary.next_day_prob_calibration,
          nextDayDirection:         initialData.summary.next_day_direction as 'up' | 'down' | 'range' | undefined,
          nextDayConfidence:        initialData.summary.next_day_confidence,
          nextDayConfidenceComponents: initialData.summary.next_day_confidence_components,
          nextDayAction:            initialData.summary.next_day_action as 'buy' | 'sell' | 'hold' | undefined,
          nextDayActionLabel:       initialData.summary.next_day_action_label,
          nextDayActionReason:      initialData.summary.next_day_action_reason,
          nextDayRangeLow:          initialData.summary.next_day_range_low,
          nextDayRangeHigh:         initialData.summary.next_day_range_high,
          nextDayRangeLevel:        initialData.summary.next_day_range_level,
          nextDayRangeSource:       initialData.summary.next_day_range_source,
          nextDayRelStrengthPct:    initialData.summary.next_day_rel_strength_pct,
          nextDayRelStrengthRank:   initialData.summary.next_day_rel_strength_rank,
          nextDayRelStrengthBand:   initialData.summary.next_day_rel_strength_band,
          nextDayRelStrengthN:      initialData.summary.next_day_rel_strength_n,
          nextDayRelStrengthIndustryPct:  initialData.summary.next_day_rel_strength_industry_pct,
          nextDayRelStrengthIndustryRank: initialData.summary.next_day_rel_strength_industry_rank,
          nextDayRelStrengthIndustryBand: initialData.summary.next_day_rel_strength_industry_band,
          nextDayRelStrengthIndustryN:    initialData.summary.next_day_rel_strength_industry_n,
          nextDayRelStrengthIndustryName: initialData.summary.next_day_rel_strength_industry_name,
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
        quality:        initialData.quality ?? undefined,
        aiJudgment:     initialData.ai_judgment,
        engineTier:     initialData.engine_tier,
        engineSignal:   initialData.engine_signal,
        degradedReason: initialData.degraded_reason,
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
      const hasImmediateForecast = Boolean(cachedForecast || initialForecast);
      void fetchPrediction(undefined, hasImmediateForecast, 0, !hasImmediateForecast);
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

  /**
   * 预测四价口径统一（详情页改读评分快照）。
   *
   * 背景：Kronos 是采样模型，详情页的实时推理与后台批量评分快照是**两次独立采样**，
   * 同一只票会出现「详情页 开/收 19.01/19.05、评分卡 开/收 19.01/18.98」这类打架。
   * 故命中「Kronos 面板」快照时，本面板的四价一律改读快照，与列表页/评分卡片同源。
   *
   * 随之停用快照未覆盖的**价格衍生字段**（跳空/振幅/预测区间/波动风险）：它们由实时
   * 那一轮的 OHLC 算出，与所展示的快照四价不属同一轮采样，留着就会自相矛盾。
   *
   * 例外：未入选评分池的「全量四价」兜底档（`source: "engine"`，本地确定性引擎）**不再
   * 覆盖本卡**——这张卡是 Kronos 模型卡，四价必须给 Kronos 口径；引擎那组改在下方
   * 「甲乙综合评分」卡片里并排对照（见 `scoreKronosPrediction`），
   * 否则两处并排的都是同一组引擎数字，收盘后无从对比。
   */
  const quickScoreSummary = React.useMemo<ForecastSummary | null>(() => {
    const snap = jiayiScoreItem?.prediction;
    const lastClose = snap?.prevClose;
    if (!snap || !Number.isFinite(lastClose) || Number(lastClose) <= 0) {
      return null;
    }
    const open = snap.open ?? undefined;
    const high = snap.high ?? undefined;
    const low = snap.low ?? undefined;
    const close = snap.close ?? undefined;
    if (![open, high, low, close].some((value) => Number.isFinite(value))) {
      return null;
    }

    const finalClose = close ?? lastClose!;
    const changePct = snap.changePct
      ?? ((finalClose / lastClose!) - 1) * 100;
    const direction = changePct > 0 ? 'up' : changePct < 0 ? 'down' : 'range';
    return {
      lastClose: lastClose!,
      predFinalClose: finalClose,
      predChangePct: changePct,
      predMaxClose: high ?? finalClose,
      predMinClose: low ?? finalClose,
      upDays: changePct > 0 ? 1 : 0,
      downDays: changePct < 0 ? 1 : 0,
      upRatio: snap.probUp ?? 50,
      direction,
      confidence: snap.confidence ?? undefined,
      nextDayOpen: open,
      nextDayHigh: high,
      nextDayLow: low,
      nextDayClose: close,
      nextDayChangePct: changePct,
      nextDayProbUp: snap.probUp ?? undefined,
      nextDayProbRaw: snap.probRaw ?? undefined,
      nextDayProbCalibration: snap.probCalibration ?? undefined,
      nextDayDirection: direction,
      nextDayConfidence: snap.confidence ?? undefined,
      nextDayRawOpen: snap.rawOpen ?? undefined,
      nextDayRawHigh: snap.rawHigh ?? undefined,
      nextDayRawLow: snap.rawLow ?? undefined,
      nextDayRawClose: snap.rawClose ?? undefined,
      nextDayModelRawOpen: snap.modelRawOpen ?? undefined,
      nextDayModelRawHigh: snap.modelRawHigh ?? undefined,
      nextDayModelRawLow: snap.modelRawLow ?? undefined,
      nextDayModelRawClose: snap.modelRawClose ?? undefined,
      nextDayFusion: snap.fusion,
      // L3 收盘区间只认快照自带的 range_low/high；旧快照没有该字段时不拿
      // 预测最高/最低冒充「80% 覆盖区间」，否则标签与实际口径不符。
      nextDayRangeLow: snap.rangeLow ?? undefined,
      nextDayRangeHigh: snap.rangeHigh ?? undefined,
      nextDayRangeLevel: snap.rangeLevel ?? undefined,
      nextDayRangeSource: snap.rangeSource ?? undefined,
      // L4 全市场 + 行业中性：评分快照的 prediction 已带这两个口径，
      // 面板只做透传，不在前端重算分位。
      nextDayRelStrengthPct: snap.relStrengthPct ?? undefined,
      nextDayRelStrengthRank: snap.relStrengthRank ?? undefined,
      nextDayRelStrengthBand: snap.relStrengthBand ?? undefined,
      nextDayRelStrengthN: snap.relStrengthN ?? undefined,
      nextDayRelStrengthIndustryPct: snap.relStrengthIndustryPct ?? undefined,
      nextDayRelStrengthIndustryRank: snap.relStrengthIndustryRank ?? undefined,
      nextDayRelStrengthIndustryBand: snap.relStrengthIndustryBand ?? undefined,
      nextDayRelStrengthIndustryN: snap.relStrengthIndustryN ?? undefined,
      nextDayRelStrengthIndustryName: snap.relStrengthIndustryName ?? undefined,
      // 数据源标注跟随四价来源：台账覆盖为「入库台账」，否则为「评分快照」
      dataSource: snap.ledgerSynced ? '入库台账' : '评分快照',
      dataFreshness: {
        asOfDate: snap.asOfDate ?? scoreLookup?.meta?.tradeDate,
        effectiveTradingDate: snap.targetDate,
        generatedAt: scoreLookup?.meta?.generatedAt,
      },
    };
  }, [
    jiayiScoreItem,
    scoreLookup?.meta?.generatedAt,
    scoreLookup?.meta?.tradeDate,
  ]);

  const projection = React.useMemo(() => {
    const snap = jiayiScoreItem?.prediction;
    // 「预测日 / 数据截至」的 K 线口径兜底（仅在快照未带日期时使用）
    const klineTargetDate = data?.nextTradingDate || data?.predictedData?.find((bar) => {
      const lastHistoricalDate = data?.historicalData?.at(-1)?.date;
      return bar.date && lastHistoricalDate && bar.date > lastHistoricalDate;
    })?.date;
    const klineAsOfDate = data?.asOfDate || data?.historicalData?.at(-1)?.date;
    // 本卡自身口径：详情页这一次 Kronos 实时推理的四价。
    const liveProjection = {
      summary: summary ?? quickScoreSummary,
      generatedAt: data?.generatedAt,
      nextTradingDate: klineTargetDate,
      asOfDate: klineAsOfDate,
      synced: false,
    };
    const liveSummary = liveProjection.summary;
    if (!liveSummary || !snap || snap.open == null || snap.prevClose == null) {
      return liveProjection;
    }
    // 只有「Kronos 面板」快照才与列表页同源；本地引擎兜底档按上面例外处理。
    // 例外：命中入库台账覆盖（ledgerSynced，与四强榜同源）时强制走下方同步分支，
    // 不再因 source!=='panel'（如台账 engine 档）回退到本卡实时推理四价。
    if (snap.source !== 'panel' && !snap.ledgerSynced) {
      // 四价仍用本卡实时推理，但横截面强弱与四价来源无关：目标日一致时透出，
      // 让引擎兜底档也能看到全市场 / 行业中性排名；日期不一致则不跨日拼接。
      const sameTarget = Boolean(snap.targetDate && klineTargetDate)
        && String(snap.targetDate).slice(0, 10) === String(klineTargetDate).slice(0, 10);
      if (!sameTarget) {
        return liveProjection;
      }
      return {
        ...liveProjection,
        summary: {
          ...liveSummary,
          nextDayRelStrengthPct: snap.relStrengthPct ?? liveSummary.nextDayRelStrengthPct,
          nextDayRelStrengthRank: snap.relStrengthRank ?? liveSummary.nextDayRelStrengthRank,
          nextDayRelStrengthBand: snap.relStrengthBand ?? liveSummary.nextDayRelStrengthBand,
          nextDayRelStrengthN: snap.relStrengthN ?? liveSummary.nextDayRelStrengthN,
          nextDayRelStrengthIndustryPct:
            snap.relStrengthIndustryPct ?? liveSummary.nextDayRelStrengthIndustryPct,
          nextDayRelStrengthIndustryRank:
            snap.relStrengthIndustryRank ?? liveSummary.nextDayRelStrengthIndustryRank,
          nextDayRelStrengthIndustryBand:
            snap.relStrengthIndustryBand ?? liveSummary.nextDayRelStrengthIndustryBand,
          nextDayRelStrengthIndustryN:
            snap.relStrengthIndustryN ?? liveSummary.nextDayRelStrengthIndustryN,
          nextDayRelStrengthIndustryName:
            snap.relStrengthIndustryName ?? liveSummary.nextDayRelStrengthIndustryName,
        },
      };
    }
    const closeForPct = snap.close;
    return {
      synced: true,
      // 入库台账标记：四价/锚点/L3 来自次日预测台账（与四强榜同源）
      ledgerSynced: Boolean(snap.ledgerSynced),
      // 生成时间同步改为快照时间，否则「生成 x」与所显示的四价对不上
      generatedAt: scoreLookup?.meta?.generatedAt ?? data?.generatedAt,
      // 日期也必须跟着四价走：四价读的是评分快照（锚点 10-09、目标 10-12），
      // 而 K 线接口的 asOfDate 可能停在更早的交易日，两者拼在一张卡上就会出现
      // 「数据截至 09-30 / 预测 10-08」却配一组锚定 10-09 的四价。
      nextTradingDate: snap.targetDate || klineTargetDate,
      asOfDate: snap.asOfDate || klineAsOfDate,
      summary: {
        ...liveSummary,
        // 主显示 = 快照融合四价（Kronos 原始 + 多维市场支持 + 新闻动态）。
        nextDayOpen: snap.open,
        nextDayHigh: snap.high ?? liveSummary.nextDayHigh,
        nextDayLow: snap.low ?? liveSummary.nextDayLow,
        nextDayClose: closeForPct ?? liveSummary.nextDayClose,
        // 模型原始四价作为对照副行；融合归因一并透出。
        nextDayModelRawOpen: snap.modelRawOpen ?? snap.open,
        nextDayModelRawHigh: snap.modelRawHigh ?? snap.high ?? liveSummary.nextDayModelRawHigh,
        nextDayModelRawLow: snap.modelRawLow ?? snap.low ?? liveSummary.nextDayModelRawLow,
        nextDayModelRawClose: snap.modelRawClose ?? snap.close ?? liveSummary.nextDayModelRawClose,
        nextDayFusion: snap.fusion ?? liveSummary.nextDayFusion,
        lastClose: snap.prevClose,
        nextDayChangePct: closeForPct != null
          ? (closeForPct / snap.prevClose - 1) * 100
          : snap.changePct ?? undefined,
        nextDayConfidence: snap.confidence ?? liveSummary.nextDayConfidence,
        // L3/L4 与四价同源：快照有值就用快照，避免「四价来自快照、概率/区间来自实时推理」口径打架。
        nextDayProbUp: snap.probUp ?? liveSummary.nextDayProbUp,
        nextDayProbRaw: snap.probRaw ?? liveSummary.nextDayProbRaw,
        nextDayProbCalibration: snap.probCalibration ?? liveSummary.nextDayProbCalibration,
        nextDayRangeLow: snap.rangeLow ?? liveSummary.nextDayRangeLow,
        nextDayRangeHigh: snap.rangeHigh ?? liveSummary.nextDayRangeHigh,
        nextDayRangeLevel: snap.rangeLevel ?? liveSummary.nextDayRangeLevel,
        nextDayRangeSource: snap.rangeSource ?? liveSummary.nextDayRangeSource,
        nextDayRelStrengthPct: snap.relStrengthPct ?? liveSummary.nextDayRelStrengthPct,
        nextDayRelStrengthRank: snap.relStrengthRank ?? liveSummary.nextDayRelStrengthRank,
        nextDayRelStrengthBand: snap.relStrengthBand ?? liveSummary.nextDayRelStrengthBand,
        nextDayRelStrengthN: snap.relStrengthN ?? liveSummary.nextDayRelStrengthN,
        nextDayRelStrengthIndustryPct:
          snap.relStrengthIndustryPct ?? liveSummary.nextDayRelStrengthIndustryPct,
        nextDayRelStrengthIndustryRank:
          snap.relStrengthIndustryRank ?? liveSummary.nextDayRelStrengthIndustryRank,
        nextDayRelStrengthIndustryBand:
          snap.relStrengthIndustryBand ?? liveSummary.nextDayRelStrengthIndustryBand,
        nextDayRelStrengthIndustryN:
          snap.relStrengthIndustryN ?? liveSummary.nextDayRelStrengthIndustryN,
        nextDayRelStrengthIndustryName:
          snap.relStrengthIndustryName ?? liveSummary.nextDayRelStrengthIndustryName,
        // 数据源标注跟随四价来源（spread 的 liveSummary.dataSource 描述的是实时推理，
        // 与所显示的快照/台账四价不符）：台账覆盖为「入库台账」，否则为「评分快照」。
        dataSource: snap.ledgerSynced ? '入库台账' : '评分快照',
        nextDayGapPct: undefined,
        maxIntradayAmplitudePct: undefined,
        nextDayPredAmplitudePct: undefined,
        nextDayRecentAmplitudePct: undefined,
        nextDayAmplitudeRatio: undefined,
        nextDayRangeRisk: null,
      },
    };
  }, [summary, quickScoreSummary, jiayiScoreItem, scoreLookup?.meta?.generatedAt, data]);

  /**
   * 详情页这次实时推理是不是真正的 Kronos。
   *
   * 后端在成功响应里显式标注 engine_tier：kronos / engine（本系统确定性引擎）/ fallback。
   * 只有 kronos 才是「Kronos 模型」口径；降级档不能冒用这个名号。老载荷缺该字段时按
   * Kronos 处理（与面板标题栏档位徽标「缺字段即不显示」之前的既有行为一致）。
   */
  const liveForecastIsKronos =
    data?.engineTier !== 'engine' && data?.engineTier !== 'fallback' && data?.engineTier !== 'random';

  /**
   * 「甲乙综合评分」卡片旁边再给一组 Kronos 四价。
   *
   * 该卡的四价只有两种口径：命中评分池时是 Kronos 面板，未入选时是本地确定性引擎
   * （全量四价兜底）。后者在详情页与上方 K 线卡不再是同一组数字，收盘后要跟实际、
   * 跟引擎口径对照时就缺了 Kronos 这一侧 —— 这里把详情页这次 Kronos 实时推理的
   * 四价一并传下去，由卡片决定是否并排展示（已是 Kronos 口径时不重复渲染）。
   */
  const scoreKronosPrediction = React.useMemo<JiayiPrediction | null>(() => {
    const live = data?.summary;
    // 收盘前硬性拦截：锚点=今日未收盘时，上游「下一交易日预测」已被隐藏（见
    // KronosNextDayProjection），这里同源的 Kronos 四价也不能再传给评分卡，
    // 否则同一组次日价会从「四价口径对照」里漏出来。
    if (live?.dataFreshness?.anchorUnfinishedToday) return null;
    // 降级档（engine / fallback）的四价就是本地引擎自己算的，不能标成 Kronos；
    // 老载荷没有 engine_tier 时按 Kronos 处理，与面板标题栏的档位徽标同一口径。
    if (!live || !liveForecastIsKronos) return null;
    const { nextDayOpen, nextDayHigh, nextDayLow, nextDayClose } = live;
    if (nextDayOpen == null || nextDayHigh == null || nextDayLow == null || nextDayClose == null) {
      return null;
    }
    const prevClose = Number.isFinite(live.lastClose) && live.lastClose > 0 ? live.lastClose : null;
    return {
      open: nextDayOpen,
      high: nextDayHigh,
      low: nextDayLow,
      close: nextDayClose,
      prevClose,
      confidence: live.nextDayConfidence ?? null,
      probUp: live.nextDayProbUp ?? null,
      changePct: prevClose != null
        ? Number((((nextDayClose - prevClose) / prevClose) * 100).toFixed(2))
        : null,
      // 复用评分卡的四价渲染：口径徽标按「Kronos 面板」显示，与本地引擎那行形成对照。
      source: 'panel',
      rawOpen: null,
      rawHigh: null,
      rawLow: null,
      rawClose: null,
      note: '',
    };
  }, [data, liveForecastIsKronos]);

  /**
   * 本交易日（今天）的预测四价 —— 收盘前拦截次日预测时用它顶上。
   *
   * 来源优先级：
   *   1. 评分快照里上一交易日**收盘后**已生成的那份四价（目标日=今天）；
   *      必须校验「数据日早于今天」：快照若在盘中生成（如旧的 12:05 重算），
   *      它的四价目标日其实是**次日**，属于被拦截的那类，不能拿来当今日预测。
   *   2. 后端随预测返回的 `todayPrediction`（全量四价文件 / 次日预测台账，目标日=今天）。
   *      从未分析过的个股没有评分快照，此前就卡在这一步：锚点未收盘 → 次日预测被拦截
   *      → 今日预测又没人给 → 面板只剩「今日尚未收盘」提示，四价全空。
   */
  const todayPrediction = React.useMemo(() => {
    const todayCn = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' });
    const item = jiayiScoreItem;
    const pred = item?.prediction;
    if (pred) {
      const dataDate = String(item?.tradeDate ?? '').slice(0, 10);
      if (!/^\d{4}-\d{2}-\d{2}$/.test(dataDate)) return null;
      if (dataDate >= todayCn) return null;
      // 目标日必须就是今天：快照若未经「上一交易日收盘后」重算（目标日仍是更早的交易日），
      // 它的四价不是今天的预测，不能顶上「本交易日」——否则会把旧预测冒充今日预测。
      const targetDate = String(pred.targetDate ?? '').slice(0, 10);
      if (targetDate && targetDate !== todayCn) return null;
      return pred;
    }
    // 未分析个股：后端已校验目标日=今天，这里再兜一层，避免旧数据冒充今日预测。
    const fallback = data?.todayPrediction;
    if (!fallback) return null;
    const targetDate = String(fallback.targetDate ?? '').slice(0, 10);
    if (targetDate && targetDate !== todayCn) return null;
    if (![fallback.open, fallback.high, fallback.low, fallback.close]
      .some((value) => Number.isFinite(value))) {
      return null;
    }
    return {
      open: fallback.open ?? null,
      high: fallback.high ?? null,
      low: fallback.low ?? null,
      close: fallback.close ?? null,
      prevClose: fallback.prevClose ?? null,
      targetDate: targetDate || todayCn,
      source: (fallback.source === 'panel' ? 'panel' : 'engine') as 'panel' | 'engine',
    };
  }, [jiayiScoreItem, data?.todayPrediction]);

  const handleToggleMonitor = () => {
    const adding = !isTracked;
    toggleT0(stockCode);
    if (!adding || !summary) return;

    // 原优先取 nextDayActionLabel（「逢低买入/逢高抛出」）已下线：该字段回测显示方向相反，
    // 改用后端长线方向枚举作为标签。
    const direction = summary.direction === 'up' ? '看多' : summary.direction === 'down' ? '看空' : '震荡';
    const horizon3 = summary.horizonForecasts?.['3d'];
    const horizon5 = summary.horizonForecasts?.['5d'];
    const confidence = summary.confidence != null ? `${summary.confidence.toFixed(0)}%` : '--';
    void trackedPredictionsApi.addTrackedPrediction({
      code: stockCode,
      name: data?.stockName || initialData?.stock_name || stockCode,
      predictionPrice: Number(summary.lastClose || 0),
      predictionScore: Number(summary.confidence || 0),
      shortTermPrediction: `${params.predLen}日${direction}｜校准置信度${confidence}｜3日${horizon3?.changePct?.toFixed(2) ?? '--'}%`,
      midTermPrediction: horizon5 ? `5日${horizon5.changePct >= 0 ? '+' : ''}${horizon5.changePct.toFixed(2)}%` : '5日待预测',
      reason: `甲乙分析周期校准：证据分${summary.confidenceComponents?.evidenceScore?.toFixed(0) ?? '--'}，加权多空${summary.bullBearRatio?.toFixed(1) ?? '--'}，同步加入做T监控。`,
      screeningTag: '甲乙分析',
      payload: {
        version: 1,
        generated_at: data?.generatedAt,
        as_of_date: data?.asOfDate || summary.dataFreshness?.asOfDate,
        next_trading_date: data?.nextTradingDate,
        horizon_profile: summary.horizonProfile,
        horizon_forecasts: summary.horizonForecasts,
        empirical_calibration: summary.empiricalCalibration,
        confidence: summary.confidence,
        confidence_components: summary.confidenceComponents,
        bull_bear_ratio: summary.bullBearRatio,
        data_freshness: summary.dataFreshness,
        model_source: data?.modelType,
      },
    }).catch(() => {});
  };
  // 下一交易日交易动作已下线：
  // 1 日回测（100 只 / 792 条）显示 next_day_action 与次日收益方向相反
  // （展示「逢高抛出」的次日平均涨 +0.311%，展示「逢低买入」的仅 +0.081%），
  // 故不再推导「逢低买入 / 逢高抛出」等交易结论，统一返回中性提示。
  const { decisionSignal, decisionReason } = React.useMemo(
    () => ({
      decisionSignal: { label: '非交易信号', color: 'text-gray-500 bg-gray-500/10 border-gray-500/20', icon: '➖' },
      decisionReason: '次日方向 / 动作经回测无预测力（方向甚至相反），已下线交易建议，仅供研究参考。',
    }),
    [],
  );

  // 计算 MA5 核心策略状态 (如果是分时图则不计算 MA5 策略状态，因为 MA5 策略基于日线)
  // 日线历史优先取更完整的一份：预测响应自带的 historicalData 通常只有数十根，
  // 若直接采用会把图表可视范围压回一两个月，掩盖 fast 路径已取到的全量历史。
  const predictionHistory = data?.historicalData ?? [];
  let baseHistoricalData = selectedPeriod === 'day'
    ? ((fastHistoricalData?.length ?? 0) > predictionHistory.length ? fastHistoricalData : predictionHistory)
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
      const windowBars = (!lastHistoryDate || completeFutureWindow.length >= requestedLen)
        ? completeFutureWindow
        : (() => {
          const futureDates = buildFutureTradingDates(
            lastHistoryDate,
            requestedLen,
            data?.nextTradingDate,
          );
          const sourceBars = predicted.slice(0, requestedLen);
          return futureDates
            .map((date, index) => (sourceBars[index] ? { ...sourceBars[index], date } : { date } as ForecastKLineBar));
        })();

      // 命中甲乙评分快照时，卡片四价来自快照（与列表页同源），而这里的数据来自
      // `/analysis/forecast` 的另一次独立采样。必须把图上的预测路径对齐到卡片口径，
      // 否则同屏会出现「图上一根 开/收 19.01/19.05、卡片 19.01/18.98」这类打架。
      if (!projection.synced) return windowBars;
      return alignPredictedPathToProjection(windowBars, {
        open: projection.summary?.nextDayOpen,
        high: projection.summary?.nextDayHigh,
        low: projection.summary?.nextDayLow,
        close: projection.summary?.nextDayClose,
      }, {
        targetDate: projection.nextTradingDate,
        lastHistoryDate,
      });
    },
    [
      selectedPeriod,
      data,
      fastHistoricalData,
      params.predLen,
      projection,
    ],
  );
  
  if (baseHistoricalData && baseHistoricalData.length > 0 && realtimeQuote?.price) {
    const bars = [...baseHistoricalData];
    const lastBar = { ...bars[bars.length - 1] };
    
    // 修复 #11 P1：改用 tradeDate（交易日期）而非 updatedAt（服务端当前时间），
    // 避免盘前 08:30 updatedAt 已是今天，但 lastBar.date 为昨日，导致 shouldUpdate=false
    // 实时行情里 tradeDate 不在 useRealtimeQuote 的返回类型上；这里用精确的可选字段代替 as any。
    const quoteDate = (realtimeQuote as { tradeDate?: string }).tradeDate || realtimeQuote.updatedAt?.split('T')[0];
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

  // 主力吸筹买入预案：区间来自吸筹识别，现价来自实时行情，动态收盘取四价动态预测摘要。
  // 用 useMemo 稳定引用，避免每次行情刷新都让确认弹窗重建表单。
  const accumZone = React.useMemo(
    () => pickActionableZone(accumulation?.zones),
    [accumulation?.zones],
  );
  const heldInSim = React.useMemo(
    () => simPositions.some((p) => String(p.symbol).toUpperCase() === String(stockCode).toUpperCase()),
    [simPositions, stockCode],
  );
  const buyPlan = React.useMemo(() => {
    if (!accumZone) return null;
    const dynamicClose = (summary as any)?.dynamicForecast?.ohlc?.close
      ?? (summary as any)?.dynamic_forecast?.ohlc?.close
      ?? null;
    return buildAccumulationBuyPlan({
      zone: accumZone,
      currentPrice: realtimeQuote?.price,
      dynamicClose,
      fixedClose: (summary as any)?.nextDayClose ?? (summary as any)?.predFinalClose ?? null,
      availableCash: simAccount?.cashAvailable ?? 0,
      held: heldInSim,
    });
  }, [accumZone, realtimeQuote?.price, summary, simAccount?.cashAvailable, heldInSim]);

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

  const secondDayProjection = React.useMemo(() => {
    if (selectedPeriod !== 'day' || displayPredictedData.length < 2) return null;
    const firstBar = displayPredictedData[0];
    const secondBar = displayPredictedData[1];
    const toPositivePrice = (value: unknown) => {
      const parsed = Number(value);
      return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
    };
    const open = toPositivePrice(secondBar.open);
    const high = toPositivePrice(secondBar.high);
    const low = toPositivePrice(secondBar.low);
    const close = toPositivePrice(secondBar.close);
    if ([open, high, low, close].every((value) => value == null)) return null;
    return {
      open,
      high,
      low,
      close,
      previousClose: toPositivePrice(firstBar.close) ?? projection.summary?.nextDayClose ?? null,
      targetDate: secondBar.date,
      anchorDate: data?.asOfDate ?? projection.asOfDate,
      generatedAt: data?.generatedAt,
      marketPhase: data?.summary?.dataFreshness?.marketPhase,
    };
  }, [
    data?.asOfDate,
    data?.generatedAt,
    data?.summary?.dataFreshness?.marketPhase,
    displayPredictedData,
    projection.asOfDate,
    projection.summary?.nextDayClose,
    selectedPeriod,
  ]);

  // ── 左右两栏实测找平 ─────────────────────────────────────────────────
  // 静态方案只能按固定高度猜；这里量真实像素差，并按多步策略收敛：
  //   1) 左栏仍高：把「下下交易日预测」搬回右栏
  //   2) 仍压不回阈值：对更高的一栏做纵向压缩，最后折叠低价值块
  // 数据是异步分段到达的，所以不再「只量一次」，而是每次尺寸稳定后（250ms 防抖）
  // 重新量一遍；每个动作在同一布局签名下只做一次，配合最小净收益阈值，不会来回抖动。
  const balanceSignature = [
    stockCode,
    params.predLen,
    data?.asOfDate ?? '',
    data?.generatedAt ?? '',
    secondDayProjection ? 'second' : '-',
    heroSlot ? 'hero' : '-',
  ].join(':');
  const hasHeroSlot = Boolean(heroSlot);
  const activePlan = balancePlan?.signature === balanceSignature ? balancePlan : null;
  const secondMovedRight = Boolean(activePlan?.secondMovedRight);
  const compactSide = activePlan?.compactSide ?? 'none';
  const compactLevel = activePlan?.compactLevel ?? 0;
  // 1 档只收间距，2 档再收字号；类名互斥，避免两套规则叠加
  const compactClassFor = (side: 'left' | 'right') => {
    if (compactSide !== side) return '';
    return compactLevel === 2 ? 'console-column--compact-deep' : 'console-column--compact';
  };

  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return; // jsdom / 旧浏览器：保持静态语义
    const left = leftColumnRef.current;
    const right = rightColumnRef.current;
    if (!left || !right) return;
    // 窄屏两栏是上下堆叠，高度差没有可比性，只在 xl 双栏时找平
    const desktopQuery = typeof window.matchMedia === 'function'
      ? window.matchMedia('(min-width: 1280px)')
      : null;
    if (balanceTriedRef.current.signature !== balanceSignature) {
      balanceTriedRef.current = { signature: balanceSignature, tried: [] };
    }
    // 换股 / 换参数后上一轮的折叠必须还原，否则会残留隐藏块
    const restoreFolds = () => {
      for (const el of balanceFoldedRef.current) el.removeAttribute('data-balance-hidden');
      balanceFoldedRef.current = [];
    };
    if (balanceFoldedSignatureRef.current !== balanceSignature) {
      restoreFolds();
      balanceFoldedSignatureRef.current = balanceSignature;
    }

    const contentHeight = (column: HTMLElement) => {
      const kids = column.children;
      if (kids.length === 0) return 0;
      const first = kids[0].getBoundingClientRect();
      const last = kids[kids.length - 1].getBoundingClientRect();
      return Math.max(0, last.bottom - first.top);
    };
    const blockHeight = (selector: string): number | null => {
      const el = (right.querySelector(selector) ?? left.querySelector(selector)) as HTMLElement | null;
      if (!el) return null;
      const height = el.getBoundingClientRect().height;
      return Number.isFinite(height) && height > 0 ? height : null;
    };

    let timer: number | undefined;
    const run = () => {
      if (desktopQuery && !desktopQuery.matches) return;
      const plan = balancePlan?.signature === balanceSignature ? balancePlan : null;
      const leftHeight = contentHeight(left);
      const rightHeight = contentHeight(right);
      const diff = Math.abs(rightHeight - leftHeight);
      const compactSide = plan?.compactSide ?? 'none';
      const compactLevel = plan?.compactLevel ?? 0;

      // 压缩档位推进：1 档不够升 2 档；没收益 / 更差则撤回并记为已试过
      if (compactLevel !== 0) {
        const nextLevel = nextCompactLevel({
          level: compactLevel,
          diff: Math.abs(rightHeight - leftHeight),
          baseDiff: plan?.compactBaseDiff ?? 0,
        });
        if (nextLevel === 0) {
          balanceTriedRef.current = {
            signature: balanceSignature,
            tried: [...balanceTriedRef.current.tried, 'compact'],
          };
          setBalancePlan({ ...plan!, compactSide: 'none', compactLevel: 0 });
          return;
        }
        if (nextLevel !== compactLevel) {
          setBalancePlan({ ...plan!, compactLevel: nextLevel });
          return;
        }
      }

      const step = decideConsoleBalanceStep({
        leftHeight,
        rightHeight,
        secondDayHeight: blockHeight('[data-testid="kronos-second-day-projection"]'),
        secondMovedRight: Boolean(plan?.secondMovedRight),
        compactSide,
        tried: balanceTriedRef.current.tried,
      });
      if (step === 'stop') {
        // 走完搬块 / 压缩仍有明显空位：自适应折叠更高一栏里信息价值最低的剩余块，
        // 每轮只折一块，折完重测，直到达标或没有可折的块为止。
        if (Math.abs(rightHeight - leftHeight) <= BALANCE_THRESHOLD_PX) return;
        const target = pickBalanceFoldTarget(rightHeight > leftHeight ? right : left);
        if (!target) return;
        target.setAttribute('data-balance-hidden', 'true');
        balanceFoldedRef.current.push(target);
        return;
      }
      if (step !== 'compact') {
        balanceTriedRef.current = {
          signature: balanceSignature,
          tried: [...balanceTriedRef.current.tried, step],
        };
      }
      setBalancePlan({
        signature: balanceSignature,
        secondMovedRight: step === 'second-right' ? true : Boolean(plan?.secondMovedRight),
        // 压缩只作用于更高的一栏，并记录压缩前差值用于回退判断
        compactSide: step === 'compact' ? (rightHeight > leftHeight ? 'right' : 'left') : compactSide,
        compactLevel: step === 'compact' ? 1 : compactLevel,
        compactBaseDiff: step === 'compact' ? diff : (plan?.compactBaseDiff ?? 0),
      });
    };
    // 内容会分批到达（预测卡 / 实时动态 / 评分卡），等尺寸稳定再决策
    const schedule = () => {
      if (typeof window === 'undefined') { run(); return; }
      if (timer) window.clearTimeout(timer);
      timer = window.setTimeout(run, 250);
    };

    const observer = new ResizeObserver(schedule);
    observer.observe(left);
    observer.observe(right);
    return () => {
      if (timer) window.clearTimeout(timer);
      observer.disconnect();
    };
  }, [balanceSignature, balancePlan, hasHeroSlot, Boolean(secondDayProjection)]);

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
  useEffect(() => {
    strategyRef.current = strategy;
  }, [strategy]);

  // 量化信号矩阵入参：派生数组引用稳定化，配合 QuantSignalMatrix 的 React.memo
  // 避免父组件每次重渲染都新建数组、触发 4 次全量指标重算
  const signalMatrixData = React.useMemo(() => {
    if (!data?.historicalData || data.historicalData.length === 0) return null;
    return data.historicalData.map(d => ({ ...d, time: d.date })) as any as KLineData[];
  }, [data]);
  // 内联：工具条 + K 线画布，塞进「近一月预测 vs 实际」卡片（图 → 定级 → 明细）。
  // 全屏：同一份画布铺满抽屉 —— 两条路径共用一套图例与交互，避免两处跑偏。
  const renderChartCanvas = () => (
    <div className="flex w-full flex-col">
      {/* 极简图层控制台 (Toolbar) */}
      <div className="flex items-center gap-1.5 sm:gap-2 px-3 py-2 bg-card/50 border-b border-border/50 text-caption sm:text-xs overflow-x-auto whitespace-nowrap [&::-webkit-scrollbar]:hidden [-ms-overflow-style:none] [scrollbar-width:none]">
        <span className="text-muted-text font-medium shrink-0">{uiText('auto.components.408')}</span>
        <button onClick={() => setSelectedPeriod('day')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === 'day' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>{uiText('auto.components.409')}</button>
        <button onClick={() => setSelectedPeriod('1min')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === '1min' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>{uiText('auto.components.410')}</button>
        <button onClick={() => setSelectedPeriod('5min')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === '5min' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>{uiText('auto.components.411')}</button>
        <button onClick={() => setSelectedPeriod('15min')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === '15min' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>{uiText('auto.components.412')}</button>
        <button onClick={() => setSelectedPeriod('60min')} className={`shrink-0 px-2 py-1 rounded transition-colors ${selectedPeriod === '60min' ? 'bg-primary/10 text-primary font-bold' : 'bg-secondary text-muted-text'}`}>{uiText('auto.components.413')}</button>
        
        <div className="w-px h-3 bg-border mx-1 shrink-0"></div>
        <span className="text-muted-text font-medium shrink-0">{uiText('auto.components.414')}</span>
        <button onClick={() => setShowMA(!showMA)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showMA ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>{uiText('auto.components.415')}</button>
        {selectedPeriod === 'day' && (
          <>
            <button onClick={() => setShowPrediction(!showPrediction)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showPrediction ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>{uiText('auto.components.416')}</button>
            <button onClick={() => setShowFunnel(!showFunnel)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showFunnel ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>{uiText('auto.components.417')}</button>
          </>
        )}
        <div className="w-px h-3 bg-border mx-1 shrink-0"></div>
        <button onClick={() => setShowMACD(!showMACD)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showMACD ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>MACD</button>
        <button onClick={() => setShowRSI(!showRSI)} className={`shrink-0 px-2 py-1 rounded transition-colors ${showRSI ? 'bg-primary/10 text-primary' : 'bg-secondary text-muted-text'}`}>RSI</button>
      </div>

      <div className="relative">
        {loading && !displayHistoricalData?.length && (
          <div className="absolute inset-0 z-10 flex items-center justify-center rounded-lg bg-card/70 backdrop-blur-[2px]">
            <div className="flex items-center gap-2.5 rounded-full border border-border bg-card px-4 py-2 text-sm text-muted-text shadow-sm">
              <RefreshCw className="h-4 w-4 animate-spin text-primary" />
              {uiText('auto.components.418')}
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
          accumulationZones={selectedPeriod === 'day' ? accumulation?.zones : undefined}
          predLen={params.predLen}
          stockName={stockName || data?.stockName || initialData?.stock_name || stockCode}
        />

        {/* 主力吸筹区间摘要：强度分级 / 持续天数 / 回溯验证 / 潜在空间参考 */}
        {selectedPeriod === 'day' && accumulation && accumulation.dataQuality === 'ok' && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border/40 bg-card/40 px-3 py-1.5 text-labelToken leading-tight">
            <span className="shrink-0 font-medium text-muted-text">主力吸筹</span>
            {accumulation.earlySignal && (
              <span className={`shrink-0 rounded border px-1.5 py-0.5 font-bold ${ACCUM_GRADE_STYLES[accumulation.earlySignal.zonePreview?.grade ?? 'weak'] ?? ACCUM_GRADE_STYLES.weak}`}>
                早期信号 {ACCUM_GRADE_LABELS[accumulation.earlySignal.zonePreview?.grade ?? 'weak'] ?? ''}
              </span>
            )}
            {accumulation.zones.length === 0 ? (
              <span className="text-muted-text">近 {accumulation.barsUsed} 根日线未识别到吸筹区间</span>
            ) : (
              accumulation.zones.slice(-3).map((zone) => (
                <span key={`${zone.startDate}-${zone.endDate}`} className="inline-flex items-center gap-1">
                  <span className={`rounded border px-1 py-0.5 font-bold ${ACCUM_GRADE_STYLES[zone.grade] ?? ACCUM_GRADE_STYLES.weak}`}>
                    {ACCUM_GRADE_LABELS[zone.grade] ?? ''}
                  </span>
                  <span className="font-mono text-muted-text">{zone.startDate}→{zone.endDate}</span>
                  <span className="text-muted-text">{zone.durationDays}日</span>
                  <span className={
                    zone.verification.verdict === 'validated'
                      ? 'text-red-400'
                      : zone.verification.verdict === 'failed'
                        ? 'text-green-400'
                        : 'text-muted-text'
                  }>
                    {ACCUM_VERDICT_LABELS[zone.verification.verdict] ?? zone.verification.verdict}
                    {zone.verification.ret10dPct != null
                      ? ` ${zone.verification.ret10dPct > 0 ? '+' : ''}${zone.verification.ret10dPct.toFixed(1)}%(10日)`
                      : ''}
                  </span>
                </span>
              ))
            )}
            {accumulation.stats.hitRate != null && (
              <span className="text-muted-text">
                历史命中 {Math.round((accumulation.stats.hitRate ?? 0) * 100)}%（{accumulation.stats.validated}/{accumulation.stats.closed}）
              </span>
            )}
            {accumulation.activeZone?.outlook?.targetPriceLow != null && (
              <span className="text-muted-text">
                潜在空间参考 {accumulation.activeZone.outlook.targetPriceLow.toFixed(2)}–{accumulation.activeZone.outlook.targetPriceHigh?.toFixed(2)}
              </span>
            )}
            {/* 直观提醒 + 准备买入闭环：结构失效才禁用；「账户未就绪/资金为 0」不挡按钮，
                否则按需加载账户后会形成「按钮不出现 → 无法触发加载」的死锁。 */}
            {buyPlan && !buyPlan.structureInvalid ? (
              <button
                type="button"
                data-testid="accum-buy-prep-open"
                onClick={() => setBuyPrepOpen(true)}
                className="ml-auto inline-flex shrink-0 items-center gap-1 rounded-md border border-fuchsia-500/40 bg-fuchsia-500/10 px-2 py-0.5 font-bold text-fuchsia-400 transition-colors hover:bg-fuchsia-500/20"
                title="把吸筹关注价预填到模拟盘，手动确认后才提交委托；不会自动下单"
              >
                <Target className="h-3 w-3" />
                准备买入 {buyPlan.entryPrice.toFixed(2)}
              </button>
            ) : buyPlan?.structureInvalid ? (
              <Tooltip content={buyPlan.unavailableReason ?? '现价跌破吸筹下沿，结构失效'}>
                <span className="ml-auto shrink-0 rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-muted-text">
                  结构失效·暂不可买入
                </span>
              </Tooltip>
            ) : (
              <span className="ml-auto shrink-0 text-muted-text/70">量价代理口径</span>
            )}
          </div>
        )}

        {/* 主力吸筹早期信号浮窗（与做T浮窗错开位置，8 秒自动消失） */}
        {accumToast && (
          <div className="fixed bottom-40 right-3 z-floating max-w-[300px] rounded-xl border border-fuchsia-500/40 bg-fuchsia-500/10 px-3 py-2 text-fuchsia-300 shadow-lg backdrop-blur-sm">
            <div className="flex items-center gap-1.5 text-xs font-bold">
              <TrendingUp className="h-3.5 w-3.5" />
              <span>主力吸筹预警</span>
              <span className="rounded border border-fuchsia-500/40 px-1 text-caption">
                {ACCUM_GRADE_LABELS[accumToast.grade] ?? ''}
              </span>
              <button
                type="button"
                onClick={() => setAccumToast(null)}
                className="ml-auto rounded px-1 text-muted-text hover:text-foreground"
                aria-label="关闭吸筹提醒"
              >
                ×
              </button>
            </div>
            <p className="mt-0.5 text-caption leading-snug text-foreground/90">{accumToast.text}</p>
          </div>
        )}

        {/* 做T到价提醒浮窗（不遮挡K线图，6秒自动消失） */}
        {t0Toast && (
          <div
            className={`fixed bottom-20 right-3 z-floating max-w-[280px] rounded-xl border px-3 py-2 shadow-lg backdrop-blur-sm ${
              t0Toast.type === 'B'
                ? 'border-green-500/40 bg-green-500/10 text-green-400'
                : 'border-red-500/40 bg-red-500/10 text-red-400'
            }`}
          >
            <div className="flex items-center gap-1.5 text-xs font-bold">
              {t0Toast.type === 'B' ? <TrendingUp className="w-3.5 h-3.5" /> : <TrendingDown className="w-3.5 h-3.5" />}
              <span>{t0Toast.type === 'B' ? uiText('auto.components.167') : uiText('auto.components.168')}</span>
              <button
                type="button"
                onClick={() => setT0Toast(null)}
                className="ml-auto rounded px-1 text-muted-text hover:text-foreground"
                aria-label={uiText('auto.components.170')}
              >
                ×
              </button>
            </div>
            <p className="mt-0.5 text-caption leading-snug text-foreground/90">{t0Toast.text}</p>
            {t0Toast.reasons && t0Toast.reasons.length > 0 && (
              <p className="mt-0.5 text-caption leading-snug text-muted-text">{t0Toast.reasons.join('；')}</p>
            )}
          </div>
        )}
      </div>
    </div>
  );


  // 全屏抽屉：画布铺满，其余（建议 / 做T）留在页面流里，不挤占图表高度
  const renderChartArea = () => (
    <div className="relative flex-1 w-full h-full flex flex-col">
      {renderChartCanvas()}
    </div>
  );

  const renderFullscreenPortal = () => {
    if (!isFullscreen) return null;
    return createPortal(
      <div className="fixed inset-0 z-drawer bg-card flex flex-col overflow-hidden">
        <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-card/90 backdrop-blur-sm">
          <div className="font-semibold text-foreground tracking-wide">
            {uiText('auto.components.419')}
            <span className="ml-2 font-mono text-sm text-muted-text">{stockCode}</span>
            {isMobile && <span className="ml-3 text-xs text-muted-text font-normal">{uiText('auto.components.420')}</span>}
          </div>
          <button
            onClick={() => setIsFullscreen(false)}
            className="p-1.5 rounded-lg bg-background border border-border/60 text-muted-text hover:text-foreground transition-colors"
            aria-label={uiText('auto.components.421')}
          >
            <Minimize2 className="w-4 h-4" />
          </button>
        </div>
        {renderChartArea()}
      </div>,
      document.body
    );
  };

  // 「长线方向」卡：从原决策条移到概览「核心洞察」右侧（左右合并）。
  // 方向与预测天数只在这里算一份，通过 heroSlot 的 render prop 递给报告页，
  // 避免 ReportOverview 再复制一套方向判定、也不会出现两份 predLen 状态。
  const directionAside = summary ? (() => {
    const dir = summary.direction;
    const dirMap = dir === 'up'
      ? { label: '趋势看多', cls: 'text-red-500', icon: <TrendingUp className="h-4 w-4" /> }
      : dir === 'down'
        ? { label: '趋势看空', cls: 'text-green-500', icon: <TrendingDown className="h-4 w-4" /> }
        : { label: '区间震荡', cls: 'text-gray-400', icon: <Info className="h-4 w-4" /> };
    return (
      <div className="flex h-full min-w-0 flex-col justify-center rounded-md border border-border/40 bg-card/50 px-2.5 py-1.5">
        <div className="mb-1 flex flex-wrap items-center gap-x-1 gap-y-0.5 text-caption font-medium tracking-normal text-muted-text">
          <span className="min-w-0 whitespace-nowrap">{`长线方向（${params.predLen}日）`}</span>
          <DataTag kind="forecast" />
        </div>
        <div className={`inline-flex items-center gap-1 whitespace-nowrap text-sm font-bold ${dirMap.cls}`}>
          {dirMap.icon}
          <span>{dirMap.label}</span>
        </div>
        {summary.directionRevised ? (
          <div className="mt-1 line-clamp-2 text-caption leading-tight text-amber-500/80">
            {uiText('auto.components.422')}{summary.directionReviseReason ? `：${summary.directionReviseReason}` : ''}
          </div>
        ) : null}
      </div>
    );
  })() : null;

  const hasSignalMatrix = Boolean(data?.historicalData && data.historicalData.length > 0);
  const strategyAndSignals = summary ? (
    <div className="grid gap-1.5">
      <div className="flex min-w-0 flex-col justify-center rounded-md border border-border/40 bg-card/50 p-2">
        <div className="mb-1 flex items-center gap-1.5 text-caption font-medium tracking-wide text-muted-text">
          <Target className="h-3 w-3" />
          <span>{uiText('auto.components.423')}</span>
          <DataTag kind="forecast" />
        </div>
        <div className="grid grid-cols-4 gap-1.5">
          {[
            { label: '理想买入', value: strategyLevels?.idealBuy, cls: 'text-red-500' },
            { label: '二次买入', value: strategyLevels?.secondaryBuy, cls: 'text-amber-500' },
            { label: '止损价位', value: strategyLevels?.stopLoss, cls: 'text-green-500' },
            { label: '止盈目标', value: strategyLevels?.takeProfit, cls: 'text-sky-500' },
          ].map((level) => (
            <div key={level.label} className="min-w-0">
              <div className="truncate text-caption text-muted-text">{level.label}</div>
              <div className={`mt-0.5 font-mono text-sm font-bold tabular-nums ${level.value ? level.cls : 'text-muted-text'}`}>
                {level.value || '—'}
              </div>
            </div>
          ))}
        </div>
      </div>
      {hasSignalMatrix ? <QuantSignalMatrix data={signalMatrixData} /> : null}
    </div>
  ) : null;
  const overviewSlotContent = heroSlot
    ? (typeof heroSlot === 'function'
      ? heroSlot({ predLen: params.predLen, directionAside })
      : heroSlot)
    : null;

  return (
    <div className="mt-1.5 overflow-hidden rounded-lg border border-border/60 bg-card/72 animate-slide-in-up">

      {/* ── 标题栏 ──────────────────────────────────────── */}
      <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-border/50 bg-card/50 px-2.5 py-1.5">
        <div className="flex items-center gap-1.5 sm:gap-2 flex-shrink-0 min-w-0">
          <span className="whitespace-nowrap text-xs font-semibold tracking-wide text-foreground sm:text-sm">
            {uiText('auto.components.424')} {params.predLen} {uiText('auto.components.425')}
          </span>
          {data && (
            <>
              {data.engineTier ? (
                <span className={`inline-flex items-center px-1.5 py-0.5 rounded border text-caption font-bold whitespace-nowrap ${
                  TIER_META[data.engineTier]?.className ?? 'bg-muted/40 text-muted-text border-border/30'
                }`}>
                  {TIER_META[data.engineTier]?.label ?? data.engineTier}
                </span>
              ) : null}
              {/* 引擎 v3.x 徽标已于 2026-10-07 下线（评分 / 动作属交易语义，与后端 ai_judgment 同步）；
                  engineSignal 结构化字段仍在响应中保留。
                  开关关闭时此处作为全面板唯一的中性「非交易信号」全局声明，不再依赖 engineSignal 是否存在。 */}
              {ENABLE_ENGINE_SIGNAL_CHIP ? (
                data.engineSignal?.score != null && (
                  <span
                    aria-label={`本系统引擎 v3.x 信号：${data.engineSignal.score} 分 ${data.engineSignal.actionCn ?? ''}（${data.engineSignal.bias ?? ''}）· 情绪高潮旗标 ${data.engineSignal.climaxFlags ?? 0}/4（${data.engineSignal.climaxDetail ?? uiText('auto.pages.448')}）· 周线 ${data.engineSignal.weeklyTrend ?? uiText('auto.components.2496')}`}
                    className="inline-flex items-center px-1.5 py-0.5 rounded border border-forecast/25 bg-forecast/10 text-forecast text-caption font-bold whitespace-nowrap"
                  >
                    {uiText('auto.components.426')} {data.engineSignal.score} {data.engineSignal.actionCn ?? ''} {uiText('auto.components.427')} {data.engineSignal.climaxFlags ?? 0}/4
                  </span>
                )
              ) : (
                <Tooltip content={uiText('auto.components.428')}>
                  <span
                    data-testid="engine-non-trading-signal"
                    className="inline-flex items-center px-1.5 py-0.5 rounded border border-border/50 bg-background/60 text-muted-text text-caption font-bold whitespace-nowrap"
                  >
                    {uiText('auto.components.273')}
                  </span>
                </Tooltip>
              )}
              <span className="text-caption sm:text-caption text-muted-text font-mono truncate max-w-[60px] sm:max-w-none hidden xs:inline-block">
                {data.modelType ?? params.modelType}
              </span>
            </>
          )}
        </div>
          {/*
            周期只展示当前选中的一档（3日/5日/7日 不再并排三个按钮）：
            点击按钮展开下拉，选完立即按新周期重新预测。
          */}
          <Popover
            trigger="click"
            placement="bottom"
            closeOnSelect
            content={
              <div className="-m-2 flex flex-col gap-0.5">
                {([3, 5, 7] as const).map((days) => (
                  <button
                    key={days}
                    type="button"
                    role="menuitemradio"
                    aria-checked={params.predLen === days}
                    disabled={loading}
                    onClick={() => {
                      const preset = HORIZON_PRESETS[days] ?? {};
                      paramsRef.current = { ...paramsRef.current, ...preset, predLen: days };
                      setParams((p) => ({ ...p, ...preset, predLen: days }));
                      void fetchPrediction(days);
                    }}
                    className={`${MENU_ITEM_CLASS} disabled:cursor-not-allowed disabled:opacity-50 ${
                      params.predLen === days ? 'text-primary font-semibold' : ''
                    }`}
                  >
                    {days}{uiText('auto.components.429')}
                  </button>
                ))}
              </div>
            }
          >
            <Button
              variant="secondary"
              size="sm"
              className="whitespace-nowrap px-2 text-caption sm:text-xs h-6 sm:h-7 min-w-[32px]"
              aria-label={`${uiText('auto.components.446')}${params.predLen}${uiText('auto.components.429')}`}
              aria-haspopup="menu"
            >
              <span className="inline-flex items-center gap-0.5">
                {params.predLen}{uiText('auto.components.429')}
                <ChevronDown className="h-3 w-3 opacity-70" />
              </span>
            </Button>
          </Popover>
          <span className="hidden sm:inline-flex">
            <Tooltip
              content={
                summary
                  ? `${params.predLen}日预测置信度 ${summary.confidence?.toFixed(0) ?? '--'}%，加入后自动联动预B/预S做T提醒`
                  : `加入监控并启用${params.predLen}日预测与做T点位联动`
              }
            >
              <button
                onClick={handleToggleMonitor}
                className={`whitespace-nowrap px-2 sm:px-3 text-caption sm:text-xs h-6 sm:h-7 rounded-lg border transition-colors ${
                  isTracked
                    ? 'border-warning/40 bg-warning/10 text-warning font-semibold hover:bg-warning/15'
                    : 'border-border/60 bg-card/80 text-muted-text hover:text-foreground hover:border-warning/30'
                }`}
                aria-pressed={isTracked}
              >
                {isTracked ? uiText('auto.components.430') : uiText('auto.components.431')}
              </button>
            </Tooltip>
          </span>
          <span className="hidden sm:inline-flex">
            <button
              className="flex items-center gap-0.5 text-caption sm:text-xs text-muted-text hover:text-foreground transition-colors whitespace-nowrap"
              onClick={() => setShowAdv((v) => !v)}
              aria-expanded={showAdv}
              aria-label={showAdv ? uiText('auto.components.2497') : uiText('auto.components.2498')}
            >
              {showAdv ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
              <span className="hidden sm:inline">
                {showAdv ? uiText('auto.components.102') : uiText('auto.components.432')}
              </span>
            </button>
          </span>
          <span className="hidden sm:inline-flex">
            <button
              onClick={() => setIsFullscreen(!isFullscreen)}
              className="flex items-center gap-1 px-2 py-1 text-caption sm:text-xs rounded-lg border border-border/60 bg-card/80 text-muted-text hover:text-foreground transition-colors shadow-sm"
              aria-label={isFullscreen ? uiText('auto.components.2499') : uiText('auto.components.2500')}
            >
              {isFullscreen ? <Minimize2 className="w-3.5 h-3.5" /> : <Maximize2 className="w-3.5 h-3.5" />}
              <span className="hidden sm:inline">
                {isFullscreen ? uiText('auto.components.131') : uiText('auto.components.132')}
              </span>
            </button>
          </span>
          {/*
            窄屏（<sm）把「做T / 监控 / 高级 / 全屏」收进「更多」浮层：
            标题栏一行原本挤 8 个控件，小屏换行后既遮图表又难辨认主次。
            桌面端仍按原样平铺，信息密度不变。
          */}
          <Popover
            trigger="click"
            placement="bottomRight"
            closeOnSelect
            content={
              <div className="-m-2 flex flex-col gap-0.5">
                <button
                  type="button"
                  onClick={handleToggleMonitor}
                  aria-pressed={isTracked}
                  className={MENU_ITEM_CLASS}
                >
                  {isTracked ? uiText('auto.components.430') : uiText('auto.components.431')}
                </button>
                <button
                  type="button"
                  onClick={() => setShowAdv((v) => !v)}
                  aria-expanded={showAdv}
                  className={MENU_ITEM_CLASS}
                >
                  {showAdv ? <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />}
                  {showAdv ? uiText('auto.components.102') : uiText('auto.components.432')}
                </button>
                <button
                  type="button"
                  onClick={() => setIsFullscreen(!isFullscreen)}
                  className={MENU_ITEM_CLASS}
                >
                  {isFullscreen ? <Minimize2 className="h-3.5 w-3.5" aria-hidden="true" /> : <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />}
                  {isFullscreen ? uiText('auto.components.131') : uiText('auto.components.132')}
                </button>
              </div>
            }
          >
            <button
              type="button"
              className="flex h-7 w-7 items-center justify-center rounded-lg border border-border/60 bg-card/80 text-muted-text transition-colors hover:text-foreground sm:hidden"
              aria-label={uiText('common.moreActions')}
              aria-haspopup="menu"
            >
              <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
            </button>
          </Popover>
          <Button
            onClick={() => void fetchPrediction()}
            disabled={loading}
            variant="primary"
            size="sm"
            className="whitespace-nowrap px-2 sm:px-3 text-caption sm:text-xs h-7 sm:h-8"
          >
            {loading ? (
              <>
                <RefreshCw className="mr-1 h-3.5 w-3.5 animate-spin" />
                {uiText('auto.components.433')}
              </>
            ) : bgLoading ? (
              <>
                <RefreshCw className="mr-1 h-3.5 w-3.5 animate-spin text-white/80" />
                {uiText('auto.components.434')}
              </>
            ) : (
              <>
                <RefreshCw className="mr-1 h-3.5 w-3.5" />
                {uiText('auto.components.435')}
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
            {uiText('auto.components.436')}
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
            {uiText('auto.components.437')}
            <input
              type="number" min={20} max={2048} step={50}
              className="w-20 bg-card border border-border/70 focus:border-primary/50 focus:ring-1 focus:ring-primary/30 rounded-lg px-2.5 py-1.5 text-foreground text-sm outline-none transition-all"
              value={params.lookback}
              onChange={(e) => setParams((p) => ({ ...p, lookback: Number(e.target.value) }))}
            />
          </label>

          <label className="flex items-center gap-2 text-muted-text">
            {uiText('auto.components.438')}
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
            {uiText('auto.components.439')}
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
            {uiText('auto.components.440')}
            <input
              type="number" min={1} max={10} step={1}
              className="w-14 bg-card border border-border/70 rounded-lg px-2 py-1 text-foreground text-sm outline-none focus:border-primary/50 transition-all"
              value={params.sampleCount}
              onChange={(e) => setParams((p) => ({ ...p, sampleCount: Number(e.target.value) }))}
            />
            <span className="text-xs text-muted-text">{uiText('auto.components.441')}</span>
          </label>
        </div>

        {data?.inferenceParams?.adjustments && Object.keys(data.inferenceParams.adjustments).length > 0 ? (
          <div className="border-b border-border px-5 py-2 text-caption text-amber-300/90">
            {uiText('auto.components.442')} {data.inferenceParams.effective?.lookback ?? '--'} {uiText('auto.components.443')} {data.inferenceParams.effective?.sampleCount ?? '--'} {uiText('auto.components.444')}
          </div>
        ) : null}
        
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
            {uiText('auto.components.445')}
          </label>
        </div>

        {/* 快捷预测周期按钮 */}
        <div className="flex flex-wrap items-center gap-2 px-5 py-3 border-b border-border text-sm bg-background/10">
          <span className="text-muted-text shrink-0">{uiText('auto.components.446')}</span>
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
              className="px-2 text-caption sm:text-xs h-6 sm:h-7 min-w-[32px]"
            >
              {days}{uiText('auto.components.429')}
            </Button>
          ))}
        </div>
      </div>

      {/* ── 错误提示 ──────────────────────────────────── */}
      {error && (
        <div className="px-3 py-2">
          <InlineAlert variant="danger" message={error} />
        </div>
      )}

      {/* 摘要、实时预测、策略点位与量化信号统一并入下方甲乙综合评分卡。 */}
      {summary && (
        <>
        {showAdv && summary?.horizonForecasts && Object.keys(summary.horizonForecasts).length > 0 && (
          <div
            data-testid="prediction-horizon-calibration"
            className="border-b border-border/50 bg-background/10 px-3 py-2.5"
          >
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold text-foreground">{uiText('auto.components.447')}</div>
              <div className="flex flex-wrap items-center gap-1.5 text-caption text-muted-text">
                {summary.bullBearRatio != null && (
                  <span className="rounded border border-border/50 bg-card/60 px-1.5 py-0.5">
                    {uiText('auto.components.448')} <span className="font-mono font-semibold text-foreground">{summary.bullBearRatio.toFixed(1)}</span>
                  </span>
                )}
                {summary.confidenceComponents?.evidenceScore != null && (
                  <span className="rounded border border-border/50 bg-card/60 px-1.5 py-0.5">
                    {uiText('auto.components.449')} <span className="font-mono font-semibold text-foreground">{summary.confidenceComponents.evidenceScore.toFixed(1)}</span>
                  </span>
                )}
                {summary.intervalWidthPct != null && (
                  <span className="rounded border border-border/50 bg-card/60 px-1.5 py-0.5">
                    {uiText('auto.components.450')} <span className="font-mono font-semibold text-foreground">{summary.intervalWidthPct.toFixed(2)}%</span>
                  </span>
                )}
                {summary.empiricalCalibration?.[`${params.predLen}d`]?.empiricalFactor != null && (
                  <span className="rounded border border-border/50 bg-card/60 px-1.5 py-0.5">
                    {uiText('auto.components.451')} <span className="font-mono font-semibold text-foreground">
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
                      <span className="text-caption font-semibold text-foreground">{item.label}</span>
                      <span className="font-mono text-caption text-muted-text">{item.confidence.toFixed(0)}%</span>
                    </div>
                    <div className={`mt-1 font-mono text-sm font-bold ${item.changePct >= 0 ? 'text-danger' : 'text-success'}`}>
                      {item.predClose.toFixed(2)}
                      <span className="ml-1 text-caption">
                        {item.changePct >= 0 ? '+' : ''}{item.changePct.toFixed(2)}%
                      </span>
                    </div>
                    <div className="mt-1 text-caption text-muted-text">
                      {uiText('auto.components.452')} {item.intervalLow.toFixed(2)}~{item.intervalHigh.toFixed(2)}
                    </div>
                  </div>
                ))}
            </div>
          </div>
        )}
        {/* 降级说明：有限历史模式等（后端 degraded_reason）以浅色提示紧贴置信度，避免只看到被封顶的数值 */}
        {data?.degradedReason && (
          <div className="px-5 pb-3 bg-background/20 border-b border-border">
            <p className="inline-flex items-start gap-1.5 text-caption leading-relaxed text-muted-text">
              <Info className="mt-px h-3 w-3 shrink-0" />
              <span>{data.degradedReason}</span>
            </p>
          </div>
        )}
        {summary.dataFreshness?.isStale && (
          <div className="px-5 pb-3 bg-background/20 border-b border-border">
            <p className="inline-flex items-start gap-1.5 text-caption leading-relaxed text-amber-500">
              <AlertTriangle className="mt-px h-3 w-3 shrink-0" />
              <span>
                {uiText('auto.components.453')}
                {summary.dataFreshness.lagTradingDays != null ? ` ${summary.dataFreshness.lagTradingDays} 个交易日` : ''}
                {uiText('auto.components.454')}{summary.dataFreshness.effectiveTradingDate || data?.nextTradingDate || uiText('auto.components.260')}{uiText('auto.components.455')}
              </span>
            </p>
          </div>
        )}
        {summary.dispersionPct != null && summary.dispersionPct >= 5 && (
          <div className="px-5 pb-3 bg-background/20 border-b border-border">
            <span className="inline-flex items-center gap-1 text-caption font-medium text-amber-500 bg-amber-500/10 border border-amber-500/20 rounded-full px-2.5 py-1">
              <AlertTriangle className="h-3 w-3" />
              {uiText('auto.components.456')} {summary.dispersionPct.toFixed(1)}{uiText('auto.components.457')}
            </span>
          </div>
        )}
        </>
      )}
      
      {/* 左框：K 线分析（下一交易日 / 本交易日预测 + 盘中动态 + 同批第 2 根 K 线）；
          右框：评分、四价对照与策略。 */}
      {(projection.summary || jiayiScoreItem) && (
        <div
          data-testid="jiayi-console-layout"
          data-layout="left-wide-right-narrow"
          className="grid items-start gap-1.5 border-b border-border/50 bg-background/15 px-2 py-1.5 xl:grid-cols-[minmax(0,1.45fr)_clamp(380px,36%,560px)]"
        >
          <div ref={leftColumnRef} data-testid="jiayi-left-column" className={`grid min-w-0 content-start gap-2 ${compactClassFor('left')}`}>
            {projection.summary ? (
              <KronosNextDayProjection
                summary={projection.summary}
                nextTradingDate={projection.nextTradingDate}
                asOfDate={projection.asOfDate}
                generatedAt={projection.generatedAt}
                stockCode={stockCode}
                todayPrediction={todayPrediction}
                todayPredictionLabel={
                  todayPrediction
                    ? (todayPrediction.source === 'panel' ? 'Kronos 面板' : '本地引擎')
                    : undefined
                }
                sourceBadge={
                  projection.synced
                    ? ('ledgerSynced' in projection && projection.ledgerSynced
                        ? '四价与四强榜同源 · 入库台账'
                        : '四价与列表页同源 · 评分快照')
                    : liveForecastIsKronos
                      ? 'Kronos 模型'
                      : undefined
                }
                accumulationContext={accumZone ? {
                  low: accumZone.priceLow,
                  high: accumZone.priceHigh,
                  grade: ACCUM_GRADE_LABELS[accumZone.grade] ?? '',
                  active: accumZone.status === 'active',
                } : null}
                compact
              />
            ) : null}
            {/* 同批第 2 根 K 线原本挂在右栏末尾，右栏被评分卡撑高、左栏只到实时动态，
                形成大块空位；挪到左栏后两栏高度基本对齐，右栏只保留决策类内容。
                实测左栏仍明显更高时，会临时把它挪回右栏配平（secondMovedRight）。 */}
            {secondDayProjection && !secondMovedRight ? (
              <KronosSecondDayProjection {...secondDayProjection} />
            ) : null}
          </div>
          <div ref={rightColumnRef} data-testid="jiayi-right-column" className={`grid min-w-0 content-start gap-2 ${compactClassFor('right')}`}>
            <JiayiScoreCard
              item={jiayiScoreItem}
              generatedAt={scoreLookup?.meta?.generatedAt ?? null}
              kronosPrediction={scoreKronosPrediction}
              overviewSlot={overviewSlotContent}
              auxiliarySlot={strategyAndSignals || undefined}
            />
            {/* 左栏明显更高时，「下下交易日预测」回到右栏补位 */}
            {secondDayProjection && secondMovedRight ? (
              <KronosSecondDayProjection {...secondDayProjection} />
            ) : null}
          </div>
        </div>
      )}

      {/* ── 走势 + 台账合并卡：K 线在上，定级与逐条对账在下 ────────── */}
      {/* 只显示当前浏览个股的台账：全市场数据仍完整留存，这里按 stockCode 过滤，
          避免个股越看越多、列表越撑越高（面板不再被全市场记录堆长）。 */}
      <div className="border-b border-border/50 bg-background/15 px-2 py-1.5">
        <NextDayForecastHistory
          code={stockCode}
          chartSlot={
            // 全屏时由 portal 独占渲染画布，内联卡不再重复挂一份。
            // 这里只依赖 fast 日线历史即可出图：台账里的历史 K 线本就不需要等 Kronos
            // 预测响应（初始台账快照可能不带 historicalData，等它会让图表长时间空白）。
            !isFullscreen && displayHistoricalData.length > 0
              ? renderChartCanvas()
              : null
          }
        />
      </div>

      {/* 「四价预测 · 甲乙K线分析」：从概览区下沉到这里，紧跟在预测台账之后 */}
      {fourPriceConsoleSlot ? (
        <div className="border-b border-border/50 bg-background/15 px-2 py-1">{fourPriceConsoleSlot}</div>
      ) : null}

      {/* ── 次级信息：下一交易日建议 + 做T信号（下沉，不挤占主图） ── */}
      {!loading && summary && (
        <div className="border-b border-border/50 bg-background/15 px-2 py-1.5">
          <NextTradingDayAdvice
            decisionSignal={decisionSignal}
            decisionReason={decisionReason}
            nextTradingDate={data?.nextTradingDate}
            ma5BiasPct={strategy?.ma5BiasPct ?? null}
            consecutiveBelowMA5={strategy?.consecutiveBelowMA5 ?? 0}
            globalMarketImpact={signalAttribution?.global_market_impact}
            macroRiskAlignment={signalAttribution?.macro_risk_alignment}
            entryStatus={strategy?.entryStatus ?? null}
            entryReason={strategy?.entryReason}
          />
        </div>
      )}

      {/* 做T信号面板：分时=实时动态+B买/S卖；日线=预测点位（预B/预S）+ 到价提醒 */}
      {(selectedPeriod === '1min' || (selectedPeriod === 'day' && t0Predicted.predicted.length > 0)) && (
        <div className="border-b border-border/50 bg-background/15 px-2 py-1.5">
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
        </div>
      )}

      {isFullscreen ? renderFullscreenPortal() : null}

      {/* ── 空状态 / 首次加载 ─────────────────────────── */}
      {!data && !projection.summary && !error && (
        <div className="flex flex-col items-center justify-center py-8 px-4 text-muted-text">
          {loading ? (
            <>
              <RefreshCw className="h-8 w-8 animate-spin text-primary mb-3" />
              <div className="text-sm font-medium text-foreground">
                {loadingStage === 'fast' ? uiText('auto.components.482') : uiText('auto.components.483')}
              </div>
              <div className="mt-1 text-xs text-muted-text">
                {loadingStage === 'fast'
                  ? uiText('auto.components.484')
                  : uiText('auto.components.485')}
              </div>
            </>
          ) : (
            <>
              <div className="w-14 h-14 rounded-2xl bg-primary/10 border border-primary/20 flex items-center justify-center mb-3">
                <svg className="w-7 h-7 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M13 7h8m0 0v8m0-8l-8 8-4-4-6 6" />
                </svg>
              </div>
              <div className="text-sm text-center text-foreground font-medium">{uiText('auto.components.486')}</div>
              <div className="text-xs text-muted-text text-center mt-1">
                {uiText('auto.components.487')} <span className="font-medium text-primary">Kronos</span> {uiText('auto.components.488')}
              </div>
            </>
          )}
        </div>
      )}

      {/* ── 预测剧本与关键价位 ────────────────────────── */}
      {data?.scenario && (
        <div className="px-2.5 pb-1.5">
          <div className="rounded-xl border border-border/60 bg-background/25 p-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
              <h4 className="text-xs font-semibold text-foreground uppercase tracking-wider">{uiText('auto.components.489')}</h4>
              {/* 交易建议徽章已于 2026-10-07 下线，且已收敛为仅在标题栏保留一处「非交易信号」全局声明
                  （见 SHOW_INLINE_NON_TRADING_LABELS）；scenario.advice 字段仍在响应中保留。 */}
              {SHOW_INLINE_NON_TRADING_LABELS && data.scenario.advice && (
                ENABLE_SCENARIO_ADVICE_BADGE ? (
                  <span className="text-caption font-medium text-red-500 bg-red-500/10 border border-red-500/20 rounded-full px-2.5 py-1">
                    {data.scenario.advice.bias} · {data.scenario.advice.action}
                  </span>
                ) : (
                  <Tooltip content={uiText('auto.components.490')}>
                    <span
                      data-testid="scenario-non-trading-signal"
                      className="text-caption font-medium text-muted-text bg-background/60 border border-border/50 rounded-full px-2.5 py-1"
                    >
                      {uiText('auto.components.273')}
                    </span>
                  </Tooltip>
                )
              )}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-1.5 mb-2">
              {(data.scenario.scenarios ?? []).map((s) => (
                <div key={s.tag} className="rounded-lg border border-border/50 bg-card/50 p-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-caption font-semibold text-foreground">{s.label}</span>
                    {s.prob != null && (
                      <span className="text-caption font-mono text-muted-text bg-background/60 rounded px-1.5 py-0.5 border border-border/40">{s.prob}%</span>
                    )}
                  </div>
                  <p className="mt-1 text-caption text-muted-text leading-relaxed">{s.desc}</p>
                </div>
              ))}
            </div>
            {data.scenario.keyLevels && (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
                <div className="rounded-lg bg-card/40 border border-border/40 px-2 py-1.5">
                  <div className="text-caption text-muted-text mb-0.5">{uiText('auto.components.271')}</div>
                  <div className="text-xsToken font-mono font-semibold text-foreground">
                    {data.scenario.keyLevels.predLow?.toFixed(2)} ~ {data.scenario.keyLevels.predHigh?.toFixed(2)}
                  </div>
                </div>
                <div className="rounded-lg bg-card/40 border border-border/40 px-2 py-1.5">
                  <div className="text-caption text-muted-text mb-0.5">{uiText('auto.components.491')}</div>
                  <div className="text-xsToken font-mono font-semibold text-foreground">
                    {data.scenario.keyLevels.support?.map((v) => v.toFixed(2)).join(' / ') ?? '--'}
                  </div>
                </div>
                <div className="rounded-lg bg-card/40 border border-border/40 px-2 py-1.5">
                  <div className="text-caption text-muted-text mb-0.5">{uiText('auto.components.492')}</div>
                  <div className="text-xsToken font-mono font-semibold text-foreground">
                    {data.scenario.keyLevels.resistance?.map((v) => v.toFixed(2)).join(' / ') ?? '--'}
                  </div>
                </div>
                <div className="rounded-lg bg-card/40 border border-border/40 px-2 py-1.5">
                  <div className="text-caption text-muted-text mb-0.5">{uiText('auto.components.493')}</div>
                  <div className="text-xsToken font-mono font-semibold text-foreground">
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
        <div className="px-2.5 pb-1.5">
          <div className="rounded-xl border border-border/60 bg-background/25 p-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
              <h4 className="text-xs font-semibold text-foreground uppercase tracking-wider">{uiText('auto.components.494')}</h4>
              <div className="flex items-baseline gap-1.5">
                <span className="text-xl font-bold font-mono text-primary">{data.evaluation.metrics.directionAccuracy}%</span>
                <span className="text-caption text-muted-text">{uiText('auto.components.495')}</span>
              </div>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5 text-caption">
              {data.evaluation.metrics.nextDayHitRate != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2 py-1.5">
                  <div className="text-muted-text mb-0.5">{uiText('auto.components.496')}</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.metrics.nextDayHitRate}%</div>
                </div>
              )}
              {data.evaluation.metrics.overallMape != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2 py-1.5">
                  <div className="text-muted-text mb-0.5">{uiText('auto.components.497')}</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.metrics.overallMape}%</div>
                </div>
              )}
              {data.evaluation.metrics.overallBiasPct != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2 py-1.5">
                  <div className="text-muted-text mb-0.5">{uiText('auto.components.498')}</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.metrics.overallBiasPct}%</div>
                </div>
              )}
              {data.evaluation.metrics.profitFactor != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2 py-1.5">
                  <div className="text-muted-text mb-0.5">{uiText('auto.components.499')}</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.metrics.profitFactor}</div>
                </div>
              )}
              {data.evaluation.evaluatedSteps != null && (
                <div className="rounded-lg bg-card/40 border border-border/40 px-2 py-1.5">
                  <div className="text-muted-text mb-0.5">{uiText('auto.components.500')}</div>
                  <div className="font-mono font-semibold text-foreground">{data.evaluation.evaluatedSteps} {uiText('auto.components.501')}</div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 主力吸筹「准备买入」弹窗：按需挂载，每次打开都是一份新的预案表单。 */}
      {buyPrepOpen && buyPlan ? (
        <AccumulationBuyPrepCard
          open
          onClose={() => setBuyPrepOpen(false)}
          stockCode={stockCode}
          stockName={stockName || data?.stockName || initialData?.stock_name || stockCode}
          accountId={accountId}
          positions={simPositions}
          availableCash={simAccount?.cashAvailable ?? 0}
          plan={buyPlan}
          quote={realtimeQuote}
          onDone={(message) => setBuyPrepDone(message)}
        />
      ) : null}

      {/* ── 技术指标与预测解析指南面板 ────────────────────────────── */}
      <PredictionGuidePanel />

      {/* ── 免责声明及图例 ──────────────────────────────────── */}
      <div className="px-2.5 py-2 border-t border-border bg-background/20 flex flex-col gap-2">
        <div className="flex items-center gap-3 text-caption text-muted-text mt-1">
          <span className="font-medium">{uiText('auto.components.502')}</span>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-0.5 rounded-full" style={{ backgroundColor: palette('orange-09') }}></span>
            <span>{uiText('auto.components.503')}</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full text-caption leading-none flex items-center justify-center bg-red-500 text-white">●</span>
            <span>{uiText('auto.components.504')}</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full text-caption leading-none flex items-center justify-center text-green-500">▲</span>
            <span>{uiText('auto.components.505')}</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full text-caption leading-none flex items-center justify-center text-warning">▼</span>
            <span>{uiText('auto.components.144')}</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="w-2.5 h-2.5 rounded-full text-caption leading-none flex items-center justify-center text-blue-500">▼</span>
            <span>{uiText('auto.components.506')}</span>
          </div>
        </div>
        <p className="text-caption text-muted-text/80 leading-relaxed mt-1">
          {uiText('auto.components.507')}
        </p>
      </div>

      {buyPrepDone ? (
        <div className="fixed bottom-4 left-1/2 z-toast -translate-x-1/2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs font-semibold text-emerald-400 shadow-lg">
          {buyPrepDone}
        </div>
      ) : null}
    </div>
  );
};
