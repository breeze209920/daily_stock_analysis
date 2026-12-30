import { formatShanghaiTimeOfDay } from '../../utils/format';
/**
 * 「实时动态」行 —— 甲乙K线分析预测卡片的下半行。
 *
 * 与上方固定预测的分工（必须一眼分清，这是本组件存在的意义）：
 *   · 固定预测：收盘后生成、目标交易日 = 下一交易日，当次不再变化；
 *   · 实时动态：**当前交易日**的运行高 / 运行低 / 最新价，随实时行情高频刷新。
 *
 * 只有「预测目标日 == 实时行情所属交易日」时，后端才给出偏差与区间对照；
 * 其余情况并列展示 + 口径提示，绝不拿明天的预测去比今天的实时价。
 */
import React, { useState } from 'react';
import useSWR from 'swr';
import { Activity, ArrowDownRight, ArrowUpRight, ChevronRight, Minus, RefreshCw, ShieldAlert, Target } from 'lucide-react';
import {
  jiayiScoreApi,
  type DecisionAssist,
  type DecisionAssistMode,
  type JiayiLiveMonitor,
  type JiayiLiveMonitorItem,
  type JiayiLiveReference,
} from '../../api/jiayiScore';
import { klineApi } from '../../api/kline';
import { IntradayBandChart } from './IntradayBandChart';
import { Tooltip } from './Tooltip';
import { uiText } from '../../i18n/translate';
import { describeOhlcIssues, normalizeOhlc } from '../../utils/predictionOhlc';

interface NextDayLiveMonitorProps {
  stockCode?: string;
  /**
   * 调用方（卡片）**正在展示**的那组固定预测四价。
   *
   * 传了就以它为准：行内对照值直接渲染这组数，并把同一组数交给后端算偏差与风险提示。
   * 不传时回落到后端回传的评分快照四价（旧行为，供脱离卡片单独使用的场景）。
   */
  referencePrediction?: JiayiLiveReference | null;
  className?: string;
  /** 中控台紧凑模式：保留实时高/低/最新与动态四价，隐藏长曲线和说明脚注。 */
  compact?: boolean;
  /**
   * 主力吸筹上下文（可选）：由个股中控台把当前吸筹区间传进来，
   * 在「四价动态预测」格内加一行「动态收盘 vs 吸筹区间」的位置判定，
   * 让用户在看动态四价的同时知道是否处于吸筹窗口。不传则完全不改变现有布局。
   */
  accumulationContext?: {
    low: number;
    high: number;
    grade?: string;
    active?: boolean;
  } | null;
  /**
   * 交易决策辅助开关（默认开启）：在四价区下方展示长短线模式切换与数据支撑参考。
   * 关闭则完全不请求、不渲染，供紧凑/嵌入场景使用。
   */
  enableDecisionAssist?: boolean;
}

/**
 * 取「真的有值」的数值。**必须显式挡掉 null/undefined/空串**：`Number(null)` 是 0，
 * 早先直接用 `Number.isFinite(Number(value))` 判空，缺失值会被当成 0 渲染成
 * 「0.00」「0.00%」——2026-10-16 线上即出现「动态开盘 8.34 / 预测开盘 8.25 · 0.00%」
 * 这种凭空多出来的偏差。缺失就该显示 --，无偏差就不显示偏差。
 */
const asNumber = (value: unknown): number | null => {
  if (value === null || value === undefined || value === '') return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};

const formatPrice = (value?: number | null): string => {
  const parsed = asNumber(value);
  return parsed === null ? '--' : parsed.toFixed(2);
};

const pctText = (value?: number | null): string => {
  const parsed = asNumber(value);
  return parsed === null ? '--' : `${parsed > 0 ? '+' : ''}${parsed.toFixed(2)}%`;
};

/**
 * 概率归一化：后端历史版本可能回传 0~1，也可能回传 0~100；
 * 统一成展示用整数百分比，并钳制到 0~100，避免 NaN% / 123% 这类异常读数。
 */
const probabilityPct = (value: unknown): number | null => {
  const parsed = asNumber(value);
  if (parsed === null) return null;
  const fraction = parsed > 1 ? parsed / 100 : parsed;
  return Math.round(Math.min(1, Math.max(0, fraction)) * 100);
};

/** 把数值钳制到 [min, max]，用于进度 / 区间位置等天然有界字段。 */
const clamp = (value: number, min: number, max: number): number => Math.min(max, Math.max(min, value));

const toneOf = (value?: number | null): 'up' | 'down' | 'flat' => {
  const num = asNumber(value);
  if (num === null) return 'flat';
  if (num > 0) return 'up';
  if (num < 0) return 'down';
  return 'flat';
};

// A 股口径：涨=红、跌=绿（与卡片其余部分一致）
const toneClass: Record<'up' | 'down' | 'flat', string> = {
  up: 'text-danger',
  down: 'text-success',
  flat: 'text-muted-text',
};

const warningClass: Record<string, string> = {
  danger: 'border-danger/40 bg-danger/10 text-danger',
  warn: 'border-amber-500/30 bg-amber-500/10 text-amber-500',
  info: 'border-border/50 bg-background/60 text-muted-text',
};

const SESSION_LABEL: Record<string, string> = {
  intraday: '盘中',
  lunch_break: '午间休市',
  premarket: '盘前',
  postmarket: '已收盘',
  non_trading: '非交易时段',
  unknown: '时段未知',
};

/**
 * 实时四价的自动刷新节奏。收盘后返回 0，SWR 不再调度请求；
 * 午休/盘前保留低频唤醒，开市后恢复 8 秒刷新。
 */
export const liveRefreshIntervalFor = (
  state?: Pick<JiayiLiveMonitor, 'isTrading' | 'session'> | null,
): number => {
  if (!state) return 8000;
  if (state.isTrading) return 8000;
  if (state.session === 'postmarket' || state.session === 'non_trading') return 0;
  return 60000;
};

/** 「今日预估」横幅配色：A 股口径涨红跌绿，震荡中性。 */
const BIAS_STYLE: Record<string, { box: string; text: string; label: string }> = {
  up: { box: 'border-danger/40 bg-danger/10', text: 'text-danger', label: '预估上涨' },
  down: { box: 'border-success/40 bg-success/10', text: 'text-success', label: '预估下跌' },
  flat: { box: 'border-border/50 bg-background/60', text: 'text-muted-text', label: '预估震荡' },
  unknown: { box: 'border-border/50 bg-background/60', text: 'text-muted-text', label: '预估待定' },
};


