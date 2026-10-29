import React, { useMemo, useState } from 'react';
import type {
  ForecastSummary,
  ReportDetails as ReportDetailsType,
  ReportMeta,
  ReportStrategy,
  ReportSummary as ReportSummaryType,
} from '../../types/analysis';
import { getSentimentLabel } from '../../types/analysis';
import { Card, Tooltip } from '../common';
import { formatDateTime } from '../../utils/format';
import { getMarketPhaseSummaryLabel } from '../../utils/marketPhase';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';
import type { JiayiPrediction } from '../../api/jiayiScore';
import { useRealtimeQuote } from '../../hooks';
import { buildFourPriceDecision, type FourPriceDecision } from '../../utils/fourPriceDecision';
import {
  ArrowDownRight,
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  Gauge,
  RefreshCw,
  Target,
  TrendingUp,
} from 'lucide-react';
import { uiText } from '../../i18n/translate';

/** 手动展开/收起核心洞察的本地偏好：自动找平只是默认值，用户点过之后以手动选择为准。 */
const CORE_INSIGHT_VISIBILITY_KEY = 'dsa.reportOverview.coreInsight';

type CoreInsightVisibility = 'shown' | 'hidden';

function readCoreInsightVisibility(): CoreInsightVisibility | null {
  try {
    const raw = localStorage.getItem(CORE_INSIGHT_VISIBILITY_KEY);
    return raw === 'shown' || raw === 'hidden' ? raw : null;
  } catch {
    // 隐私模式下 localStorage 可能不可写，忽略即可回到自动模式
    return null;
  }
}

const StockOutlookPanel = React.lazy(() =>
  import('./StockOutlookPanel').then((module) => ({ default: module.StockOutlookPanel })),
);

/** 根据操作建议文本推断语义色类 */
function getActionCardClass(action?: string | null, advice?: string | null): string {
  const raw = (action ?? advice ?? '').toLowerCase();
  if (/buy|买入|加仓|建仓/.test(raw))  return 'action-card-buy';
  if (/sell|卖出|减仓|清仓/.test(raw)) return 'action-card-sell';
  if (/hold|持有|持股/.test(raw))      return 'action-card-hold';
  if (/watch|观望|等待/.test(raw))     return 'action-card-watch';
  return '';
}

