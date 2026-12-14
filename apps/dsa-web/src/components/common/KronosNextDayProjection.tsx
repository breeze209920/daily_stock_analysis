import React from 'react';
import { ArrowDownRight, ArrowUpRight, ChevronDown, ChevronUp, Info, TrendingUp } from 'lucide-react';
import type { ForecastSummary } from '../../types/analysis';
import { formatDateTimeIntl } from '../../utils/format';
import { formatTradingDateLabel } from '../../utils/nextDayProjection';
import { NextDayLiveMonitor } from './NextDayLiveMonitor';
import { Tooltip } from './Tooltip';
import { uiText } from '../../i18n/translate';
import { describeOhlcIssues, normalizeOhlc } from '../../utils/predictionOhlc';

interface KronosNextDayProjectionProps {
  summary?: ForecastSummary;
  nextTradingDate?: string;
  asOfDate?: string;
  generatedAt?: string;
  /**
   * 四价口径来源徽章。详情页面板与列表页必须同源，命中评分快照时由调用方
   * 传入说明文案（如「四价与列表页同源 · 评分快照」），避免同一只票两处数字打架。
   */
  sourceBadge?: string;
  /**
   * 本交易日（今天）的预测四价。
   *
   * 来源：上一交易日**收盘后**已生成的评分快照（目标日=今天），调用方负责校验
   * 其数据日早于今天——只有锚点已收盘的那份才是合法的「今日预测」。
   * 收盘前用它替代被拦截的次日预测，保证今天该有的预测四价不丢。
   */
  todayPrediction?: {
    open?: number | null;
    high?: number | null;
    low?: number | null;
    close?: number | null;
    prevClose?: number | null;
    /** 四价所预测的交易日（=今天）；用于在面板上显式标出「预测日」，避免与「数据截至（锚点）」混淆。 */
    targetDate?: string | null;
  } | null;
  /** 本交易日预测的口径标注（如「Kronos 面板」/「本地引擎」） */
  todayPredictionLabel?: string;
  /**
   * 标的代码：提供时卡片会多带一条「实时动态」信息带（当前交易日运行高/低/最新）。
   * 不提供则完全不渲染该带（保持旧布局），便于列表页等无法拿到代码的场景复用。
   */
  stockCode?: string;
  className?: string;
  /** 中控台紧凑模式：压缩价格字号与实时区，隐藏非必要的长说明。 */
  compact?: boolean;
  /** 主力吸筹上下文：透传给「四价动态预测」块，展示动态收盘 vs 吸筹区间的位置判定。 */
  accumulationContext?: { low: number; high: number; grade?: string; active?: boolean } | null;
}

const formatPrice = (value?: number | null): string => (
  value != null && Number.isFinite(Number(value)) && Number(value) > 0 ? Number(value).toFixed(2) : '--'
);

const formatGeneratedAt = (value?: string): string =>
  formatDateTimeIntl(value, {
    locale: 'zh-CN',
    fields: {
      timeZone: 'Asia/Shanghai',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    },
    empty: '',
  });

type DirectionTone = 'up' | 'down' | 'flat' | 'unknown';

const directionTone = (value?: number | null, reference?: number | null): DirectionTone => {
  if (
    value == null || reference == null
    || !Number.isFinite(Number(value)) || !Number.isFinite(Number(reference))
    || Number(reference) <= 0
  ) return 'unknown';
  if (Number(value) > Number(reference)) return 'up';
  if (Number(value) < Number(reference)) return 'down';
  return 'flat';
};

/** 目标日 OHLC 内部涨跌幅：只比较同日预测价，不引用上一交易日锚定收盘。 */
const pctBetween = (
  value?: number | null,
  reference?: number | null,
): number | null => {
  if (
    value == null || reference == null
    || !Number.isFinite(Number(value))
    || !Number.isFinite(Number(reference))
    || Number(reference) <= 0
  ) return null;
  return (Number(value) - Number(reference)) / Number(reference) * 100;
};

const formatPctBetween = (
  value?: number | null,
  reference?: number | null,
): string => {
  const pct = pctBetween(value, reference);
  return pct == null ? '--' : `${pct > 0 ? '+' : ''}${pct.toFixed(2)}%`;
};

const directionClass: Record<DirectionTone, string> = {
  up: 'text-danger',
  down: 'text-success',
  flat: 'text-muted-text',
  unknown: 'text-foreground',
};

/** 涨跌徽章配色（涨=红、跌=绿、平/未知=中性），供开盘/收盘并排卡共用。 */
const toneBadgeClass = (tone: DirectionTone): string => (
  tone === 'up'
    ? 'border-danger/30 bg-danger/10 text-danger'
    : tone === 'down'
      ? 'border-success/30 bg-success/10 text-success'
      : 'border-border/50 bg-background/60 text-muted-text'
);