/** 取当日 1min 分时收盘序列（只保留最新交易日，供波动曲线使用）。 */
const latestSessionPoints = (
  bars: Array<{ date?: string; close?: number }>,
): Array<{ date: string; close: number }> => {
  const cleaned = bars
    .map((bar) => ({ date: String(bar.date ?? ''), close: Number(bar.close) }))
    .filter((bar) => bar.date && Number.isFinite(bar.close) && bar.close > 0);
  if (cleaned.length === 0) return [];
  // 取「最新交易日」而不是「数组最后一根」：不假设上游一定按时间升序，
  // 并显式按时间升序返回，保证曲线从左到右是时间顺序。
  const lastDay = cleaned
    .map((bar) => bar.date.slice(0, 10))
    .reduce((a, b) => (a > b ? a : b));
  return cleaned
    .filter((bar) => bar.date.slice(0, 10) === lastDay)
    .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
};

export const NextDayLiveMonitor: React.FC<NextDayLiveMonitorProps> = ({
  stockCode,
  referencePrediction,
  className = '',
  compact = false,
  accumulationContext,
  enableDecisionAssist = true,
}) => {
  // 没有标的代码就没有可刷新的对象：直接不渲染，避免留一条「时段未知」的空壳。
  const enabled = Boolean(stockCode);
  // 长短线模式：短线看 T+2（下下个交易日），中长线看 5~20 交易日持有期。
  const [assistMode, setAssistMode] = useState<DecisionAssistMode>('short');
  // 对照值换了就必须重取：否则卡片换成另一组固定预测后，偏差仍按旧的那组算。
  const referenceKey = referencePrediction
    ? [
        referencePrediction.open ?? null,
        referencePrediction.high ?? null,
        referencePrediction.low ?? null,
        referencePrediction.close ?? null,
        referencePrediction.prevClose ?? null,
        referencePrediction.targetDate ?? null,
      ].join('|')
    : '';
  const key = enabled ? ['jiayi-live', stockCode, referenceKey] : null;
  const { data, error, isLoading, mutate } = useSWR(
    key,
    () => jiayiScoreApi.getLiveMonitor([String(stockCode)], referencePrediction ?? null),
    {
      // 盘中 8 秒一刷（行情接口本身有 10s 缓存，再密不产生新数据）；
      // 已收盘/非交易日彻底停表，午休与盘前低频探测开市。
      refreshInterval: (latest) => liveRefreshIntervalFor(latest?.items?.[0]?.monitor),
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      shouldRetryOnError: false,
    },
  );

  /**
   * 决策辅助：切换模式才重取，盘中随行情低频刷新（60s，与后端缓存同节奏）。
   * 基准价用当前最新价，让盈利空间以「此刻买入」为口径；无行情时不传，后端回落到最近收盘。
   * 关闭开关或无标的代码时 key=null，不发请求。
   *
   * P10：key 只含 code+mode，**不含实时最新价**。盘中最新价每次跳动都会变，若入 key
   * 会让 SWR 把每一次跳动当成新 key 立即重取，请求被放大到秒级；现在由 refreshInterval
   * 按 60s 节奏重取，fetcher 闭包在每次重取时读取当时的 assistLatest，仍以现价为口径。
   */
  const assistEnabled = enabled && enableDecisionAssist;
  const assistLatest = asNumber(data?.items?.[0]?.monitor?.dynamic?.last);
  const { data: assistData, isLoading: assistLoading, mutate: mutateAssist } = useSWR(
    assistEnabled ? ['jiayi-decision-assist', stockCode, assistMode] : null,
    () => jiayiScoreApi.getDecisionAssist(
      String(stockCode),
      assistMode,
      { latestPrice: assistLatest ?? undefined },
    ),
    {
      // 决策辅助取数较重，收盘后无需重复刷新；盘中 60s 一次与后端缓存对齐。
      refreshInterval: () => (data?.items?.[0]?.monitor?.isTrading ? 60000 : 0),
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      shouldRetryOnError: false,
    },
  );

  // 分时曲线（1min）：盘中 60s 重拉（与 K 线抽屉同一节奏），收盘后降低频率；
  // 拉不到就退化为占位，不影响实时三价的展示。
  // 注意：两个 useSWR 都必须在任何提前 return 之前调用（hooks 规则）。
  const { data: intraday } = useSWR(
    enabled ? ['jiayi-live-intraday', stockCode] : null,
    () => klineApi.getMultiPeriodKLine(String(stockCode), {
      periods: ['1min'], withAnnotations: false, fast: true,
    }),
    {
      refreshInterval: data?.items?.[0]?.monitor?.isTrading
        ? 60000
        : liveRefreshIntervalFor(data?.items?.[0]?.monitor) === 0
          ? 0
          : 120000,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      shouldRetryOnError: false,
    },
  );

  if (!enabled) {
    return null;
  }

  const bars = intraday?.periods?.find((p) => p.period === '1min')?.bars ?? [];
  const points = latestSessionPoints(bars);

  const item: JiayiLiveMonitorItem | undefined = data?.items?.[0];
  const monitor = item?.monitor;
  const dynamic = monitor?.dynamic;
  const compare = monitor?.compare;
  const warnings = monitor?.warnings ?? [];
  const prediction = item?.prediction ?? null;
  /** 当日四价的实时预测（后端算；缺字段时整块退化，不影响其它展示） */
  const dynForecast = monitor?.dynamicForecast ?? null;
  /** 9:25 盘面重判段（可选）：开盘价为已实现事实，H/L/C 为条件估计 */
  const rejudge = monitor?.rejudge ?? null;
  const rejudgeAvailable = rejudge?.available !== false && asNumber(rejudge?.open) !== null;
  const rejudgeGateStatus = String(rejudge?.gate?.status ?? 'unavailable');
  const rejudgeGateWeight = asNumber(rejudge?.gate?.weight) ?? 0;
  const rejudgeConfidencePct = (() => {
    const raw = asNumber(rejudge?.confidence);
    if (raw === null) return null;
    return Math.round((raw <= 1 ? raw * 100 : raw) * 10) / 10;
  })();
  const rejudgeEvidence = Array.isArray(rejudge?.evidence) ? rejudge!.evidence! : [];
  const technicalContext = monitor?.technicalContext ?? null;
  const forecastContext = monitor?.forecastContext ?? null;
  const ensemble = forecastContext?.ensemble ?? null;
  /** 动态四价先过一遍展示校验：非有限值显示 --，高低与实体矛盾时收紧并提示。 */
  const dynOhlc = normalizeOhlc(
    {
      open: dynForecast?.open,
      high: dynForecast?.high,
      low: dynForecast?.low,
      close: dynForecast?.close,
    },
    dynamic?.prevClose,
    { maxDeviationPct: 0 },
  );
  const dynProgressRaw = asNumber(dynForecast?.progress);
  const dynProgress = dynProgressRaw === null
    ? null
    : clamp(dynProgressRaw > 1 ? dynProgressRaw / 100 : dynProgressRaw, 0, 1);
  /**
   * 对照用的固定预测：卡片给了就用卡片显示的那组（与上方数字必然一致），
   * 没给才回落到后端回传的评分快照四价。
   */
  const referenceSource: Record<string, unknown> = referencePrediction
    ? {
        open: referencePrediction.open,
        high: referencePrediction.high,
        low: referencePrediction.low,
        close: referencePrediction.close,
      }
    : (prediction as Record<string, unknown> | null) ?? {};
  // 目标日只认卡片那组：混用快照日期会把「这是哪一天的预测」标错
  const predictionTargetDateText = referencePrediction
    ? (referencePrediction.targetDate ? String(referencePrediction.targetDate).slice(0, 10) : null)
    : (monitor?.predictionTargetDate ?? item?.predictionTradeDate ?? null);
  const predictedOpen = asNumber(referenceSource.open);
  const predictedHigh = asNumber(referenceSource.high);
  const predictedLow = asNumber(referenceSource.low);
  const predictedClose = asNumber(referenceSource.close);
  /**
   * 后端回传的四价是否就是我们交给它的那组。
   *
   * 部署期间（静态资源已更新、服务端还没重启）旧后端会忽略 `ref_*`，仍按评分快照算偏差——
   * 那种百分比算在读者看不到的那组数上。此时宁可不显示偏差与区间提示，也不显示一个
   * 对不上的数字（与卡片其余「缺数就不给数」的做法一致）。
   */
  const echoedPrediction = (prediction as Record<string, unknown> | null) ?? null;
  const sameCaliber = !referencePrediction || (
    echoedPrediction !== null
    && (['open', 'high', 'low', 'close'] as const).every((key) => {
      const sent = asNumber(referencePrediction[key]);
      if (sent === null) return true;
      const echoed = asNumber(echoedPrediction[key]);
      return echoed !== null && Math.abs(echoed - sent) < 1e-6;
    })
  );
  const comparable = compare?.comparable === true && sameCaliber;
  const visibleWarnings = sameCaliber ? warnings : [];
  const bias = monitor?.todayBias;
  /**
   * 涨跌方向以**实际涨跌幅**为准，label 只作兜底：
   * 后端异常/旧版本可能给出与 changePct 相反的 label，直接按 label 上色会出现
   * 「写下跌却是红字」这类自相矛盾。changePct 非有限时退回 label。
   */
  const biasChangePct = asNumber(bias?.changePct);
  const biasDirection: 'up' | 'down' | 'flat' = biasChangePct !== null
    ? toneOf(biasChangePct)
    : (bias?.label === 'up' || bias?.label === 'down' ? bias.label : 'flat');
  const biasStyle = BIAS_STYLE[biasDirection] ?? BIAS_STYLE.unknown;
  const biasProbabilityPct = probabilityPct(bias?.upProbability);
  const biasSigmaPct = asNumber(bias?.sigmaRemainingPct);
  const rangePositionRaw = asNumber(compare?.rangePositionPct);
  const rangePositionPct = rangePositionRaw === null ? null : clamp(rangePositionRaw, 0, 100);
  const liveStaleSeconds = asNumber(dynamic?.staleSeconds);
  /** 盘中行情超过 60s 没更新视为延迟：提示用户别把旧价当实时价。 */
  const liveStale = monitor?.isTrading === true && liveStaleSeconds !== null && liveStaleSeconds > 60;
  /**
   * 已收盘（postmarket / 非交易日）：此时「动态预估收盘」就是当日实际收盘，
   * 涨跌也是既成事实——横幅与刷新文案必须跟着换词，别把**事实**写成「预估」
   * （2026-10-16 用户实测：16:21 卡片仍写「预估下跌 -1.76% · 每 8 秒刷新」）。
   */
  const closedSession = !monitor?.isTrading
    && (monitor?.session === 'postmarket' || monitor?.session === 'non_trading');
  const amplitudeSourceText = {
    intraday: '盘中已实现振幅外推',
    intraday_big_move: '盘中已实现振幅外推（大波动补偿）',
    fixed_band: '固定区间量级',
    change_only: '净涨跌幅兜底',
    rejudge: '9:25 盘面重判口径',
    none: '振幅不可得',
  }[String(dynForecast?.amplitudeSource ?? 'none')] ?? '振幅口径待定';
  const biasLabelText = closedSession
    ? ({ up: '当日上涨', down: '当日下跌', flat: '当日震荡', unknown: '当日待定' } as Record<string, string>)[
        biasDirection] ?? '当日待定'
    : biasStyle.label;

  const sessionLabel = monitor?.isTrading
    ? '盘中'
    : SESSION_LABEL[String(monitor?.session ?? 'unknown')] ?? '非交易时段';

  /**
   * 「动态实时四价预测」的四格：当日四价的**实时预测**（后端 `dynamic_forecast`）。
   *
   * 与上方「固定预测」严格区分（这正是本块存在的意义）：
   *   · 开盘：集合竞价结果——09:25 之后就已确定，不再变化；
   *   · 最高/最低：**动态预测**——以固定预测的当日振幅为基准，按剩余时段波动空间从现价向两侧
   *     铺开，并与当日已实现极值取包络（收盘时收敛到实际值），所以它随行情刷新；
   *   · 收盘：动态预估（以当日均价为锚，随时间推进切换到最新价，见 closeEstimateNote）。
   * 每格同时给出「固定预测」对照值与偏离（后端 `dynamic_compare`），供读者看「此刻的预测 vs 收盘后那份」。
   * 日期一律用实时行情所属交易日（`dynamic.tradeDate`），不用预测目标日——
   * 两者不同日时（收盘后看下一交易日预测）本块仍表示「今天这几价走到哪了」。
   */
  const fourPriceCells: Array<{
    key: string;
    label: string;
    /** 实时/已实现值（「现在走到哪」）——次一级展示 */
    live?: number | null;
    liveLabel: string;
    liveTestid: string;
    /** 动态预测值（「按盘中数据预测走到哪」）——大号展示 */
    prediction?: number | null;
    caliber: string;
    /** 这一格是否给「实时 vs 动态预测」的偏差（开盘是既成事实，不与自己比） */
    showDelta: boolean;
  }> = [
    { key: 'open', label: '开盘', live: dynamic?.open, liveLabel: '实时开盘', liveTestid: 'live-open',
      prediction: dynOhlc.open,
      caliber: dynForecast?.caliber?.open ?? '集合竞价结果（已确定）',
      showDelta: false },
    { key: 'high', label: '最高', live: dynamic?.high, liveLabel: '已实现最高', liveTestid: 'live-high',
      prediction: dynOhlc.high,
      caliber: dynForecast?.caliber?.high ?? '随行情刷新的当日预测',
      showDelta: true },
    { key: 'low', label: '最低', live: dynamic?.low, liveLabel: '已实现最低', liveTestid: 'live-low',
      prediction: dynOhlc.low,
      caliber: dynForecast?.caliber?.low ?? '随行情刷新的当日预测',
      showDelta: true },
    { key: 'close', label: '收盘', live: dynamic?.last, liveLabel: '最新价', liveTestid: 'live-last',
      prediction: dynOhlc.close,
      caliber: dynForecast?.caliber?.close ?? '动态预估（当日均价→最新价）',
      showDelta: true },
  ];

  return (
    <div
      data-testid="next-day-live-monitor"
      className={`${compact ? 'mt-1.5 rounded-md px-2.5 py-1.5' : 'mt-2 rounded-lg px-3 py-2'} border border-dashed border-primary/45 bg-primary/[0.07] ${className}`}
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="inline-flex items-center gap-1 rounded-md border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-microToken font-bold text-primary">
          <Activity className={`h-3 w-3 ${monitor?.isTrading ? 'animate-pulse' : ''}`} />
          {uiText('auto.components.338')}
        </span>
        <span className="text-caption font-medium text-foreground/80">{uiText('auto.components.339')}</span>
        <span className="text-caption text-muted-text">
          {closedSession
            ? uiText('auto.components.298')
            : monitor?.isTrading
              ? uiText('auto.components.340')
              : uiText('auto.components.341')}
        </span>
        <span
          data-testid="next-day-live-session"
          className={`rounded-md border px-1.5 py-0.5 text-microToken font-bold ${
            monitor?.isTrading
              ? 'border-danger/30 bg-danger/10 text-danger'
              : 'border-border/50 bg-background/60 text-muted-text'
          }`}
        >
          {sessionLabel}
        </span>
        {liveStale && (
          <Tooltip content={`行情时间戳距现在约 ${Math.round(liveStaleSeconds ?? 0)}s，可能上游延迟；数字仍在自动刷新。`}>
            <span
              data-testid="next-day-live-stale"
              className="rounded-md border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-microToken font-bold text-amber-500"
            >
              {uiText('auto.components.2640')} {Math.round(liveStaleSeconds ?? 0)}s
            </span>
          </Tooltip>
        )}
        <span className="ml-auto flex items-center gap-1 text-caption text-muted-text">
          <span className="font-mono">{formatShanghaiTimeOfDay(dynamic?.updatedAt)}</span>
          <Tooltip content={closedSession ? uiText('auto.components.2491') : uiText('auto.components.2492')}>
            <button
              type="button"
              onClick={() => void mutate()}
              disabled={closedSession}
              aria-label={closedSession ? uiText('auto.components.2493') : uiText('auto.components.2492')}
              className="rounded-md border border-border/50 bg-background/60 p-0.5 text-muted-text transition-colors hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:text-muted-text"
            >
              <RefreshCw className={`h-3 w-3 ${isLoading ? 'animate-spin' : ''}`} />
            </button>
          </Tooltip>
        </span>
      </div>

      {error ? (
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-muted-text">
          <span>{uiText('auto.components.342')}</span>
          <button
            type="button"
            data-testid="next-day-live-retry"
            onClick={() => void mutate()}
            className="rounded border border-border/50 bg-background/60 px-1.5 py-0.5 text-microToken font-medium text-foreground/80 transition-colors hover:bg-background"
          >
            {uiText('auto.components.206')}
          </button>
        </div>
      ) : !monitor || !monitor.liveAvailable ? (
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-muted-text">
          <span>{isLoading ? uiText('auto.components.343') : uiText('auto.components.344')}</span>
          {!isLoading && !monitor ? (
            <button
              type="button"
              data-testid="next-day-live-retry"
              onClick={() => void mutate()}
              className="rounded border border-border/50 bg-background/60 px-1.5 py-0.5 text-microToken font-medium text-foreground/80 transition-colors hover:bg-background"
            >
              {uiText('auto.components.206')}
            </button>
          ) : null}
        </div>
      ) : (
        <>
          {/* 今日预估横幅：当天涨/跌/震荡的最醒目位置（口径=动态预估收盘，非固定预测） */}
          {bias ? (
            <div
              data-testid="next-day-today-bias"
              data-bias={biasDirection}
              className={`mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border px-2 py-1.5 ${biasStyle.box}`}
            >
              {biasDirection === 'up' ? <ArrowUpRight className={`h-5 w-5 ${biasStyle.text}`} /> : null}
              {biasDirection === 'down' ? <ArrowDownRight className={`h-5 w-5 ${biasStyle.text}`} /> : null}
              {biasDirection === 'flat' ? (
                <Minus className={`h-5 w-5 ${biasStyle.text}`} />
              ) : null}
              <span className={`text-base font-extrabold tracking-wide ${biasStyle.text}`}>
                {biasLabelText}
              </span>
              {biasChangePct !== null ? (
                <span className={`font-mono text-xl font-extrabold tabular-nums ${biasStyle.text}`}>
                  {biasChangePct > 0 ? '+' : ''}{biasChangePct.toFixed(2)}%
                </span>
              ) : null}
              {dynamic?.closeEstimate != null ? (
                <span className="font-mono text-labelToken text-muted-text">
                  {closedSession ? uiText('auto.components.284') : uiText('auto.components.345')}{' '}
                  <span className="font-bold text-foreground">{formatPrice(dynamic.closeEstimate)}</span>
                  {dynamic.prevClose != null ? (
                    <span className="ml-1">{uiText('auto.components.346')} {formatPrice(dynamic.prevClose)}）</span>
                  ) : null}
                </span>
              ) : null}
              {/* 涨/跌不只给一个点估计：用**剩余时段波动**补上概率与区间（后端 today_bias，
                  口径与四价动态同一套：σ_rem = 半振幅 × (1-进度)^0.5）。 */}
              {biasProbabilityPct !== null ? (
                <span
                  data-testid="next-day-today-bias-probability"
                  className="font-mono text-labelToken text-muted-text"
                  data-tooltip={bias.uncertaintyNote ?? undefined}
                >
                  {uiText('auto.components.347')}{' '}
                  <span className={`font-bold tabular-nums ${biasStyle.text}`}>
                    {biasProbabilityPct}%
                  </span>
                  {Array.isArray(bias.closeBand) && bias.closeBand.length >= 2 ? (
                    <span className="ml-1 tabular-nums">
                      {uiText('auto.components.348')} {formatPrice(bias.closeBand[0])}~{formatPrice(bias.closeBand[1])}
                    </span>
                  ) : null}
                  {biasSigmaPct !== null ? (
                    <span className="ml-1 tabular-nums">(±{biasSigmaPct.toFixed(2)}%)</span>
                  ) : null}
                </span>
              ) : null}
              {bias.strength ? (
                <span className={`rounded border px-1 py-px text-microToken font-bold ${biasStyle.box} ${biasStyle.text}`}>
                  {bias.strength === 'strong' ? uiText('auto.components.349') : uiText('auto.components.350')}
                </span>
              ) : null}
              <Tooltip
                content={closedSession
                  ? uiText('auto.components.2494')
                  : (dynamic?.closeEstimateNote ?? uiText('auto.components.2495'))}
                className="ml-auto"
              >
                <span className="cursor-help text-microToken underline decoration-dotted underline-offset-2 text-muted-text">
                  {closedSession ? uiText('auto.components.351') : uiText('auto.components.352')}
                </span>
              </Tooltip>
            </div>
          ) : null}

          {/* 四价动态预测：**一格一价**，格内「大号=按盘中数据算出的动态预测」+「小字=现在走到哪
              （实时/已实现）＋它相对预测的偏差」。固定预测不再逐格平行摆放——那排平行线在收盘后
              上下完全一样、看着像冗余（2026-10-16 用户反馈），现在只留底部一行做对照。 */}
          <div
            data-testid="next-day-live-four-price"
            className="mt-1.5 rounded-md border border-primary/30 bg-card/70 px-2.5 py-1.5"
          >
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-caption font-bold tracking-wider text-foreground/85">
                {uiText('auto.components.353')}
              </span>
              <span
                data-testid="next-day-live-four-date"
                className="rounded border border-primary/30 bg-primary/10 px-1 py-px text-microToken font-bold text-primary"
              >
                {dynamic?.tradeDate ? `${dynamic.tradeDate.slice(5)} 当日` : uiText('auto.components.354')}
              </span>
              <span className="text-microToken text-muted-text">
                {closedSession ? uiText('auto.components.355') : uiText('auto.components.356')} · {formatShanghaiTimeOfDay(dynamic?.updatedAt)}
              </span>
              {asNumber(dynForecast?.amplitude) !== null ? (
                <span className="text-microToken text-muted-text">
                  {uiText('auto.components.357')} {formatPrice(dynForecast?.amplitude)}
                  （{amplitudeSourceText}）
                </span>
              ) : null}
              {dynOhlc.anomalous ? (
                <Tooltip content={describeOhlcIssues(dynOhlc.issues)}>
                  <span
                    data-testid="next-day-live-four-warning"
                    className="cursor-help rounded border border-amber-500/30 bg-amber-500/10 px-1 py-px text-microToken font-bold text-amber-500"
                  >
                    {uiText('auto.components.2639')}
                  </span>
                </Tooltip>
              ) : null}
            </div>
            {/* 四价动态预测 × 主力吸筹：把「动态收盘落点」与吸筹区间对照成一句人话，
                只加一行、不复制数据；没有吸筹区间时完全不渲染。 */}
            {accumulationContext && accumulationContext.high > 0 && accumulationContext.low > 0 ? (
              (() => {
                const dynClose = asNumber(dynOhlc.close);
                const inZone = dynClose != null && dynClose >= accumulationContext.low && dynClose <= accumulationContext.high;
                const above = dynClose != null && dynClose > accumulationContext.high;
                const tone = inZone ? 'text-fuchsia-400' : above ? 'text-danger' : 'text-muted-text';
                // 只做位置陈述，不给行动暗示：买/卖判断统一由下方「决策辅助」基于
                // 方向概率 + 盈利空间 + 盈亏比给出，避免仅凭吸筹位置触发追涨式参考。
                const verdict = dynClose == null
                  ? '待盘中收盘'
                  : inZone
                    ? '收盘在吸筹区内·仅位置参考'
                    : above
                      ? '已上破吸筹区·不追高·仅参考'
                      : '收盘在吸筹区下方·结构偏弱';
                return (
                  <div
                    data-testid="next-day-live-accum-context"
                    className="mt-1 rounded border border-fuchsia-500/25 bg-fuchsia-500/[0.06] px-1.5 py-0.5 text-microToken leading-snug"
                  >
                    <span className="font-bold text-fuchsia-400">主力吸筹</span>
                    <span className="ml-1 font-mono text-muted-text">
                      {formatPrice(accumulationContext.low)}–{formatPrice(accumulationContext.high)}
                    </span>
                    {accumulationContext.grade ? (
                      <span className="ml-1 text-muted-text">强度 {accumulationContext.grade}</span>
                    ) : null}
                    <span className={`ml-1 font-semibold ${tone}`}>{verdict}</span>
                  </div>
                );
              })()
            ) : null}
            {dynProgress !== null ? (
              <div
                data-testid="next-day-live-progress"
                className="mt-1 flex items-center gap-1.5"
                data-tooltip={`盘中进度 ${(dynProgress * 100).toFixed(0)}%`}
              >
                <div className="h-1 min-w-[48px] flex-1 overflow-hidden rounded-full bg-border/40">
                  <div
                    className="h-full rounded-full bg-primary/55 transition-[width] duration-500"
                    style={{ width: `${(dynProgress * 100).toFixed(1)}%` }}
                  />
                </div>
                <span className="font-mono text-nanoToken tabular-nums text-muted-text">
                  {uiText('auto.pages.224')} {(dynProgress * 100).toFixed(0)}%
                </span>
              </div>
            ) : null}
            <div className="mt-1.5 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
              {fourPriceCells.map((cell) => (
                <div
                  key={cell.key}
                  data-testid={`next-day-live-four-${cell.key}`}
                  className="min-w-0 rounded-md border border-border/40 bg-background/40 px-2 py-1.5"
                >
                  <div className="text-caption font-bold tracking-wider text-muted-text">{cell.label}</div>
                  <div className={`mt-0.5 font-mono font-extrabold leading-none tabular-nums text-foreground ${compact ? 'text-lg' : 'text-xl'}`}>
                    {formatPrice(cell.prediction)}
                  </div>
                  {compact ? null : (
                    <div className="mt-1 text-microToken leading-tight text-muted-text">
                      {closedSession ? `${cell.liveLabel} · 已收盘实际值` : cell.caliber}
                    </div>
                  )}
                  {/* 「现在走到哪」——这一行才随行情跳动（固定预测那份在卡片底部统一对照） */}
                  {(() => {
                    const live = asNumber(cell.live);
                    const predicted = asNumber(cell.prediction);
                    const delta = (comparable && cell.showDelta
                      && live !== null && predicted !== null && predicted !== 0)
                      ? Number((((live - predicted) / predicted) * 100).toFixed(2))
                      : null;
                    return (
                      <div
                        data-testid={`next-day-${cell.liveTestid}-ref`}
                        className="mt-0.5 flex items-baseline gap-1 font-mono text-caption tabular-nums text-muted-text"
                      >
                        <span
                          data-testid={`next-day-${cell.liveTestid}`}
                          className={live !== null ? 'text-foreground/85' : ''}
                        >
                          {formatPrice(live)}
                        </span>
                        <span className="text-microToken">{cell.liveLabel}</span>
                        {delta !== null ? (
                          <span className={toneClass[toneOf(delta)]}>{pctText(delta)}</span>
                        ) : null}
                      </div>
                    );
                  })()}
                </div>
              ))}
            </div>
            {/* 9:25 盘面重判：开盘价经行情确认后为已实现事实，H/L/C 以开盘价为锚重估；
                先验门控不通过时固定预测只作对照。后端未接入时不渲染，布局与旧版一致。 */}
            {rejudgeAvailable ? (
              <div
                data-testid="next-day-live-rejudge"
                className="mt-1.5 rounded-md border border-amber-500/25 bg-amber-500/[0.05] px-2 py-1.5"
              >
                <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
                  <span className="text-caption font-bold tracking-wider text-amber-400">9:25 盘面重判</span>
                  <span
                    data-testid="next-day-live-rejudge-gate"
                    className={`rounded border px-1 py-px text-microToken font-bold ${
                      rejudgeGateStatus === 'failed'
                        ? 'border-danger/35 bg-danger/10 text-danger'
                        : rejudgeGateStatus === 'passed'
                          ? 'border-success/35 bg-success/10 text-success'
                          : 'border-border/40 bg-background/40 text-muted-text'
                    }`}
                  >
                    {rejudgeGateStatus === 'failed'
                      ? `先验失准·仅对照${asNumber(rejudge?.gate?.gapErrPct) !== null ? `（开盘偏差 ${rejudge?.gate?.gapErrPct}%）` : ''}`
                      : rejudgeGateStatus === 'passed'
                        ? `先验通过·权重 ${rejudgeGateWeight.toFixed(2)}`
                        : '先验不可评估'}
                  </span>
                  <span className="text-microToken text-muted-text">
                    {rejudge?.closed
                      ? '已收盘定型'
                      : rejudge?.method === 'rejudge_roll'
                        ? `盘中滚动 ${Math.round((asNumber(rejudge?.progress) ?? 0) * 100)}%`
                        : '开盘定格 v1'}
                  </span>
                  {rejudgeConfidencePct !== null ? (
                    <span className="ml-auto font-mono text-microToken text-muted-text">
                      置信度 {rejudgeConfidencePct}%
                    </span>
                  ) : null}
                </div>
                <div className="mt-1.5 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                  {([
                    { key: 'open', label: '开', value: rejudge?.open, hint: '已实现' },
                    { key: 'high', label: '高', value: rejudge?.high, hint: '条件估计' },
                    { key: 'low', label: '低', value: rejudge?.low, hint: '条件估计' },
                    { key: 'close', label: '收', value: rejudge?.close, hint: '条件估计' },
                  ] as const).map((cell) => (
                    <div
                      key={cell.key}
                      data-testid={`next-day-live-rejudge-${cell.key}`}
                      className="min-w-0 rounded-md border border-border/40 bg-background/40 px-2 py-1"
                    >
                      <div className="flex items-baseline justify-between gap-1">
                        <span className="text-caption font-bold tracking-wider text-muted-text">{cell.label}</span>
                        <span className="text-nanoToken text-muted-text/80">{cell.hint}</span>
                      </div>
                      <div className="mt-0.5 font-mono text-base font-extrabold leading-none tabular-nums text-foreground">
                        {formatPrice(cell.value)}
                      </div>
                      {cell.key === 'close' && !compact && Array.isArray(rejudge?.closeRangeP80) && rejudge?.closeRangeP80?.length === 2 ? (
                        <div className="mt-1 text-nanoToken leading-tight text-muted-text">
                          80% 区间 {formatPrice(rejudge.closeRangeP80[0])}–{formatPrice(rejudge.closeRangeP80[1])}
                        </div>
                      ) : null}
                    </div>
                  ))}
                </div>
                {!compact && rejudgeEvidence.length > 0 ? (
                  <div
                    data-testid="next-day-live-rejudge-evidence"
                    className="mt-1.5 space-y-0.5 border-t border-border/30 pt-1"
                  >
                    {rejudgeEvidence.slice(0, 9).map((ev) => (
                      <div
                        key={String(ev.key ?? ev.label)}
                        className="flex flex-wrap items-baseline gap-x-1 text-microToken leading-snug text-muted-text"
                      >
                        <span className="font-bold text-foreground/80">{ev.label}</span>
                        <span
                          className={`rounded border px-1 py-px text-nanoToken ${
                            ev.level === '真实'
                              ? 'border-success/30 bg-success/10 text-success'
                              : ev.level === '代理'
                                ? 'border-amber-500/30 bg-amber-500/10 text-amber-500'
                                : 'border-border/40 bg-background/40 text-muted-text'
                          }`}
                        >
                          {ev.level ?? '缺失'}
                        </span>
                        <span className="min-w-0 break-words">{ev.value}</span>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
            {ensemble?.available ? (
              <div
                data-testid="next-day-live-forecast-context"
                className="mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 rounded-md border border-sky-500/20 bg-sky-500/5 px-1.5 py-1 text-microToken text-muted-text"
              >
                <Tooltip content={uiText('auto.components.358')}>
                  <span className="cursor-help font-bold text-sky-400 underline decoration-dotted underline-offset-2">
                    {uiText('auto.components.359')}
                  </span>
                </Tooltip>
                <span className="font-semibold text-foreground/85">{ensemble.label}</span>
                {(ensemble.evidence ?? []).slice(0, 5).map((item) => {
                  const score = item.score ?? 0;
                  return (
                    <Tooltip key={item.key} content={item.detail}>
                      <span
                        className={`rounded border border-border/40 bg-background/50 px-1 py-px font-mono ${
                          score >= 0.15 ? 'text-danger' : score <= -0.15 ? 'text-success' : 'text-muted-text'
                        }`}
                      >
                        {item.layer} {score > 0 ? '+' : ''}{score.toFixed(2)}
                      </span>
                    </Tooltip>
                  );
                })}
                <span className="ml-auto font-mono">
                  {uiText('auto.components.270')} {probabilityPct(ensemble.confidence) !== null ? `${probabilityPct(ensemble.confidence)}%` : '--'}
                </span>
              </div>
            ) : technicalContext?.available ? (
              <div
                data-testid="next-day-live-technical-context"
                className="mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 rounded-md border border-sky-500/20 bg-sky-500/5 px-1.5 py-1 text-microToken text-muted-text"
              >
                <Tooltip content={uiText('auto.components.360')}>
                  <span className="cursor-help font-bold text-sky-400 underline decoration-dotted underline-offset-2">
                    {uiText('auto.components.361')}
                  </span>
                </Tooltip>
                <span className="text-foreground/75">{technicalContext.rangeRegime}</span>
                {(technicalContext.signals ?? []).map((signal) => (
                  <span key={signal} className="rounded border border-border/40 bg-background/50 px-1 py-px">
                    {signal}
                  </span>
                ))}
                {technicalContext.confidence != null ? (
                  <span className="ml-auto font-mono">
                    {uiText('auto.components.270')} {probabilityPct(technicalContext.confidence) !== null ? `${probabilityPct(technicalContext.confidence)}%` : '--'}
                  </span>
                ) : null}
              </div>
            ) : null}
            {/* 固定预测：只留这一行对照（不逐格平行摆放），并说明它当天不再变 */}
            <div
              data-testid="next-day-live-fixed-refs"
              className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 border-t border-border/30 pt-1.5 font-mono text-microToken tabular-nums text-muted-text"
            >
              <span className="font-sans font-bold">
                {uiText('auto.components.365')}{predictionTargetDateText ? `（${predictionTargetDateText.slice(5)}，仅对照）` : uiText('auto.components.366')}：
              </span>
              <span>{uiText('auto.components.111')} {formatPrice(predictedOpen)}</span>
              <span>{uiText('auto.components.112')} {formatPrice(predictedHigh)}</span>
              <span>{uiText('auto.components.113')} {formatPrice(predictedLow)}</span>
              <span>{uiText('auto.components.114')} {formatPrice(predictedClose)}</span>
            </div>
            {compact ? null : <div className="mt-1 text-microToken leading-snug text-muted-text">
              {uiText('auto.components.367')} {dynProgress !== null ? `${(dynProgress * 100).toFixed(0)}%` : '--'}
              {asNumber(dynForecast?.remainingExtent) !== null ? `、剩余空间 ±${formatPrice(dynForecast?.remainingExtent)}` : ''}
              {uiText('auto.components.368')}{dynamic?.closeEstimateNote ? `；${dynamic.closeEstimateNote}` : ''}{uiText('auto.components.369')}
            </div>}
            {/* 实时链路状态：延迟预算、信号、回测/实盘有效性、因子贡献（后端 v2 可选字段） */}
            {compact || !monitor?.pipeline ? null : (
              <div
                data-testid="next-day-live-pipeline"
                className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 border-t border-border/30 pt-1.5 text-microToken text-muted-text"
              >
                <span className="font-sans font-bold text-sky-400">实时链路</span>
                <span className="font-mono">
                  {asNumber(monitor.pipeline.latencyMs) !== null
                    ? `${Number(monitor.pipeline.latencyMs).toFixed(2)}ms`
                    : '--'}
                  {asNumber(monitor.pipeline.budgetMs) !== null
                    ? ` / ${Number(monitor.pipeline.budgetMs).toFixed(0)}ms` : ''}
                </span>
                <span className={monitor.pipeline.budgetOk ? 'text-success' : 'text-amber-500'}>
                  {monitor.pipeline.budgetOk ? '延迟达标' : '超预算'}
                </span>
                {monitor.signal?.label ? (
                  <span className="text-foreground/75">{monitor.signal.label}</span>
                ) : null}
                {monitor.validation ? (
                  <span className="font-mono">
                    回测{monitor.validation.backtestEffective ? '有效' : '未达标'}
                    {' · '}实盘{monitor.validation.liveEffective ? '有效' : '未判定'}
                  </span>
                ) : null}
                {(forecastContext?.contributions ?? [])
                  .slice()
                  .sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution))
                  .slice(0, 3)
                  .map((item) => (
                    <Tooltip key={item.key} content={item.detail}>
                      <span className="cursor-help rounded border border-border/40 bg-background/50 px-1 py-px font-mono">
                        {item.key} {item.contribution > 0 ? '+' : ''}{item.contribution.toFixed(2)}
                      </span>
                    </Tooltip>
                  ))}
              </div>
            )}
          </div>

      {/* 交易决策辅助：长短线模式切换 + 数据支撑参考。
          诚实性契约由后端保证：abstain / 非 actionable 时 feasibility=insufficient，
          此处只如实渲染，绝不把弱信号包装成买入指令。 */}
      {assistEnabled ? (
        <DecisionAssistPanel
          assist={assistData ?? null}
          loading={assistLoading}
          mode={assistMode}
          onModeChange={setAssistMode}
          onRefresh={() => void mutateAssist()}
        />
      ) : null}

      {/* 波动曲线：实时走势 × 固定预测区间。两条标签各自带交易日，
          收盘后（预测下一交易日 vs 当日实时）不会被误读成"正在预测区间内运行"。 */}
      {compact ? null : (
        <IntradayBandChart
          points={points}
          predictedHigh={predictedHigh !== null && predictedHigh > 0 ? predictedHigh : null}
          predictedLow={predictedLow !== null && predictedLow > 0 ? predictedLow : null}
          pathLabel={`实时走势${dynamic?.tradeDate ? ` ${dynamic.tradeDate.slice(5)}` : ''}`}
          bandLabel={`固定预测区间${predictionTargetDateText ? ` ${predictionTargetDateText.slice(5)}` : ''}`}
        />
      )}

      {!compact && comparable && rangePositionPct !== null ? (
            <div data-testid="next-day-live-range-bar" className="mt-2">
              <div className="flex items-center justify-between text-microToken text-muted-text">
                <span>{uiText('auto.components.370')}</span>
                <span className="font-mono">{rangePositionPct.toFixed(0)}%</span>
              </div>
              <div className="relative mt-1 h-1.5 rounded-full bg-gradient-to-r from-success/35 via-border/50 to-danger/35">
                <span
                  className="absolute top-1/2 h-3 w-[3px] -translate-y-1/2 rounded-full bg-foreground shadow-sm"
                  style={{ left: `calc(${rangePositionPct.toFixed(1)}% - 1.5px)` }}
                />
              </div>
            </div>
          ) : null}
        </>
      )}

      {!sameCaliber ? (
        <div
          data-testid="next-day-live-caliber-skew"
          className="mt-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-1.5 py-1 text-caption leading-snug text-amber-500"
        >
          {uiText('auto.components.371')}
        </div>
      ) : null}

      {visibleWarnings.length > 0 ? (
        <div className="mt-2 space-y-1">
          {visibleWarnings.map((warning) => (
            <div
              key={warning.code}
              data-testid={`next-day-live-warning-${warning.code}`}
              className={`flex items-start gap-1 rounded-md border px-1.5 py-1 text-caption leading-snug ${
                warningClass[warning.level] ?? warningClass.info
              }`}
            >
              {warning.level === 'danger' || warning.level === 'warn' ? (
                <ShieldAlert className="mt-px h-3 w-3 shrink-0" />
              ) : null}
              <span>{warning.text}</span>
            </div>
          ))}
        </div>
      ) : null}

      {compact ? null : <div className="mt-1.5 flex flex-wrap items-center gap-x-2 text-microToken text-muted-text">
        <span>
          {uiText('auto.components.372')}
        </span>
        <Tooltip content={uiText('auto.components.373')}>
          <span className="cursor-help underline decoration-dotted underline-offset-2">{uiText('auto.components.220')}</span>
        </Tooltip>
        {dynamic?.dataSource ? <span className="font-mono">{dynamic.dataSource}</span> : null}
        {dynamic?.quoteAligned === false ? (
          <span
            data-testid="next-day-live-unaligned"
            className="rounded bg-amber-500/10 px-1 text-amber-500"
            data-tooltip={`对齐异常：${(dynamic.alignmentFlags ?? []).join('、') || '行情归属日或前收不一致'}`}
          >
            行情未对齐
          </span>
        ) : null}
      </div>}
    </div>
  );
};

/**
 * 交易决策辅助面板（独立子组件）。
 *
 * 只做如实渲染：上涨概率（0.38~0.62 的弱信号）、情景区间、盈亏比与可行性判断
 * 全部来自后端；feasibility=insufficient / actionable=false 时不显示任何买入倾向，
 * 并固定展示免责声明。模式切换在组件内完成，切 short/long 触发父级 SWR 重取。
 */
function DecisionAssistPanel({
  assist,
  loading,
  mode,
  onModeChange,
  onRefresh,
}: {
  assist: DecisionAssist | null;
  loading: boolean;
  mode: DecisionAssistMode;
  onModeChange: (mode: DecisionAssistMode) => void;
  onRefresh: () => void;
}) {
  const modeBtn = (target: DecisionAssistMode, label: string) => (
    <button
      type="button"
      data-testid={`decision-assist-mode-${target}`}
      aria-pressed={mode === target}
      onClick={() => onModeChange(target)}
      className={`rounded px-2 py-0.5 text-microToken font-bold transition-colors ${
        mode === target
          ? 'border border-primary/40 bg-primary/15 text-primary'
          : 'border border-border/40 bg-background/50 text-muted-text hover:text-foreground'
      }`}
    >
      {label}
    </button>
  );

  const feasibilityTone = (f: DecisionAssist['feasibility'] | undefined): string => (
    f === 'watch'
      ? 'border-danger/40 bg-danger/10 text-danger'
      : f === 'neutral'
        ? 'border-amber-500/30 bg-amber-500/10 text-amber-500'
        : 'border-border/50 bg-background/60 text-muted-text'
  );

  const target = assist?.available ? assist.target : null;
  const isShort = mode === 'short';

  return (
    <div
      data-testid="decision-assist-panel"
      className="mt-2 rounded-lg border border-emerald-500/30 bg-emerald-500/[0.04] px-2.5 py-2"
    >
      {/* 标题 + 模式切换 */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="inline-flex items-center gap-1 text-caption font-bold text-foreground/85">
          <Target className="h-3.5 w-3.5 text-emerald-500" />
          决策辅助
        </span>
        <div className="flex items-center gap-1">
          {modeBtn('short', '短线 · T+2')}
          {modeBtn('long', '中长线 · 5-20日')}
        </div>
        <span className="text-microToken text-muted-text">
          {isShort ? '下下个交易日情景' : `持有期情景 · ${assist?.horizonDays ?? 10} 交易日`}
        </span>
        <button
          type="button"
          data-testid="decision-assist-refresh"
          onClick={onRefresh}
          disabled={loading}
          aria-label="刷新决策辅助"
          className="ml-auto rounded border border-border/50 bg-background/60 p-0.5 text-muted-text transition-colors hover:text-foreground disabled:opacity-40"
        >
          <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
        </button>
      </div>

      {!assist || !assist.available ? (
        <div className="mt-1.5 text-caption leading-snug text-muted-text">
          {loading ? '正在生成数据支撑参考…' : (assist?.reason ?? '数据不足，暂无法生成决策参考')}
        </div>
      ) : (
        <>
          {/* 情景区间 + 概率 + 可行性，一行内分清「价格情景」与「方向能力」 */}
          <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
            {isShort ? (
              <>
                <span className="font-mono text-caption text-muted-text">
                  情景四价
                  <span className="ml-1 text-foreground/85">
                    开 {formatPrice(target?.open)} 高 {formatPrice(target?.high)} 低 {formatPrice(target?.low)} 收 {formatPrice(target?.close)}
                  </span>
                </span>
                {target?.changePct != null ? (
                  <span className={`font-mono text-caption font-bold ${toneClass[toneOf(target.changePct)]}`}>
                    {pctText(target.changePct)}
                  </span>
                ) : null}
              </>
            ) : assist.holding ? (
              <span className="font-mono text-caption text-muted-text">
                持有期情景
                <span className="ml-1 text-foreground/85">
                  {formatPrice(assist.holding.scenarioLow)} ~ {formatPrice(assist.holding.scenarioHigh)}
                  （中值 {formatPrice(assist.holding.scenarioCenter)}）
                </span>
              </span>
            ) : null}
            <span
              data-testid="decision-assist-probability"
              className="rounded border border-border/40 bg-background/50 px-1.5 py-0.5 font-mono text-microToken text-foreground/80"
              data-tooltip="上涨概率为历史实证标定的弱信号（0.38~0.62），不是收益保证"
            >
              上涨概率 <b className="tabular-nums">{Math.round(assist.upProbability * 100)}%</b>
              <span className="ml-1 text-muted-text">{assist.directionLabel}</span>
            </span>
            <span
              data-testid="decision-assist-feasibility"
              className={`rounded border px-1.5 py-0.5 text-microToken font-bold ${feasibilityTone(assist.feasibility)}`}
            >
              {assist.feasibilityCn}
            </span>
          </div>

          {/* 盈利空间（参考情景，不是承诺）+ 盈亏比。
              P11：feasibility=insufficient / 非 actionable 时数据不足以支撑明确决策，
              此时继续展示「参考空间 / 盈亏比」会被误读为可操作结论，故整行隐藏，
              只留下面的降级理由与免责声明——诚实性优先于信息密度。 */}
          {assist.feasibility !== 'insufficient' && assist.actionable ? (
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-microToken text-muted-text">
              <span>参考空间</span>
              <span className="text-danger">上 {pctText(assist.upsidePct)}</span>
              <span className="text-success">下 {pctText(assist.downsidePct)}</span>
              {assist.rewardRiskRatio != null ? (
                <span>盈亏比 <b className="tabular-nums text-foreground/80">{assist.rewardRiskRatio.toFixed(2)}</b></span>
              ) : null}
              <span className="font-sans text-muted-text">· 以现价为基准的情景区间，非收益承诺</span>
            </div>
          ) : null}

          {/* 数据依据（仅展示后端给出的理由，不自行推断） */}
          {assist.reasons.length > 0 ? (
            <div className="mt-1 flex flex-wrap items-center gap-x-1 text-microToken text-muted-text">
              <ChevronRight className="h-3 w-3 text-emerald-500" />
              {assist.reasons.slice(0, 3).map((reason, idx) => (
                <span key={idx} className="rounded border border-border/40 bg-background/50 px-1 py-px">
                  {reason}
                </span>
              ))}
            </div>
          ) : null}

          {/* 免责声明：固定展示，不可关闭 */}
          <div
            data-testid="decision-assist-disclaimer"
            className="mt-1.5 border-t border-border/30 pt-1 text-microToken leading-snug text-muted-text"
          >
            <ShieldAlert className="mr-1 inline h-3 w-3" />
            {assist.disclaimer}
          </div>
        </>
      )}
    </div>
  );
}

export default NextDayLiveMonitor;