/** 迷你价格 Sparkline（5个数据点 SVG） */
const PriceSparkline: React.FC<{
  currentPrice: number | null | undefined;
  changePct: number | null | undefined;
}> = ({ currentPrice, changePct }) => {
  const isUp = (changePct ?? 0) >= 0;
  const color = isUp ? 'var(--home-price-up)' : 'var(--home-price-down)';

  // 生成5点模拟迷你走势（基于涨跌幅方向）
  // 始终在顶层调用 useMemo，不受 currentPrice 为 null 影响
  const pts = useMemo(() => {
    const base = currentPrice ?? 0;
    const pct = changePct ?? 0;
    const range = Math.abs(pct) * 0.4 + 0.5;
    return isUp
      ? [base - range * 1.2, base - range * 0.4, base - range * 0.8, base, base + range * 0.3]
      : [base + range * 1.2, base + range * 0.4, base + range * 0.8, base, base - range * 0.3];
  }, [currentPrice, changePct, isUp]);

  if (currentPrice == null) return null;

  const w = 48, h = 18, pad = 1;
  const min = Math.min(...pts);
  const max = Math.max(...pts);
  const rng = max - min || 1;
  const points = pts
    .map((v, i) => {
      const x = pad + (i / (pts.length - 1)) * (w - pad * 2);
      const y = h - pad - ((v - min) / rng) * (h - pad * 2);
      return `${x},${y}`;
    })
    .join(' ');

  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true" style={{ overflow: 'visible' }}>
      <defs>
        <linearGradient id={`sg-${isUp ? 'up' : 'dn'}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.2" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon
        points={`${pad},${h - pad} ${points} ${w - pad},${h - pad}`}
        fill={`url(#sg-${isUp ? 'up' : 'dn'})`}
      />
      <polyline
        points={points}
        fill="none"
        stroke={color}
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
};

interface ReportOverviewProps {
  meta: ReportMeta;
  summary: ReportSummaryType;
  strategy?: ReportStrategy;
  details?: ReportDetailsType;
  isHistory?: boolean;
  /**
   * Kronos 预测 / 实时行情同步过来的最新价格，优先级高于实时轮询和历史快照。
   */
  overridePrice?: number;
  overrideChangePct?: number;
  kronosForecast?: ForecastSummary;
  fourPricePrediction?: Partial<JiayiPrediction> | null;
  /**
   * 报告页统一算好的四价决策对象（单一口径）。
   *
   * 传入时本组件直接复用，不再自行 useMemo 一份——否则概览头和下方
   * 「四价预测 · 甲乙K线分析」卡可能因为 currentPrice 取数不同而给出两套数字。
   */
  resolvedFourPriceDecision?: FourPriceDecision | null;
  /**
   * 去掉外层 Card 包裹：宿主已经是「甲乙分析 · K线」模块卡片时，
   * 再套一层边框会变成卡中卡。
   */
  bare?: boolean;
  /**
   * 只渲染概览本身（名称/价格/情绪/建议/趋势/洞察），
   * 不渲染 StockOutlookPanel 兜底与风控约束——这两块仍留在报告页原位置。
   */
  heroOnly?: boolean;
  /**
   * 「核心洞察」右侧的插槽（当前放预测面板的「长线方向」卡）。
   *
   * 方向与预测天数都归 PredictionPanel 持有，通过 heroSlot 的 render prop 注入，
   * 避免 ReportOverview 再复制一套方向判定、也不让预测天数变成两份状态。
   */
  insightAside?: React.ReactNode;
  /**
   * 隐藏「核心洞察」正文。
   *
   * 由预测面板按两栏实测高度决定：右栏更高时收起，让两栏自然找平；
   * 隐藏态仍保留一行标题与「展开」按钮，用户可手动覆盖（选择记在 localStorage），
   * 手动选择优先于自动判断。
   */
  hideCoreInsight?: boolean;
}


/**
 * 报告概览区组件 - 终端风格
 */
export const ReportOverview: React.FC<ReportOverviewProps> = ({
  meta,
  summary,
  strategy,
  details,
  overridePrice,
  overrideChangePct,
  kronosForecast,
  fourPricePrediction,
  resolvedFourPriceDecision,
  bare = false,
  heroOnly = false,
  insightAside,
  hideCoreInsight = false,
}) => {
  // 自动判断（AI 判定接管 / 宿主按两栏实测高度找平）只是默认值；
  // 用户手动点过展开或收起之后，以手动选择为准，并记到下个会话。
  const [manualCoreInsight, setManualCoreInsight] = useState<CoreInsightVisibility | null>(
    readCoreInsightVisibility,
  );
  const coreInsightHidden = manualCoreInsight
    ? manualCoreInsight === 'hidden'
    : hideCoreInsight;
  const toggleCoreInsight = () => {
    const next: CoreInsightVisibility = coreInsightHidden ? 'shown' : 'hidden';
    setManualCoreInsight(next);
    try {
      localStorage.setItem(CORE_INSIGHT_VISIBILITY_KEY, next);
    } catch {
      // 写入失败就只在本次渲染生效，不阻断交互
    }
  };
  const { reportLanguage } = meta;
  const normalizedLanguage = normalizeReportLanguage(reportLanguage);
  const text = getReportText(normalizedLanguage);
  
  // ---- 实时行情轮询机制 ----
  const { quote: liveQuote, refresh: refreshQuote, isLoading: isQuoteLoading } = useRealtimeQuote(
    meta.reportType === 'market_review' ? null : meta.stockCode
  );

  // 价格优先级：Kronos同步价（最新） > 实时轮询价 > 历史分析快照价
  const displayPrice = overridePrice ?? liveQuote?.price ?? meta.currentPrice;
  const displayChangePct = overrideChangePct ?? liveQuote?.changePct ?? meta.changePct;
  const computedFourPriceDecision = useMemo(
    () => fourPricePrediction
      ? buildFourPriceDecision({
        prediction: fourPricePrediction,
        forecast: kronosForecast,
        summary,
        strategy,
        currentPrice: displayPrice,
      })
      : null,
    [displayPrice, fourPricePrediction, kronosForecast, strategy, summary],
  );
  // 报告页传入统一对象时优先用它：概览头与下沉的四价卡必须同一口径
  const fourPriceDecision = resolvedFourPriceDecision ?? computedFourPriceDecision;
  const hasFourPriceDecision = Boolean(fourPriceDecision?.available);
  // -------------------------

  const marketPhaseLabel = getMarketPhaseSummaryLabel(meta.marketPhaseSummary, reportLanguage);
  const getPriceChangeStyle = (changePct: number | undefined): React.CSSProperties | undefined => {
    if (changePct === undefined || changePct === null) {
      return undefined;
    }

    if (changePct > 0) {
      return { color: 'var(--home-price-up)' };
    }

    if (changePct < 0) {
      return { color: 'var(--home-price-down)' };
    }

    return undefined;
  };

  const formatChangePct = (changePct: number | undefined): string => {
    if (changePct === undefined || changePct === null) return '--';
    const sign = changePct > 0 ? '+' : '';
    return `${sign}${changePct.toFixed(2)}%`;
  };

  // 市场情绪属于原报告研判快照，始终保留报告原始口径；四价决策只覆盖动作/点位等
  // 预测相关信息，不能反向改写“市场情绪”这一栏。
  const sentimentScore = summary.sentimentScore;
  const sentimentDisplayLabel =
    summary.sentimentLabel || getSentimentLabel(summary.sentimentScore, reportLanguage);
  const actionCardClass = hasFourPriceDecision
    ? getActionCardClass(fourPriceDecision?.actionLabel, fourPriceDecision?.actionReason)
    : getActionCardClass(summary.action, summary.operationAdvice);
  const actionDisplay = hasFourPriceDecision
    ? fourPriceDecision?.actionLabel || '--'
    : summary.actionLabel || summary.action?.toUpperCase() || '--';
  const actionDescription = hasFourPriceDecision
    ? fourPriceDecision?.actionReason || text.noAdvice
    : summary.operationAdvice || text.noAdvice;
  const trendDescription = hasFourPriceDecision
    ? fourPriceDecision?.trendLabel || text.noPrediction
    : summary.trendPrediction || text.noPrediction;
  const trendDetail = hasFourPriceDecision
    ? fourPriceDecision?.directionLabel || '--'
    : summary.trendPrediction || text.noPrediction;
  const trendIsUp = hasFourPriceDecision
    ? fourPriceDecision?.direction === 'bullish'
    : /上涨|看多|bullish|上行|反弹|上升/i.test(summary.trendPrediction ?? '');
  const trendIsDown = hasFourPriceDecision
    ? fourPriceDecision?.direction === 'bearish'
    : /下跌|看空|bearish|下行|回调|下降/i.test(summary.trendPrediction ?? '');
  const effectiveDataDate = hasFourPriceDecision && fourPriceDecision?.asOfDate
    ? fourPriceDecision.asOfDate
    : meta.marketPhaseSummary?.effectiveDailyBarDate
    || meta.marketPhaseSummary?.sessionDate
    || '--';
  const expectedMovePct = hasFourPriceDecision
    ? fourPriceDecision?.actionClosePct ?? null
    : kronosForecast?.nextDayChangePct ?? null;
  const modelProbability = hasFourPriceDecision
    ? fourPriceDecision?.probUp ?? null
    : kronosForecast?.nextDayProbUp ?? null;
  const modelConfidence = hasFourPriceDecision
    ? fourPriceDecision?.confidence ?? null
    : kronosForecast?.nextDayConfidence ?? null;
  const liveCoreInsight = React.useMemo(() => {
    if (displayPrice == null) return null;
    const changeText = displayChangePct == null
      ? '--'
      : `${displayChangePct > 0 ? '+' : ''}${displayChangePct.toFixed(2)}%`;
    const parts = [
      `实时 ${displayPrice.toFixed(2)}（${changeText}）`,
      `当前判定${summary.trendPrediction || text.noPrediction}`,
      `建议${summary.actionLabel || summary.operationAdvice || text.noAdvice}`,
    ];
    if (
      kronosForecast?.nextDayClose != null
      && Number.isFinite(kronosForecast.nextDayClose)
    ) {
      const nextChange = kronosForecast.nextDayChangePct;
      // 原此处附带「上涨概率 X%」已下线：1 日回测显示 next_day_prob_up 与实际上涨几乎零相关（r≈-0.02）
      parts.push(
        `Kronos 预测下一交易日收 ${kronosForecast.nextDayClose.toFixed(2)}`
        + (nextChange != null
          ? `（${nextChange > 0 ? '+' : ''}${nextChange.toFixed(2)}%）`
          : ''),
      );
    }
    if (strategy?.stopLoss || strategy?.takeProfit) {
      parts.push(
        `防守 ${strategy.stopLoss || '--'}，目标 ${strategy.takeProfit || '--'}`,
      );
    }
    return `${parts.join('；')}。`;
  }, [
    displayPrice,
    displayChangePct,
    kronosForecast,
    strategy,
    summary.actionLabel,
    summary.operationAdvice,
    summary.trendPrediction,
    text.noAdvice,
    text.noPrediction,
  ]);
  const coreInsight = hasFourPriceDecision
    ? fourPriceDecision?.thesis || text.noAnalysisSummary
    : liveCoreInsight || summary.analysisSummary || text.noAnalysisSummary;

  // 分类 / 竞价 / 入监控 / 多维度问股 / 时间等元信息已迁到中控台页眉的 ReportMetaChips，
  // 本组件不再自行拉取这几份数据，避免同一组接口被请求两次。

  return (
    <div className="space-y-2">
      {/* bare 模式：宿主已是「甲乙分析 · K线」模块卡，这里不再套一层渐变边框（避免卡中卡） */}
      <div className={bare ? 'home-report-hero px-2.5 py-2' : 'gradient-border-card home-report-hero'}>
        <div className={bare ? 'min-w-0' : 'gradient-border-card-inner p-4'}>
        <div className="min-w-0">
            {/* 标题一行：名称 → 代码 → 价格/涨跌（原「代码」在第二行，竖着占一行） */}
            <div className="flex min-w-0 flex-wrap items-baseline gap-x-2.5 gap-y-1">
              <h2 className="min-w-0 shrink truncate text-[19px] font-bold leading-tight text-foreground">
                {meta.stockName || meta.stockCode}
              </h2>
              <span className="home-accent-chip shrink-0 px-1.5 py-0.5 font-mono text-caption">
                {meta.stockCode}
              </span>
              {displayPrice != null && (
                <div className="flex shrink-0 items-center gap-2 transition-opacity duration-300">
                  <div className="flex items-baseline gap-1.5">
                    <span className="text-lg font-bold font-mono animate-count-up" style={getPriceChangeStyle(displayChangePct)}>
                      {displayPrice.toFixed(2)}
                    </span>
                    <span className="text-sm font-semibold font-mono" style={getPriceChangeStyle(displayChangePct)}>
                      {formatChangePct(displayChangePct)}
                    </span>
                  </div>
                  <PriceSparkline currentPrice={displayPrice} changePct={displayChangePct} />
                  {/* 只刷新盘价：元信息 chips 已上提到中控台页眉 */}
                  {meta.reportType !== 'market_review' ? (
                    <Tooltip content={uiText('auto.components.1933')}>
                      <button
                        onClick={() => refreshQuote()}
                        disabled={isQuoteLoading}
                        className="group/refresh rounded-md p-0.5 text-muted-text transition-colors hover:bg-background/80 hover:text-foreground"
                        aria-label={uiText('auto.components.1933')}
                      >
                        <RefreshCw className={`h-3.5 w-3.5 ${isQuoteLoading ? 'animate-spin text-primary' : 'group-hover/refresh:text-primary'}`} />
                      </button>
                    </Tooltip>
                  ) : null}
                </div>
              )}
            </div>
            {/* 元信息 chips（市场阶段 / 分类 / 竞价 / 入监控 / 多维度问股 / 时间）已上提到中控台页眉，
                这里只保留名称、代码、价格与刷新盘价。 */}

        </div>

        <div className="home-divider mt-1.5 divide-y divide-border/35 overflow-hidden rounded-md border border-border/40 bg-background/20">
          <div className="grid grid-cols-[64px_minmax(0,1fr)] items-start gap-2 px-2.5 py-1.5">
            <div className="flex items-center gap-1 pt-0.5 text-[9px] font-bold text-secondary-text">
              <Gauge className="h-3 w-3 text-primary" />
              {text.marketSentiment}
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                <span className="font-mono text-lg font-extrabold leading-none text-foreground">{sentimentScore ?? '--'}</span>
                <span className="text-xs font-semibold text-primary">{sentimentDisplayLabel}</span>
                {marketPhaseLabel ? (
                  <span className="rounded bg-background/55 px-1.5 py-0.5 text-[9px] text-muted-text">
                    {marketPhaseLabel.replace(/^市场阶段[：:]\s*/, '')}
                  </span>
                ) : null}
                <span className="rounded bg-background/55 px-1.5 py-0.5 text-[9px] text-muted-text">
                  {uiText('auto.components.1934')} <span className="font-mono">{effectiveDataDate}</span>
                </span>
              </div>
              <div className="mt-1 h-1 overflow-hidden rounded-full bg-border/45">
                <div
                  className="h-full rounded-full bg-gradient-to-r from-primary/50 to-primary"
                  style={{ width: `${Math.max(0, Math.min(100, sentimentScore ?? 0))}%` }}
                />
              </div>
            </div>
          </div>

          <div className={`grid grid-cols-[64px_minmax(0,1fr)] items-start gap-2 px-2.5 py-1.5 ${actionCardClass}`}>
            <div className="flex items-center gap-1 pt-0.5 text-[9px] font-bold text-secondary-text">
              <Target className="h-3 w-3 text-success" />
              {text.actionAdvice}
            </div>
            <div className="min-w-0">
              <div className="flex items-start justify-between gap-2">
                <p className="line-clamp-2 min-w-0 flex-1 text-[11px] leading-4 text-foreground/90">
                  {actionDescription}
                </p>
                <span className="shrink-0 rounded border border-border/40 bg-background/60 px-2 py-0.5 text-xs font-bold text-foreground">
                  {actionDisplay}
                </span>
              </div>
              <div className="mt-1 flex flex-wrap gap-1 text-[9px]">
                {hasFourPriceDecision && fourPriceDecision?.entryLow !== null ? (
                  <span className="rounded border border-success/20 bg-success/5 px-1.5 py-0.5 text-success">
                    {fourPriceDecision?.entryLabel} <span className="font-mono">{fourPriceDecision?.entryLow?.toFixed(2)}~{fourPriceDecision?.entryHigh?.toFixed(2)}</span>
                  </span>
                ) : strategy?.idealBuy ? (
                  <span className="rounded border border-success/20 bg-success/5 px-1.5 py-0.5 text-success">
                    {text.idealBuy} <span className="font-mono">{strategy.idealBuy}</span>
                  </span>
                ) : null}
                {hasFourPriceDecision && fourPriceDecision?.stopLoss !== null ? (
                  <span className="rounded border border-danger/20 bg-danger/5 px-1.5 py-0.5 text-danger">
                    {uiText('auto.components.1535')} <span className="font-mono">{fourPriceDecision?.stopLoss?.toFixed(2)}</span>
                  </span>
                ) : strategy?.stopLoss ? (
                  <span className="rounded border border-danger/20 bg-danger/5 px-1.5 py-0.5 text-danger">
                    {text.stopLoss} <span className="font-mono">{strategy.stopLoss}</span>
                  </span>
                ) : null}
                {hasFourPriceDecision && fourPriceDecision?.targetPrice !== null ? (
                  <span className="rounded border border-warning/20 bg-warning/5 px-1.5 py-0.5 text-warning">
                    {fourPriceDecision?.direction === 'bearish' ? uiText('auto.components.632') : uiText('auto.components.17')} <span className="font-mono">{fourPriceDecision?.targetPrice?.toFixed(2)}</span>
                  </span>
                ) : strategy?.takeProfit ? (
                  <span className="rounded border border-warning/20 bg-warning/5 px-1.5 py-0.5 text-warning">
                    {text.takeProfit} <span className="font-mono">{strategy.takeProfit}</span>
                  </span>
                ) : null}
              </div>
            </div>
          </div>

          <div className="grid grid-cols-[64px_minmax(0,1fr)] items-start gap-2 px-2.5 py-1.5">
            <div className="flex items-center gap-1 pt-0.5 text-[9px] font-bold text-secondary-text">
              {trendIsUp
                ? <ArrowUpRight className="h-3 w-3 text-danger" />
                : trendIsDown
                  ? <ArrowDownRight className="h-3 w-3 text-success" />
                  : <TrendingUp className="h-3 w-3 text-warning" />}
              {text.trendPrediction}
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-xs font-semibold text-foreground/95">{trendDescription}</span>
                <span className="rounded bg-background/55 px-1.5 py-0.5 text-[9px] text-muted-text" data-tooltip={trendDetail}>
                  {trendDetail}
                </span>
              </div>
              <div className="mt-1 flex flex-wrap gap-1 text-[9px] text-muted-text">
                {modelProbability != null ? (
                  <span className="rounded bg-background/55 px-1.5 py-0.5">
                    {uiText('auto.components.556')} <span className="font-mono text-foreground">{modelProbability.toFixed(1)}%</span>
                  </span>
                ) : null}
                {expectedMovePct != null ? (
                  <span className="rounded bg-background/55 px-1.5 py-0.5">
                    {text.expectedMove} <span className={`font-mono font-semibold ${expectedMovePct >= 0 ? 'text-danger' : 'text-success'}`}>
                      {expectedMovePct > 0 ? '+' : ''}{expectedMovePct.toFixed(2)}%
                    </span>
                  </span>
                ) : null}
                {modelConfidence != null ? (
                  <span className="rounded bg-background/55 px-1.5 py-0.5">
                    {text.confidence} <span className="font-mono text-foreground">{modelConfidence.toFixed(0)}%</span>
                  </span>
                ) : null}
              </div>
            </div>
          </div>
        </div>

        {/* 核心洞察 + 右侧插槽（当前是预测面板的「长线方向」）：左右合并，少占一行。
            右栏更高时（由预测面板实测决定）核心洞察只保留一行标题 + 展开按钮，
            避免整块空位；收起后仍可点「展开」恢复，手动选择优先于自动判断。 */}
        <div
          data-testid="report-insight-layout"
          data-core-insight={coreInsightHidden ? 'hidden' : 'shown'}
          className={`home-divider mt-2 grid gap-2 border-t pt-2 ${insightAside ? 'md:grid-cols-[minmax(0,7fr)_minmax(0,3fr)]' : ''}`}
        >
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="label-uppercase">{text.keyInsights}</span>
              {!coreInsightHidden && (hasFourPriceDecision || liveCoreInsight) ? (
                <span className="rounded border border-primary/25 bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary">
                  {uiText('auto.components.1935')}
                </span>
              ) : null}
              {!coreInsightHidden ? (
                <span className="rounded border border-border/50 bg-background/50 px-1.5 py-0.5 text-[10px] font-normal text-muted-text">
                  {liveQuote?.updatedAt ? `${formatDateTime(liveQuote.updatedAt)} 行情` : `${formatDateTime(meta.createdAt)} 快照`}
                </span>
              ) : null}
              <button
                type="button"
                onClick={toggleCoreInsight}
                aria-expanded={!coreInsightHidden}
                aria-label={coreInsightHidden ? uiText('auto.components.2579') : uiText('auto.components.2580')}
                className="ml-auto inline-flex shrink-0 items-center gap-0.5 rounded border border-border/50 bg-background/50 px-1.5 py-0.5 text-[10px] text-muted-text transition-colors hover:border-primary/40 hover:text-foreground"
              >
                {coreInsightHidden ? <ChevronDown className="h-3 w-3" /> : <ChevronUp className="h-3 w-3" />}
                {coreInsightHidden ? uiText('auto.components.1936') : uiText('auto.components.102')}
              </button>
            </div>
            {!coreInsightHidden ? (
              <>
                <p className="mt-1.5 max-w-[86ch] whitespace-pre-wrap text-left text-[12px] leading-5 text-foreground">
                  {coreInsight}
                </p>
                {liveCoreInsight && !hasFourPriceDecision ? (
                  <p className="mt-1 line-clamp-2 max-w-[86ch] text-[10px] leading-4 text-muted-text">
                    <span className="mr-1 font-semibold text-secondary-text">{uiText('auto.components.1937')}</span>
                    {summary.analysisSummary || text.noAnalysisSummary}
                  </p>
                ) : null}
              </>
            ) : null}
          </div>
          {insightAside ? <div className="min-w-0">{insightAside}</div> : null}
        </div>
        </div>
      </div>

      {/* 「四价预测 · 甲乙K线分析」卡已下沉到报告页的预测台账之后（单一口径渲染）； */}
      {/* 这里只在拿不到四价决策时给出 StockOutlookPanel 兜底，避免两张卡上下重复。 */}
      {!heroOnly && !fourPriceDecision?.available ? (
        <React.Suspense
          fallback={(
            <div className="min-h-[180px] animate-pulse rounded-lg border border-border/40 bg-background/20" />
          )}
        >
          <StockOutlookPanel
            stockCode={meta.stockCode}
            summary={summary}
            strategy={strategy}
            details={details}
            kronosForecast={kronosForecast}
            currentPrice={displayPrice}
            changePct={displayChangePct}
          />
        </React.Suspense>
      ) : null}

      {!heroOnly && Boolean(details?.rawResult?.risk_controls || details?.rawResult?.riskControls) && Object.keys(details!.rawResult!.risk_controls || details!.rawResult!.riskControls || {}).length > 0 && (
        <Card
          variant="glass"
          padding="sm"
          hoverable
          className="home-panel-card home-insight-card group transition-shadow duration-300 hover:shadow-[0_0_20px_rgba(var(--danger-rgb),0.2)]"
          style={{ ['--home-insight-tone' as string]: 'var(--home-strategy-stop)' }}
        >
          <div className="flex items-start gap-3">
            <div className="home-insight-icon flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg bg-danger/10">
              <svg className="h-4 w-4 text-danger" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
              </svg>
            </div>
            <div className="flex-1 space-y-1.5">
              <h4 className="home-insight-title text-caption font-medium uppercase tracking-[0.16em]">{uiText('auto.components.1938')}</h4>
              <div className="home-insight-body mt-2 grid grid-cols-1 gap-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
                {Object.entries((details!.rawResult!.risk_controls || details!.rawResult!.riskControls) as Record<string, string>).map(([key, value]) => (
                  <div key={key} className="flex items-center gap-2">
                    <span className="text-xs uppercase text-muted-text">{key}:</span>
                    <span className="font-mono font-medium text-foreground">{value}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </Card>
      )}
    </div>
  );
};
