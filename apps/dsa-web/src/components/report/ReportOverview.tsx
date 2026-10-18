import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import type {
  ForecastSummary,
  ReportDetails as ReportDetailsType,
  ReportMeta,
  ReportStrategy,
  ReportSummary as ReportSummaryType,
} from '../../types/analysis';
import { getSentimentLabel } from '../../types/analysis';
import { Badge, Card, Tooltip } from '../common';
import { formatDateTime } from '../../utils/format';
import { getMarketPhaseSummaryLabel, getPartialBarLabel } from '../../utils/marketPhase';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';
import { MULTI_DIMENSION_ASK_FLAG } from '../../utils/askStockPrompt';
import { resolveStockCategoryTag } from '../../utils/stockCategoryHelper';
import { stockCategoryApi } from '../../api/stockCategory';
import { callAuctionApi } from '../../api/callAuction';
import type { CallAuctionEvaluation } from '../../types/callAuction';
import type { StockCategoryItem, StockCategoryTag as StockCategoryTagType } from '../../types/stockCategory';
import type { JiayiPrediction } from '../../api/jiayiScore';
import { StockCategoryTag } from '../category/StockCategoryTag';
import { CallAuctionBadge } from '../auction/CallAuctionBadge';
import { useRealtimeQuote } from '../../hooks';
import { useT0Store } from '../../stores/t0Store';
import { buildFourPriceDecision } from '../../utils/fourPriceDecision';
import { FourPriceDecisionConsole } from './FourPriceDecisionConsole';
import {
  ArrowDownRight,
  ArrowUpRight,
  Gauge,
  RefreshCw,
  Sparkles,
  Target,
  TrendingUp,
} from 'lucide-react';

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
}) => {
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
  const fourPriceDecision = useMemo(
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
  const hasFourPriceDecision = Boolean(fourPriceDecision?.available);
  // -------------------------

  const marketPhaseLabel = getMarketPhaseSummaryLabel(meta.marketPhaseSummary, reportLanguage);
  const partialBarLabel = meta.marketPhaseSummary?.isPartialBar === true
    ? getPartialBarLabel(reportLanguage)
    : null;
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

  const sentimentScore = hasFourPriceDecision
    ? fourPriceDecision?.sentimentScore ?? summary.sentimentScore
    : summary.sentimentScore;
  const sentimentDisplayLabel = hasFourPriceDecision
    ? fourPriceDecision?.sentimentLabel || '待模型'
    : summary.sentimentLabel || getSentimentLabel(summary.sentimentScore, reportLanguage);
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

  const navigate = useNavigate();
  const { isT0, toggleT0 } = useT0Store();
  const isTracked = isT0(meta.stockCode);

  // ── 分类标签 + 早盘集合竞价形态：与「历史趋势」抽屉同一套取数口径 ──
  // 把这两项提到控制台标题区，免去「先展开历史趋势才能看到分类/竞价」的多步操作。
  const isMarketReviewReport = meta.reportType === 'market_review' || meta.stockCode === 'MARKET';
  const [categoryTag, setCategoryTag] = useState<StockCategoryTagType | null>(null);
  const [categoryOptions, setCategoryOptions] = useState<StockCategoryItem[]>([]);
  const [auctionEval, setAuctionEval] = useState<CallAuctionEvaluation | null>(null);

  useEffect(() => {
    if (isMarketReviewReport || !meta.stockCode) {
      setCategoryTag(null);
      setAuctionEval(null);
      return;
    }
    let cancelled = false;
    stockCategoryApi.getCategories(true).then((cats) => {
      if (!cancelled && Array.isArray(cats)) setCategoryOptions(cats);
    }).catch(() => {});
    stockCategoryApi.getBatchTags([meta.stockCode]).then((tags) => {
      if (!cancelled && tags?.[meta.stockCode]) setCategoryTag(tags[meta.stockCode]);
    }).catch(() => {});
    callAuctionApi.getEvaluation(meta.stockCode).then((res) => {
      if (!cancelled && res) setAuctionEval(res);
    }).catch(() => {});
    return () => { cancelled = true; };
  }, [isMarketReviewReport, meta.stockCode]);

  // 报告元数据里的行业（部分报告类型带），用于分类兜底判归属
  const reportIndustry = (meta as unknown as Record<string, unknown>)?.industry;

  const resolvedCategoryTag = useMemo(
    () => resolveStockCategoryTag({
      stockCode: meta.stockCode,
      stockName: meta.stockName,
      industry: typeof reportIndustry === 'string' ? reportIndustry : undefined,
      categoryTag,
      categories: categoryOptions,
    }),
    [meta.stockCode, meta.stockName, reportIndustry, categoryTag, categoryOptions],
  );

  /** 一键多维度问股：跳转问股页并自动发送四维分析指令 */
  const handleMultiDimensionAsk = () => {
    if (!meta.stockCode) return;
    const params = new URLSearchParams({
      stock: meta.stockCode,
      auto: MULTI_DIMENSION_ASK_FLAG,
    });
    if (meta.stockName) params.set('name', meta.stockName);
    navigate(`/chat?${params.toString()}`);
  };

  return (
    <div className="space-y-2">
      <Card variant="gradient" padding="sm" className="home-report-hero">
        <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
              <h2 className="text-[26px] font-bold leading-tight text-foreground">
                {meta.stockName || meta.stockCode}
              </h2>
              {displayPrice != null && (
                <div className="flex items-center gap-2 transition-opacity duration-300">
                  <div className="flex items-baseline gap-1.5">
                    <span className="text-xl font-bold font-mono animate-count-up" style={getPriceChangeStyle(displayChangePct)}>
                      {displayPrice.toFixed(2)}
                    </span>
                    <span className="text-sm font-semibold font-mono" style={getPriceChangeStyle(displayChangePct)}>
                      {formatChangePct(displayChangePct)}
                    </span>
                  </div>
                  <PriceSparkline currentPrice={displayPrice} changePct={displayChangePct} />
                </div>
              )}
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
              <span className="home-accent-chip px-2 py-0.5 font-mono text-caption">
                {meta.stockCode}
              </span>
              {marketPhaseLabel ? (
                <Badge variant="info" className="shrink-0 gap-1 shadow-none text-[10px]" aria-label={marketPhaseLabel}>
                  {marketPhaseLabel}
                </Badge>
              ) : null}
              {/* 分类 + 竞价：原先只在「历史趋势」抽屉里，现提到标题区（窄屏自动换行） */}
              {!isMarketReviewReport && resolvedCategoryTag ? (
                <StockCategoryTag
                  tag={resolvedCategoryTag}
                  stockCode={meta.stockCode}
                  stockName={meta.stockName}
                  editable={false}
                  size="xs"
                  className="shrink-0"
                />
              ) : null}
              {!isMarketReviewReport && auctionEval ? (
                <CallAuctionBadge
                  evaluation={auctionEval}
                  stockCode={meta.stockCode}
                  size="xs"
                  className="shrink-0"
                />
              ) : null}
              {partialBarLabel ? (
                <Badge variant="warning" className="shrink-0 shadow-none text-[10px]" aria-label={partialBarLabel}>
                  {partialBarLabel}
                </Badge>
              ) : null}
              <button
                onClick={() => toggleT0(meta.stockCode)}
                className={`shrink-0 rounded-md border px-2 py-0.5 text-[10px] font-medium transition-colors ${
                  isTracked
                    ? 'border-warning/40 bg-warning/10 text-warning hover:bg-warning/15'
                    : 'border-border/60 bg-card/80 text-muted-text hover:border-warning/30 hover:text-foreground'
                }`}
                aria-pressed={isTracked}
                aria-label={isTracked ? '已加入监控' : '加入监控'}
              >
                {isTracked ? '已监控' : '+ 入监控'}
              </button>
              {meta.reportType !== 'market_review' ? (
                <button
                  onClick={handleMultiDimensionAsk}
                  className="shrink-0 inline-flex items-center gap-1 rounded-md border border-primary/40 bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary transition-colors hover:bg-primary/20"
                  aria-label="一键多维度问股"
                >
                  <Sparkles className="h-3 w-3" />
                  一键多维度问股
                </button>
              ) : null}
              <span className="flex items-center gap-1 text-[10px] text-muted-text">
                {liveQuote?.updatedAt ? formatDateTime(liveQuote.updatedAt) : formatDateTime(meta.createdAt)}
                {liveQuote?.updatedAt ? (
                  <span className="relative inline-flex h-1.5 w-1.5">
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-success opacity-75" />
                    <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-success" />
                  </span>
                ) : null}
                {meta.reportType !== 'market_review' ? (
                  // 原生 title 已迁移为 Tooltip（悬停提示保留）；ml-0.5 上提到触发元素，
                  // 因为包裹后由 Tooltip 的 span 参与父级 flex 排布。
                  <Tooltip content="刷新实时盘价" className="ml-0.5">
                    <button
                      onClick={() => refreshQuote()}
                      disabled={isQuoteLoading}
                      className="group/refresh rounded-md p-0.5 text-muted-text transition-colors hover:bg-background/80 hover:text-foreground"
                      aria-label="刷新实时盘价"
                    >
                      <RefreshCw className={`h-3.5 w-3.5 ${isQuoteLoading ? 'animate-spin text-primary' : 'group-hover/refresh:text-primary'}`} />
                    </button>
                  </Tooltip>
                ) : null}
              </span>
            </div>
        </div>

        <div className="home-divider mt-2 grid overflow-hidden rounded-lg border border-border/40 bg-background/20 md:grid-cols-3">
          <div className="min-w-0 border-b border-border/35 px-2.5 py-2 md:border-b-0 md:border-r">
            <div className="flex items-center gap-1.5 text-[10px] font-semibold text-secondary-text">
              <Gauge className="h-3.5 w-3.5 text-primary" />
              {text.marketSentiment}
            </div>
            <div className="mt-1 flex items-end gap-2">
              <span className="font-mono text-xl font-bold leading-none text-foreground">{sentimentScore ?? '--'}</span>
              <span className="pb-0.5 text-xs font-semibold text-primary">{sentimentDisplayLabel}</span>
            </div>
            <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-border/45">
              <div
                className="h-full rounded-full bg-gradient-to-r from-primary/50 to-primary"
                style={{ width: `${Math.max(0, Math.min(100, sentimentScore ?? 0))}%` }}
              />
            </div>
            <div className="mt-1.5 flex flex-wrap gap-x-2 gap-y-0.5 text-[10px] text-muted-text">
              {marketPhaseLabel ? <span>{text.sessionStatus}: {marketPhaseLabel.replace(/^市场阶段[：:]\s*/, '')}</span> : null}
              <span>{text.dataDate}: <span className="font-mono">{effectiveDataDate}</span></span>
            </div>
          </div>

          <div className={`min-w-0 border-b border-border/35 px-2.5 py-2 md:border-b-0 md:border-r ${actionCardClass}`}>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-[10px] font-semibold text-secondary-text">
                <Target className="h-3.5 w-3.5 text-success" />
                {text.actionAdvice}
              </div>
              <span className="rounded bg-background/60 px-1.5 py-0.5 font-mono text-[10px] font-bold text-foreground">
                {actionDisplay}
              </span>
            </div>
            <p className="mt-1 line-clamp-2 min-h-[32px] text-[11px] leading-4 text-foreground/90">
              {actionDescription}
            </p>
            <div className="mt-1 flex flex-wrap gap-1 text-[10px]">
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
                  防守 <span className="font-mono">{fourPriceDecision?.stopLoss?.toFixed(2)}</span>
                </span>
              ) : strategy?.stopLoss ? (
                <span className="rounded border border-danger/20 bg-danger/5 px-1.5 py-0.5 text-danger">
                  {text.stopLoss} <span className="font-mono">{strategy.stopLoss}</span>
                </span>
              ) : null}
              {hasFourPriceDecision && fourPriceDecision?.targetPrice !== null ? (
                <span className="rounded border border-warning/20 bg-warning/5 px-1.5 py-0.5 text-warning">
                  {fourPriceDecision?.direction === 'bearish' ? '压力' : '目标'} <span className="font-mono">{fourPriceDecision?.targetPrice?.toFixed(2)}</span>
                </span>
              ) : strategy?.takeProfit ? (
                <span className="rounded border border-warning/20 bg-warning/5 px-1.5 py-0.5 text-warning">
                  {text.takeProfit} <span className="font-mono">{strategy.takeProfit}</span>
                </span>
              ) : null}
            </div>
          </div>

          <div className="min-w-0 px-2.5 py-2">
            <div className="flex items-center gap-1.5 text-[10px] font-semibold text-secondary-text">
              {trendIsUp
                ? <ArrowUpRight className="h-3.5 w-3.5 text-danger" />
                : trendIsDown
                  ? <ArrowDownRight className="h-3.5 w-3.5 text-success" />
                  : <TrendingUp className="h-3.5 w-3.5 text-warning" />}
              {text.trendPrediction}
            </div>
            <p className="mt-1 line-clamp-2 min-h-[32px] text-[11px] leading-4 text-foreground/90">
              {trendDescription}
            </p>
            <div className="mt-1 flex flex-wrap gap-x-2.5 gap-y-0.5 text-[10px] text-muted-text">
              <span title={trendDetail} className="truncate">{trendDetail}</span>
              {modelProbability != null ? (
                <span>概率 <span className="font-mono text-foreground">{modelProbability.toFixed(1)}%</span></span>
              ) : null}
              {expectedMovePct != null ? (
                <span>{text.expectedMove} <span className={`font-mono font-semibold ${expectedMovePct >= 0 ? 'text-danger' : 'text-success'}`}>
                  {expectedMovePct > 0 ? '+' : ''}{expectedMovePct.toFixed(2)}%
                </span></span>
              ) : null}
              {modelConfidence != null ? (
                <span>{text.confidence} <span className="font-mono text-foreground">{modelConfidence.toFixed(0)}%</span></span>
              ) : null}
            </div>
          </div>
        </div>

        <div className="home-divider mt-2 border-t pt-2">
          <div className="flex items-center gap-2">
            <span className="label-uppercase">{text.keyInsights}</span>
            {hasFourPriceDecision || liveCoreInsight ? (
              <span className="rounded border border-primary/25 bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary">
                实时研判
              </span>
            ) : null}
            <span className="rounded border border-border/50 bg-background/50 px-1.5 py-0.5 text-[10px] font-normal text-muted-text">
              {liveQuote?.updatedAt ? `${formatDateTime(liveQuote.updatedAt)} 行情` : `${formatDateTime(meta.createdAt)} 快照`}
            </span>
          </div>
          <p className="mt-1.5 max-w-[86ch] whitespace-pre-wrap text-left text-[12px] leading-5 text-foreground">
            {coreInsight}
          </p>
          {liveCoreInsight && !hasFourPriceDecision ? (
            <p className="mt-1 line-clamp-2 max-w-[86ch] text-[10px] leading-4 text-muted-text">
              <span className="mr-1 font-semibold text-secondary-text">快照研判</span>
              {summary.analysisSummary || text.noAnalysisSummary}
            </p>
          ) : null}
        </div>
      </Card>

      {fourPriceDecision?.available ? (
        <FourPriceDecisionConsole decision={fourPriceDecision} />
      ) : (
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
            industryName={typeof reportIndustry === 'string' ? reportIndustry : undefined}
          />
        </React.Suspense>
      )}

      {Boolean(details?.rawResult?.risk_controls || details?.rawResult?.riskControls) && Object.keys(details!.rawResult!.risk_controls || details!.rawResult!.riskControls || {}).length > 0 && (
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
              <h4 className="home-insight-title text-caption font-medium uppercase tracking-[0.16em]">风控约束</h4>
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