// 模块内「非交易信号」标注是否渲染。
// 2026-10-07 置 false：收敛为仅在 PredictionPanel 标题栏保留一处全局声明，
// 避免同一面板出现多个重复标签。summary 数据仍保留，未删除。
// 采用开关而非删除以保留回滚能力；置 true 即可恢复原标注。
const SHOW_NON_TRADING_LABEL = false;

export const KronosNextDayProjection: React.FC<KronosNextDayProjectionProps> = ({
  summary,
  nextTradingDate,
  asOfDate,
  generatedAt,
  sourceBadge,
  todayPrediction,
  todayPredictionLabel,
  stockCode,
  className = '',
  compact = false,
  accumulationContext,
}) => {
  const hasQuote = [
    summary?.nextDayModelRawOpen,
    summary?.nextDayModelRawHigh,
    summary?.nextDayModelRawLow,
    summary?.nextDayModelRawClose,
    summary?.nextDayOpen,
    summary?.nextDayHigh,
    summary?.nextDayLow,
    summary?.nextDayClose,
  ].some((value) => Number.isFinite(value));
  const confidence = summary?.nextDayConfidence;
  const confidenceClass = confidence == null
    ? 'text-muted-text'
    : confidence >= 60
      ? 'text-cyan-500 bg-cyan-500/10'
      : confidence >= 40
        ? 'text-amber-500 bg-amber-500/10'
        : 'text-orange-500 bg-orange-500/10';
  // ── 三层结构所需口径：固定预测的涨跌幅只使用目标日预测 OHLC 内部价格 ──
  const lastClose = summary?.lastClose;
  const rawOpenVal = summary?.nextDayRawOpen;
  const rawCloseVal = summary?.nextDayRawClose;
  const modelRawOpenVal = summary?.nextDayModelRawOpen;
  const modelRawHighVal = summary?.nextDayModelRawHigh;
  const modelRawLowVal = summary?.nextDayModelRawLow;
  const modelRawCloseVal = summary?.nextDayModelRawClose;
  const nextDayRegime = summary?.nextDayRegime;
  const fusion = summary?.nextDayFusion;
  // 主显示 = 融合最终四价（Kronos 原始 + 多维市场支持 + 新闻动态）；缺失时回退到模型原始值。
  const openValRaw = summary?.nextDayOpen ?? modelRawOpenVal ?? rawOpenVal;
  const highValRaw = summary?.nextDayHigh ?? modelRawHighVal;
  const lowValRaw = summary?.nextDayLow ?? modelRawLowVal;
  const closeValRaw = summary?.nextDayClose ?? modelRawCloseVal ?? rawCloseVal;
  // 出库后的展示校验：脏值隐藏、高低与实体矛盾时收紧，并把异常原因透传到界面提示。
  const normalizedOhlc = normalizeOhlc(
    { open: openValRaw, high: highValRaw, low: lowValRaw, close: closeValRaw },
    lastClose,
  );
  const ohlcIssueText = describeOhlcIssues(normalizedOhlc.issues);
  const openVal = normalizedOhlc.open;
  const highVal = normalizedOhlc.high;
  const lowVal = normalizedOhlc.low;
  const closeVal = normalizedOhlc.close;
  const referenceOpenVal = modelRawOpenVal;
  const referenceCloseVal = modelRawCloseVal;
  const closePct = pctBetween(closeVal, openVal);
  const openTone = directionTone(openVal, openVal);
  const highTone = directionTone(highVal, openVal);
  const lowTone = directionTone(lowVal, openVal);
  const closeTone = directionTone(closeVal, openVal);

  // 次日「盘中」区间条：最低 → 最高，并标出预测收盘的落点
  const rangeSpan = highVal != null && lowVal != null && highVal > lowVal
    ? highVal - lowVal
    : 0;
  const closePos = rangeSpan > 0 && closeVal != null
    ? Math.min(1, Math.max(0, (closeVal - (lowVal ?? 0)) / rangeSpan))
    : 0.5;

  const predictionDateText = formatTradingDateLabel(nextTradingDate, { dateOnly: true });
  const dataDateText = formatTradingDateLabel(asOfDate, { dateOnly: true });
  const generatedText = formatGeneratedAt(generatedAt);
  const switchedToNextDay = Boolean(
    nextTradingDate
    && asOfDate
    && String(nextTradingDate).slice(0, 10) > String(asOfDate).slice(0, 10),
  );
  // 数据状态文案：优先采用后端 marketPhase（盘中/盘前/盘后）。
  // 盘中预测已注入当日实时 bar（锚点=最新实时），此时「目标日 > 数据日」仍成立，
  // 但绝不能说成「收盘后已切换至下一交易日」——那是盘后语义。
  const marketPhase = summary?.dataFreshness?.marketPhase;
  // 盘中降级：联网全源失败后 _prepare_history_df 静默回退仓库，锚点停在上一交易日。
  // 此时不能沿用「已含当日实时行情」的乐观文案，否则用户会误以为锚点是最新价。
  const intradayDegraded = Boolean(summary?.dataFreshness?.intradayDegraded);
  const freshnessLabel = marketPhase === 'intraday'
    ? (intradayDegraded
        ? '盘中实时取数失败，锚点已回落至上一交易日收盘'
        : '盘中，已含当日实时行情（未收盘）')
    : marketPhase === 'premarket'
      ? '盘前，采用上一交易日收盘数据'
      : marketPhase === 'postclose'
        ? '收盘后已切换至下一交易日'
        : switchedToNextDay
          ? '收盘后已切换至下一交易日'
          : '采用最近交易日收盘数据';
  const freshnessTone = intradayDegraded
    ? 'font-bold text-amber-500'
    : marketPhase === 'intraday'
      ? 'font-bold text-amber-500'
      : switchedToNextDay
        ? 'font-bold text-danger'
        : 'font-semibold';
  const [showDetails, setShowDetails] = React.useState(false);

  // 收盘前硬性拦截（2026-10-14 用户要求）──────────────────────────────
  // `dataFreshness.anchorUnfinishedToday` 为后端显式标记：锚点就是「今天」且今天尚未收盘，
  // 即用未完成的当日 bar 外推下一交易日。这种预测必然不精确（实测 10-14 11:45 在展示
  // 10-15 的预测），因此收盘前**不出现**次日预测价、预测日与详情。
  // 但「今天该有的预测四价」不能丢：改用调用方传入的、上一交易日收盘后已生成的
  // 本交易日预测（见 todayPrediction，调用方负责校验其数据日早于今天）。
  // 判定在服务端（src/services/kronos/horizon_intelligence.py 的 anchor_unfinished_today）。
  if (summary?.dataFreshness?.anchorUnfinishedToday) {
    const todayOpen = todayPrediction?.open ?? null;
    const todayHigh = todayPrediction?.high ?? null;
    const todayLow = todayPrediction?.low ?? null;
    const todayClose = todayPrediction?.close ?? null;
    const todayRef = todayPrediction?.prevClose ?? summary?.lastClose ?? null;
    const hasTodayQuote = [todayOpen, todayHigh, todayLow, todayClose]
      .some((value) => Number.isFinite(value));
    const todayRows: Array<{ label: string; value?: number | null }> = [
      { label: '开盘', value: todayOpen },
      { label: '最高', value: todayHigh },
      { label: '最低', value: todayLow },
      { label: '收盘', value: todayClose },
    ];
    // 显式标出「预测日」：与正常分支一致地把目标日摆在标题行，
    // 避免用户把上面的「数据截至（锚点）」误读成四价所属交易日。
    const todayTargetText = todayPrediction?.targetDate
      ? formatTradingDateLabel(todayPrediction.targetDate, { dateOnly: true })
      : '';
    return (
      <div
        data-testid="kronos-next-day-strip"
        className={`rounded-xl border border-border/45 bg-background/35 px-3 py-3 shadow-sm ${className}`}
      >
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <TrendingUp className="h-4 w-4 shrink-0 text-primary" />
          <span className="text-sm font-extrabold tracking-wide text-foreground">
            {uiText('auto.components.244')}
          </span>
          <span className="inline-flex items-center gap-1 rounded-full border border-violet-500/25 bg-violet-500/10 px-1.5 py-0.5 text-caption font-bold leading-none text-violet-500">
            <span className="h-1 w-1 rounded-full bg-violet-500" />
            {uiText('auto.components.110')}
          </span>
          {todayTargetText ? (
            <span
              data-testid="kronos-today-target-date"
              className="rounded-md border border-primary/30 bg-primary/15 px-2 py-0.5 text-xs font-bold text-primary"
            >
              “{todayTargetText}”
            </span>
          ) : null}
        </div>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption text-muted-text">
          <span>
            {uiText('auto.components.245')} <span className="font-mono font-semibold text-foreground/90">{dataDateText}</span>
          </span>
          {generatedText ? (
            <span>
              {uiText('auto.components.246')} <span className="font-mono font-semibold text-foreground/90">{generatedText}</span>
            </span>
          ) : null}
        </div>

        {hasTodayQuote ? (
          <div data-testid="kronos-today-prediction" className="mt-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="inline-flex items-center gap-1 rounded-md border border-primary/25 bg-primary/10 px-1.5 py-0.5 text-microToken font-bold text-primary">
                {uiText('auto.components.247')}
              </span>
              <span className="text-caption text-muted-text">{uiText('auto.components.248')}</span>
              {todayPredictionLabel ? (
                <span className="rounded border border-violet-500/25 bg-violet-500/10 px-1 py-px text-microToken font-medium text-violet-500">
                  {todayPredictionLabel}
                </span>
              ) : null}
              <span className="text-microToken text-muted-text/70">
                {uiText('auto.components.249')}
              </span>
            </div>
            <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
              {todayRows.map((row) => {
                const tone = directionTone(row.value ?? undefined, todayOpen ?? undefined);
                return (
                  <div key={row.label} className="min-w-0 rounded-lg border border-border/40 bg-card/60 px-2 py-1.5">
                    <div className="text-caption font-bold tracking-wider text-muted-text">{row.label}</div>
                    <div className={`mt-0.5 font-mono text-xl font-extrabold leading-none tabular-nums ${directionClass[tone]}`}>
                      {formatPrice(row.value ?? undefined)}
                    </div>
                    <div
                      data-testid={`kronos-today-${row.label}-pct`}
                      className={`mt-1 font-mono text-labelToken font-bold tabular-nums ${directionClass[tone]}`}
                    >
                      {formatPctBetween(row.value, todayOpen)}
                    </div>
                  </div>
                );
              })}
            </div>
            <div
              data-testid="kronos-next-day-blocked"
              className="mt-2 rounded-md border border-border/50 bg-background/50 px-2 py-1.5 text-caption leading-snug text-muted-text"
            >
              {uiText('auto.components.250')}
              <span className="font-bold text-foreground">{uiText('auto.components.251')}</span>
              {uiText('auto.components.252')}
            </div>
          </div>
        ) : (
          <div
            data-testid="kronos-next-day-blocked"
            className="mt-2 rounded-lg border border-border/50 bg-background/50 px-3 py-2.5 text-labelToken leading-snug text-muted-text"
          >
            {uiText('auto.components.253')}
            <span className="font-bold text-foreground">{uiText('auto.components.254')}</span>
            {uiText('auto.components.255')}
            <span className="mt-1 block text-caption text-muted-text/80">
              {uiText('auto.components.256')}
            </span>
          </div>
        )}

        {/* 实时动态行（本交易日分支同样要有）：卡片走「本交易日」这条路径时（今天尚未收盘，
            下一秒日预测按设计被拦截），**实时动态 + 动态四价预测更该在这里出现**——
            它对照的就是本卡上方这组「本交易日预测四价」，而不是那份还没生成的次日预测。
            2026-10-16 用户反馈「下面还没生效」正是缺了这一段：此前该分支提前 return，
            实时动态行只写在正常分支里，盘中根本渲染不出来。 */}
        {stockCode ? (
          <NextDayLiveMonitor
            stockCode={stockCode}
            accumulationContext={accumulationContext}
            referencePrediction={{
              open: todayOpen,
              high: todayHigh,
              low: todayLow,
              close: todayClose,
              prevClose: todayRef,
              targetDate: todayPrediction?.targetDate ?? null,
            }}
          />
        ) : null}
      </div>
    );
  }

  // 详情面板明细项（仅展示有值的字段）
  // 注：原「方向 / 动作依据 / 方向降级」三项已下线——1 日回测显示其无预测力且方向相反，
  // 为避免误导用户不再展示（数据字段仍保留在 summary 中）。
  const detailItems: Array<{ label: string; value: string }> = [
    nextDayRegime
      ? {
        label: '口径',
        value: [
          nextDayRegime.board || '--',
          nextDayRegime.volBucket,
          nextDayRegime.limitUpCount ? `${nextDayRegime.limitUpCount}连板` : null,
        ].filter(Boolean).join(' · '),
      }
      : null,
    fusion
      ? {
        label: '融合',
        value: [
          fusion.market?.source === 'comprehensive' ? '综合研判' : '三维分',
          fusion.market?.score != null ? `${fusion.market.score}` : null,
          fusion.market?.coverage != null ? `覆盖 ${(fusion.market.coverage * 100).toFixed(0)}%` : null,
          fusion.combinedSupport != null
            ? `支持 ${fusion.combinedSupport > 0 ? '+' : ''}${fusion.combinedSupport.toFixed(2)}`
            : null,
          fusion.news?.impact != null && fusion.news.impact !== 0
            ? `新闻 ${fusion.news.impact > 0 ? '+' : ''}${fusion.news.impact.toFixed(2)}`
            : null,
          fusion.adjustPct != null
            ? `修正 ${fusion.adjustPct > 0 ? '+' : ''}${fusion.adjustPct.toFixed(2)}%`
            : null,
        ].filter(Boolean).join(' · '),
      }
      : null,
    fusion?.market?.hardVetoes && fusion.market.hardVetoes.length > 0
      ? { label: '硬风险', value: `${fusion.market.hardVetoes.length} 项 · 已限制上修` }
      : null,
    summary?.nextDayConsensusScore != null ? { label: '共识分', value: `${summary.nextDayConsensusScore.toFixed(0)} 分` } : null,
    summary?.nextDayDataQualityScore != null ? { label: '数据质量', value: `${summary.nextDayDataQualityScore.toFixed(0)} 分` } : null,
    summary?.nextDayGapPct != null ? { label: '跳空幅度', value: `${summary.nextDayGapPct > 0 ? '+' : ''}${summary.nextDayGapPct.toFixed(2)}%` } : null,
    summary?.maxIntradayAmplitudePct != null ? { label: '最大日内振幅', value: `${summary.maxIntradayAmplitudePct.toFixed(2)}%` } : null,
    summary?.expectedProfitRatio != null ? { label: '预期收益', value: `${summary.expectedProfitRatio > 0 ? '+' : ''}${summary.expectedProfitRatio.toFixed(2)}%` } : null,
    summary?.reliableHorizon != null ? { label: '可靠天数', value: `${summary.reliableHorizon} 天` } : null,
    summary?.dispersionPct != null ? { label: '样本离散度', value: `${summary.dispersionPct.toFixed(1)}%` } : null,
    summary?.dataSource ? { label: '数据源', value: summary.dataSource } : null,
  ].filter((item): item is { label: string; value: string } => item != null);

  return (
    <div
      data-testid="kronos-next-day-strip"
      className={`${compact ? 'rounded-lg px-2.5 py-2' : 'rounded-xl px-3 py-3'} border border-border/45 bg-background/35 shadow-sm ${className}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <TrendingUp className="h-4 w-4 shrink-0 text-primary" />
          <span className="text-sm font-extrabold tracking-wide text-foreground">
            {uiText('auto.components.244')}
          </span>
          <span className="inline-flex items-center gap-1 rounded-full border border-violet-500/25 bg-violet-500/10 px-1.5 py-0.5 text-caption font-bold leading-none text-violet-500">
            <span className="h-1 w-1 rounded-full bg-violet-500" />
            {uiText('auto.components.110')}
          </span>
          <span className="rounded-md border border-primary/30 bg-primary/15 px-2 py-0.5 text-xs font-bold text-primary">
            “{predictionDateText}”
          </span>
        </div>
        <div className="flex items-center gap-1.5 text-caption text-muted-text">
          {summary && detailItems.length > 0 ? (
            <button
              type="button"
              onClick={() => setShowDetails((v) => !v)}
              aria-expanded={showDetails}
              className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-caption font-bold transition-colors ${
                showDetails
                  ? 'border-violet-500/30 bg-violet-500/15 text-violet-500'
                  : 'border-border/50 bg-background/60 text-muted-text hover:text-foreground hover:border-border'
              }`}
            >
              {showDetails ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
              {uiText('auto.components.257')}
            </button>
          ) : null}
        </div>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption text-muted-text">
        <span>
          {uiText('auto.components.245')} <span className="font-mono font-semibold text-foreground/90">{dataDateText}</span>
        </span>
        {generatedText ? (
          <span>
            {uiText('auto.components.246')} <span className="font-mono font-semibold text-foreground/90">{generatedText}</span>
          </span>
        ) : null}
        <span className={freshnessTone}>
          {freshnessLabel}
        </span>
      </div>

      {/* 盘中降级提示：联网取数全失败后回落仓库，锚点停在上一交易日。
          这是「开盘预测比实际高很多」的已知成因之一，必须显式告知，
          且此类结果不写入预测台账（见 service.py / next_day_ledger.py）。 */}
      {intradayDegraded ? (
        <div
          data-testid="kronos-intraday-degraded-hint"
          className="mt-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-caption leading-snug text-amber-500"
        >
          {uiText('auto.components.258')}
          <span className="font-mono font-bold">{dataDateText}</span>
          {uiText('auto.components.259')}
        </div>
      ) : null}

      {hasQuote ? (
        <>
          <div className="mt-2 flex items-center gap-1.5">
            <span className="inline-flex items-center gap-1 rounded-md border border-primary/25 bg-primary/10 px-1.5 py-0.5 text-microToken font-bold text-primary">
              {uiText('auto.components.260')}
            </span>
            <span className="text-caption text-muted-text">{uiText('auto.components.248')}</span>
            {sourceBadge ? (
              <span className="rounded border border-violet-500/25 bg-violet-500/10 px-1 py-px text-microToken font-medium text-violet-500">
                {sourceBadge}
              </span>
            ) : null}
            {normalizedOhlc.anomalous ? (
              <Tooltip content={ohlcIssueText || uiText('auto.components.2638')}>
                <span
                  data-testid="kronos-ohlc-warning"
                  className="cursor-help rounded border border-amber-500/30 bg-amber-500/10 px-1 py-px text-microToken font-bold text-amber-500"
                >
                  {uiText('auto.components.2639')}
                </span>
              </Tooltip>
            ) : null}
            <span className="text-microToken text-muted-text/70">
              {uiText('auto.components.261')}
            </span>
          </div>

          {/* ── 带 A：固定预测（收盘后生成，当次不再变化）──
              2026-10-15 布局重构：把「判决层（开/收）+ 区间层（高/低）」合并进同一条信息带，
              与下方「实时动态」带形成清晰的两段式，避免多块小卡片并列、读者分不清哪一行动。 */}
          {/* 开/收 与 高低 始终同排：左侧判读区加宽，右侧高低收紧，
              避免窄屏（<640px）时高低被挤到第二行。 */}
          <div className="mt-1.5 grid grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)] gap-1.5 sm:gap-2">
            <div className="rounded-lg border border-primary/30 bg-card/70 px-2 py-2 ring-1 ring-inset ring-primary/10 sm:px-3">
              <div className="grid grid-cols-2 gap-2 sm:gap-3">
                {/* 开盘（左） */}
                <div className="min-w-0">
                  <div className="text-caption font-bold tracking-wider text-muted-text">
                    {uiText('auto.components.262')}
                  </div>
                  <div
                    data-tone={openTone}
                    className={`mt-1 font-mono font-extrabold leading-none tabular-nums ${compact ? 'text-2xl sm:text-3xl' : 'text-3xl sm:text-4xl'} ${directionClass[openTone]}`}
                  >
                    {formatPrice(openVal)}
                    <span className="ml-1 align-baseline text-xs font-bold text-muted-text">{uiText('auto.components.263')}</span>
                  </div>
                  <div className="mt-2">
                    <span
                      data-testid="kronos-fused-open-pct"
                      data-tone={openTone}
                      className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 font-mono text-base font-extrabold tabular-nums ${toneBadgeClass(openTone)}`}
                    >
                      {formatPctBetween(openVal, openVal)}
                    </span>
                    {referenceOpenVal != null
                      && (openVal == null || Math.abs(referenceOpenVal - openVal) >= 0.005) ? (
                      <div data-testid="kronos-model-raw-open" className="mt-1 text-caption text-muted-text">
                        {uiText('auto.components.264')}{' '}
                        <span className="font-mono text-foreground/80">{formatPrice(referenceOpenVal)}</span>
                        <span className="ml-1 font-mono text-foreground/80">
                          {formatPctBetween(referenceOpenVal, referenceOpenVal)}
                        </span>
                      </div>
                    ) : null}
                  </div>
                </div>
                {/* 收盘（右） */}
                <div className="min-w-0 border-l border-border/30 pl-2 sm:pl-3">
                  <div className="text-caption font-bold tracking-wider text-muted-text">
                    {uiText('auto.components.265')}
                  </div>
                  <div
                    data-tone={closeTone}
                    className={`mt-1 font-mono font-extrabold leading-none tabular-nums ${compact ? 'text-2xl sm:text-3xl' : 'text-3xl sm:text-4xl'} ${directionClass[closeTone]}`}
                  >
                    {formatPrice(closeVal)}
                    <span className="ml-1 align-baseline text-xs font-bold text-muted-text">{uiText('auto.components.263')}</span>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <span
                      data-testid="kronos-fused-close-pct"
                      data-tone={closeTone}
                      className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 font-mono text-base font-extrabold tabular-nums ${toneBadgeClass(closeTone)}`}
                    >
                      {closePct != null && closePct > 0 ? <ArrowUpRight className="h-4 w-4" /> : null}
                      {closePct != null && closePct < 0 ? <ArrowDownRight className="h-4 w-4" /> : null}
                      {formatPctBetween(closeVal, openVal)}
                    </span>
                  </div>
                  {referenceCloseVal != null
                    && (closeVal == null || Math.abs(referenceCloseVal - closeVal) >= 0.005) ? (
                    <div data-testid="kronos-model-raw-close" className="mt-1 text-caption text-muted-text">
                      {uiText('auto.components.264')}{' '}
                      <span className="font-mono text-foreground/80">{formatPrice(referenceCloseVal)}</span>
                      <span className="ml-1 font-mono text-foreground/80">
                        {formatPctBetween(referenceCloseVal, referenceOpenVal)}
                      </span>
                    </div>
                  ) : null}
                </div>
              </div>
            </div>

            {/* ── ② 区间层：次日最高/最低（上/下）+ 盘中区间条与收盘落点 ── */}
            <div
              data-testid="kronos-fixed-range"
              className="rounded-lg border border-border/40 bg-background/40 px-2 py-1.5 sm:px-3 sm:py-2"
            >
              <div className="mb-1.5 flex flex-wrap items-center justify-between gap-x-1.5 gap-y-0.5">
                <span className="shrink-0 text-microToken font-bold tracking-wider text-muted-text">{uiText('auto.components.266')}</span>
                <span
                  data-testid="kronos-fixed-immutable"
                  className="whitespace-nowrap rounded border border-border/50 bg-background/60 px-1 py-px text-microToken font-medium leading-none text-muted-text"
                >
                  {uiText('auto.components.267')}
                </span>
              </div>
              <div className="flex items-baseline justify-between gap-1.5">
                <span className="shrink-0 text-caption font-bold tracking-wider text-muted-text">{uiText('auto.components.268')}</span>
                <span
                  data-tone={highTone}
                  className={`ml-auto font-mono font-extrabold leading-none tabular-nums ${compact ? 'text-lg sm:text-xl' : 'text-xl sm:text-2xl'} ${directionClass[highTone]}`}
                >
                  {formatPrice(highVal)}
                </span>
                <span
                  data-testid="kronos-fused-high-pct"
                  data-tone={highTone}
                  className={`w-14 shrink-0 text-right font-mono text-xs font-bold tabular-nums ${directionClass[highTone]}`}
                >
                  {formatPctBetween(highVal, openVal)}
                </span>
              </div>
              {rangeSpan > 0 ? (
                <div className="relative mt-2 h-1.5 rounded-full bg-gradient-to-r from-success/35 via-border/50 to-danger/35">
                  <span
                    className="absolute top-1/2 h-3.5 w-[3px] -translate-y-1/2 rounded-full bg-foreground shadow-sm"
                    style={{ left: `calc(${(closePos * 100).toFixed(1)}% - 1.5px)` }}
                  />
                </div>
              ) : null}
              <div className="mt-2 flex items-baseline justify-between gap-1.5">
                <span className="shrink-0 text-caption font-bold tracking-wider text-muted-text">{uiText('auto.components.269')}</span>
                <span
                  data-tone={lowTone}
                  className={`ml-auto font-mono font-extrabold leading-none tabular-nums ${compact ? 'text-lg sm:text-xl' : 'text-xl sm:text-2xl'} ${directionClass[lowTone]}`}
                >
                  {formatPrice(lowVal)}
                </span>
                <span
                  data-testid="kronos-fused-low-pct"
                  data-tone={lowTone}
                  className={`w-14 shrink-0 text-right font-mono text-xs font-bold tabular-nums ${directionClass[lowTone]}`}
                >
                  {formatPctBetween(lowVal, openVal)}
                </span>
              </div>
            </div>
          </div>

          {/* ── 带 B：实时动态（当前交易日的运行高/低/最新，随行情刷新）──
              与固定预测严格区分：口径、数据源、刷新节奏都不同，且目标是「预测 vs 实际」的对照提醒。 */}
          {/* 对照值＝本卡上方正在显示的这组固定预测四价（含锚定前收盘与预测日）：
              偏差与风险提示由后端按同一组数计算，同一张卡上只会有一组预测数字。 */}
          {stockCode ? (
            <NextDayLiveMonitor
              stockCode={stockCode}
              compact={compact}
              accumulationContext={accumulationContext}
              referencePrediction={{
                open: openVal,
                high: highVal,
                low: lowVal,
                close: closeVal,
                prevClose: lastClose,
                targetDate: nextTradingDate,
              }}
            />
          ) : null}

          {/* ── 带 C：脚注（置信度 / 预测区间 / 高波动提示）；口径、融合、硬风险已收进「详情」──
              降级为小字，不与上面三层争视觉。 */}
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-border/30 pt-2 text-caption">
            {summary?.nextDayConfidence != null ? (
              <span className="font-medium text-muted-text">
                {uiText('auto.components.270')} <span className={`rounded-md px-1.5 py-0.5 font-mono text-labelToken font-extrabold ${confidenceClass}`}>{summary.nextDayConfidence.toFixed(0)}%</span>
              </span>
            ) : null}
            {summary?.nextDayRangeLow != null && summary?.nextDayRangeHigh != null ? (
              <Tooltip content={uiText('prediction.rps.tip')}>
                <span className="cursor-help font-medium text-muted-text">
                  {uiText('prediction.rps.range', {
                    low: formatPrice(summary.nextDayRangeLow),
                    high: formatPrice(summary.nextDayRangeHigh),
                    level: Math.round((summary.nextDayRangeLevel ?? 0.8) * 100),
                  })}
                </span>
              </Tooltip>
            ) : null}
            {/* L4 概率 / 相对强弱：与四价、区间并排的旁路读数，缺失时整条不渲染，
                保证旧接口（没有这两组字段）下的布局与之前完全一致。 */}
            {summary?.nextDayProbUp != null ? (
              <span className="font-medium text-muted-text">
                {uiText('prediction.rps.prob', { prob: summary.nextDayProbUp.toFixed(1) })}
                {summary.nextDayProbCalibration && summary.nextDayProbCalibration !== 'identity' ? (
                  <span className="ml-1 text-microToken text-muted-text/70">· {summary.nextDayProbCalibration}</span>
                ) : null}
              </span>
            ) : null}
            {summary?.nextDayRelStrengthRank != null && summary?.nextDayRelStrengthN != null ? (
              <span className="font-medium text-muted-text">
                {uiText('prediction.rps.rel', {
                  rank: summary.nextDayRelStrengthRank,
                  n: summary.nextDayRelStrengthN,
                  pct: summary.nextDayRelStrengthPct != null
                    ? summary.nextDayRelStrengthPct.toFixed(0)
                    : '--',
                  band: summary.nextDayRelStrengthBand ?? '--',
                })}
              </span>
            ) : null}
            {/* 行业中性分位：与全市场分位并列，专门剔除板块普涨带来的整体偏强；
                组内样本不足或行业未收录时后端不下发，这里整条不渲染。 */}
            {summary?.nextDayRelStrengthIndustryRank != null
              && summary?.nextDayRelStrengthIndustryN != null ? (
              <Tooltip content={uiText('prediction.rps.rel.industry.tip')}>
                <span
                  data-testid="kronos-industry-strength"
                  className="cursor-help font-medium text-muted-text"
                >
                  {uiText('prediction.rps.rel.industry', {
                    rank: summary.nextDayRelStrengthIndustryRank,
                    n: summary.nextDayRelStrengthIndustryN,
                    pct: summary.nextDayRelStrengthIndustryPct != null
                      ? summary.nextDayRelStrengthIndustryPct.toFixed(0)
                      : '--',
                    band: summary.nextDayRelStrengthIndustryBand ?? '--',
                    industry: summary.nextDayRelStrengthIndustryName ?? '--',
                  })}
                </span>
              </Tooltip>
            ) : null}
            {/* 原「动作」徽章（逢低买入/逢高抛出）已下线：1 日回测显示其方向相反；
                中性「非交易信号」标注亦已收敛至标题栏一处（见 SHOW_NON_TRADING_LABEL），
                数据字段仍保留在 summary 中。 */}
            {SHOW_NON_TRADING_LABEL && (
              <Tooltip
                content={uiText('auto.components.272')}
                className="ml-auto"
              >
                <span
                  data-testid="kronos-non-trading-signal"
                  className="rounded-md border border-border/50 bg-background/60 px-2 py-1 text-labelToken font-bold text-muted-text"
                >
                  {uiText('auto.components.273')}
                </span>
              </Tooltip>
            )}
          </div>
          {/* 高波动提示：模型预测的盘中区间明显窄于该股近期实际振幅时给出。
              判定在服务端完成（近 20 日实际振幅中位 ÷ 预测振幅 ≥ 1.35，
              见 src/services/kronos/service.py 的 AMPLITUDE_RISK_RATIO）；
              这里只做展示，不改动任何预测价。 */}
          {summary?.nextDayRangeRisk === 'high'
            && summary?.nextDayRecentAmplitudePct != null
            && summary?.nextDayPredAmplitudePct != null ? (
            <div
              data-testid="kronos-amplitude-risk-hint"
              className="mt-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-caption leading-snug text-amber-500"
            >
              {uiText('auto.components.274')}{' '}
              <span className="font-mono font-bold">{summary.nextDayRecentAmplitudePct.toFixed(2)}%</span>
              {uiText('auto.components.275')}{' '}
              <span className="font-mono font-bold">{summary.nextDayPredAmplitudePct.toFixed(2)}%</span>
              {summary.nextDayAmplitudeRatio != null
                ? `（${summary.nextDayAmplitudeRatio.toFixed(1)} 倍）`
                : ''}
              {uiText('auto.components.276')}
            </div>
          ) : null}
          {/* 两条长说明（口径 + 台账差异）不再各占一整段：合并成一行脚注 + 悬停展开，
             把省下的 5~6 行小字还给列表。文本一字未删，只是改成按需阅读。 */}
          <Tooltip
            className="mt-1.5"
            content={[
              uiText('auto.components.2484'),
              uiText('auto.components.2485'),
            ].join('\n\n')}
          >
            <div
              data-testid="kronos-intraday-range-explainer"
              className="inline-flex items-center gap-1 text-microToken leading-none text-muted-text/70"
            >
              <Info className="h-3 w-3 shrink-0" />
              <span>{uiText('auto.components.277')}</span>
            </div>
          </Tooltip>
        </>
      ) : (
        <div className="mt-3 flex items-center justify-center rounded-lg border border-dashed border-border/50 py-3 text-caption text-muted-text">
          {uiText('auto.components.278')}
        </div>
      )}

      {/* ── 预测详情（点击「预测详情」展开） ── */}
      {showDetails && detailItems.length > 0 ? (
        <div className="mt-2.5 grid grid-cols-2 sm:grid-cols-3 gap-1.5 border-t border-border/30 pt-2.5">
          {detailItems.map((item) => (
            <div
              key={item.label}
              className="rounded-md border border-border/40 bg-background/40 px-2 py-1.5 min-w-0"
            >
              <div className="text-microToken font-bold tracking-wider text-muted-text uppercase">{item.label}</div>
              <div className="mt-0.5 truncate text-labelToken font-bold text-foreground">{item.value}</div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
};
