import React, { useMemo } from 'react';
import type {
  ReportDetails as ReportDetailsType,
  ReportMeta,
  ReportSummary as ReportSummaryType,
} from '../../types/analysis';
import { Badge, Button, Card, ScoreGauge } from '../common';
import { formatDateTime } from '../../utils/format';
import { getMarketPhaseSummaryLabel, getPartialBarLabel } from '../../utils/marketPhase';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { useRealtimeQuote } from '../../hooks';
import { RefreshCw } from 'lucide-react';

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
  details?: ReportDetailsType;
  isHistory?: boolean;
  watchlist?: {
    isInWatchlist: (code: string) => boolean;
    onToggle: (code: string) => void;
    isActioning: boolean;
    actionMessage: string | null;
  };
  /**
   * Kronos 预测 / 实时行情同步过来的最新价格，优先级高于实时轮询和历史快照。
   */
  overridePrice?: number;
  overrideChangePct?: number;
}


/**
 * 报告概览区组件 - 终端风格
 */
export const ReportOverview: React.FC<ReportOverviewProps> = ({
  meta,
  summary,
  details,
  watchlist,
  overridePrice,
  overrideChangePct,
}) => {
  const { t } = useUiLanguage();
  const reportLanguage = normalizeReportLanguage(meta.reportLanguage);
  const text = getReportText(reportLanguage);
  
  // ---- 实时行情轮询机制 ----
  const { quote: liveQuote, refresh: refreshQuote, isLoading: isQuoteLoading } = useRealtimeQuote(
    meta.reportType === 'market_review' ? null : meta.stockCode
  );

  // 价格优先级：Kronos同步价（最新） > 实时轮询价 > 历史分析快照价
  const displayPrice = overridePrice ?? liveQuote?.price ?? meta.currentPrice;
  const displayChangePct = overrideChangePct ?? liveQuote?.changePct ?? meta.changePct;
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


  return (
    <div className="space-y-5">
      {/*
        响应式布局重组：
        · 移动端单列 DOM 顺序：①股票头部 → ②右侧卡片（横排并列）→ ③操作卡片 → ④关联板块
          — 右侧卡片紧跟股票头部，无需滚动到底部即可看到自选和市场情绪
        · 桌面端（lg+）显式网格定位：
          — ①③④ 占 col 1-2，分别置于 row 1 / row 2 / row 3
          — ② 固定在 col 3，row-span-3 跨越所有行，垂直堆叠
      */}
      <div className="flex flex-col gap-5 lg:grid lg:grid-cols-3 lg:items-start">

        {/* ① 股票头部 — desktop: col 1-2 / row 1 */}
        <div className="lg:col-span-2 lg:col-start-1 lg:row-start-1">
          <Card variant="gradient" padding="md" className="home-report-hero">
            <div className="flex items-start justify-between mb-5">
              <div className="flex-1">
                <div className="flex items-center gap-3">
                  <h2 className="text-[28px] font-bold leading-tight text-foreground">
                    {meta.stockName || meta.stockCode}
                  </h2>
                  {/* 价格、涨跌幅及迷你 Sparkline */}
                  {displayPrice != null && (
                    <div className="flex items-center gap-2.5 transition-opacity duration-300">
                      <div className="flex items-baseline gap-1.5">
                        <span className="text-xl font-bold font-mono animate-count-up" style={getPriceChangeStyle(displayChangePct)}>
                          {displayPrice.toFixed(2)}
                        </span>
                        <span className="text-sm font-semibold font-mono" style={getPriceChangeStyle(displayChangePct)}>
                          {formatChangePct(displayChangePct)}
                        </span>
                      </div>
                      {/* 迷你价格走势 Sparkline */}
                      <PriceSparkline currentPrice={displayPrice} changePct={displayChangePct} />
                    </div>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2 mt-1.5">
                  <span className="home-accent-chip px-2 py-0.5 font-mono text-xs">
                    {meta.stockCode}
                  </span>
                  {marketPhaseLabel ? (
                    <Badge variant="info" className="shrink-0 gap-1.5 shadow-none" aria-label={marketPhaseLabel}>
                      {marketPhaseLabel}
                    </Badge>
                  ) : null}
                  {partialBarLabel ? (
                    <Badge variant="warning" className="shrink-0 shadow-none" aria-label={partialBarLabel}>
                      {partialBarLabel}
                    </Badge>
                  ) : null}
                  <span className="text-xs text-muted-text flex items-center gap-1">
                    <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 7V3m8 4V3m-9 8h10M5 21h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v12a2 2 0 002 2z" />
                    </svg>
                    {/* 如果有实时的更新时间，则优先展示实时更新时间，否则展示报告创建时间 */}
                    {liveQuote?.updatedAt ? formatDateTime(liveQuote.updatedAt) : formatDateTime(meta.createdAt)}
                    {liveQuote?.updatedAt && (
                      <span className="ml-1 inline-flex h-2 w-2 relative mr-1">
                        <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-success opacity-75"></span>
                        <span className="relative inline-flex rounded-full h-2 w-2 bg-success"></span>
                      </span>
                    )}
                    
                    {meta.reportType !== 'market_review' && (
                      <button
                        onClick={() => refreshQuote()}
                        disabled={isQuoteLoading}
                        className="ml-1 p-1 hover:bg-background/80 rounded-md transition-colors text-muted-text hover:text-foreground flex items-center group/refresh"
                        title="刷新实时盘价"
                        aria-label="刷新实时盘价"
                      >
                        <RefreshCw className={`w-3.5 h-3.5 ${isQuoteLoading ? 'animate-spin text-primary' : 'group-hover/refresh:text-primary transition-colors'}`} />
                      </button>
                    )}
                  </span>
                </div>
              </div>
            </div>

            {/* 关键结论 */}
            <div className="home-divider border-t pt-5">
              <div className="flex items-center gap-2">
                <span className="label-uppercase">{text.keyInsights}</span>
                <span className="text-[10px] text-muted-text font-normal bg-background/50 px-1.5 py-0.5 rounded border border-border/50">
                  {formatDateTime(meta.createdAt)} 快照
                </span>
              </div>
              <p className="mt-2 max-w-[62ch] whitespace-pre-wrap text-left text-[15px] leading-7 text-foreground">
                {summary.analysisSummary || text.noAnalysisSummary}
              </p>
            </div>
          </Card>
        </div>

        {/* ② 右侧卡片（自选 + 市场情绪）
            · 移动端：grid-cols-2 横排，紧跟股票头部之后，无需滚动到底
            · 桌面端（lg+）：flex-col 垂直堆叠，显式固定在 col 3 / row 1，跨越所有行 */}
        <div className="grid grid-cols-2 gap-4 lg:flex lg:flex-col lg:space-y-4 lg:col-start-3 lg:row-start-1 lg:row-span-3">
          {watchlist && meta.reportType !== 'market_review' && (
            <Card variant="glass" padding="sm" className="home-panel-card group hover:-translate-y-1 transition-transform duration-300">
              <div className="text-center space-y-3">
                <span className="label-uppercase">{t('report.watchlist')}</span>
                <div className="text-xs text-muted-text font-mono">{meta.stockCode}</div>
                <Button
                  variant={watchlist.isInWatchlist(meta.stockCode) ? 'danger-subtle' : 'secondary'}
                  size="sm"
                  isLoading={watchlist.isActioning}
                  onClick={() => watchlist.onToggle(meta.stockCode)}
                  className="w-full text-xs"
                >
                  {watchlist.isInWatchlist(meta.stockCode) ? t('report.removeFromWatchlist') : t('report.addToWatchlist')}
                </Button>
                {watchlist.actionMessage && (
                  <p className="text-[11px] text-secondary-text animate-in fade-in">{watchlist.actionMessage}</p>
                )}
              </div>
            </Card>
          )}
          {/* 无自选时 col-span-2 保证仪表盘独占全行（移动端）；有自选时各占一列 */}
          <Card
            variant="glass"
            padding="md"
            className={`home-panel-card home-rail-card group hover:-translate-y-1 transition-transform duration-300 !overflow-visible${
              !watchlist || meta.reportType === 'market_review' ? ' col-span-2' : ''
            }`}
          >
            <div className="text-center">
              <h3 className="mb-4 text-sm font-medium tracking-wide text-foreground">{text.marketSentiment}</h3>
              {/* 移动端用 md 尺寸（140px）适配半宽卡片；桌面端恢复 lg 尺寸（180px） */}
              <span className="lg:hidden">
                <ScoreGauge score={summary.sentimentScore} size="md" language={reportLanguage} />
              </span>
              <span className="hidden lg:block">
                <ScoreGauge score={summary.sentimentScore} size="lg" language={reportLanguage} />
              </span>
            </div>
          </Card>
        </div>

        {/* ③ 操作建议 + 趋势预测 — desktop: col 1-2 / row 2 */}
        <div className="lg:col-span-2 lg:col-start-1 lg:row-start-2">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 items-start">
            {/* 操作建议（语义色彩自动适配） */}
            <Card
              variant="glass"
              padding="sm"
              hoverable
              className={`home-panel-card home-insight-card group hover:shadow-[0_0_20px_rgba(var(--success-rgb),0.2)] transition-shadow duration-300 ${getActionCardClass(
                 
                (summary as any)?.action,
                summary.operationAdvice,
              )}`}
              style={{ ['--home-insight-tone' as string]: 'var(--home-strategy-buy)' }}
            >
              <div className="flex items-start gap-3">
                <div className="home-insight-icon w-8 h-8 rounded-lg bg-success/10 flex items-center justify-center flex-shrink-0">
                  <svg className="w-4 h-4 text-success" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4" />
                  </svg>
                </div>
                <div className="space-y-1.5">
                  <h4 className="home-insight-title text-[11px] font-medium uppercase tracking-[0.16em]">{text.actionAdvice}</h4>
                  <p className="home-insight-body text-sm leading-6">
                    {summary.operationAdvice || text.noAdvice}
                  </p>
                </div>
              </div>
            </Card>

            {/* 趋势预测（方向箭头图标增强） */}
            <Card
              variant="glass"
              padding="sm"
              hoverable
              className="home-panel-card home-insight-card group hover:shadow-[0_0_20px_rgba(var(--warning-rgb),0.2)] transition-shadow duration-300"
              style={{ ['--home-insight-tone' as string]: 'var(--home-strategy-take)' }}
            >
              <div className="flex items-start gap-3">
                <div className="home-insight-icon w-8 h-8 rounded-lg bg-warning/10 flex items-center justify-center flex-shrink-0">
                  {/* 根据趋势预测文字动态显示方向图标 */}
                  {/上涨|看多|bullish|上行|反弹|上升/i.test(summary.trendPrediction ?? '') ? (
                    <svg className="w-4 h-4 text-red-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M5 10l7-7m0 0l7 7m-7-7v18" />
                    </svg>
                  ) : /下跌|看空|bearish|下行|回调|下降/i.test(summary.trendPrediction ?? '') ? (
                    <svg className="w-4 h-4 text-green-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M19 14l-7 7m0 0l-7-7m7 7V3" />
                    </svg>
                  ) : (
                    <svg className="w-4 h-4 text-warning" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M13 7h8m0 0v8m0-8l-8 8-4-4-6 6" />
                    </svg>
                  )}
                </div>
                <div className="space-y-1.5">
                  <h4 className="home-insight-title text-[11px] font-medium uppercase tracking-[0.16em]">{text.trendPrediction}</h4>
                  <p className="home-insight-body text-sm leading-6">
                    {summary.trendPrediction || text.noPrediction}
                  </p>
                </div>
              </div>
            </Card>
            
            {/* 风控约束 */}
            {Boolean(details?.rawResult?.risk_controls || details?.rawResult?.riskControls) && Object.keys(details!.rawResult!.risk_controls || details!.rawResult!.riskControls || {}).length > 0 && (
              <Card
                variant="glass"
                padding="sm"
                hoverable
                className="home-panel-card home-insight-card md:col-span-2 group hover:shadow-[0_0_20px_rgba(var(--danger-rgb),0.2)] transition-shadow duration-300"
                style={{ ['--home-insight-tone' as string]: 'var(--home-strategy-stop)' }}
              >
                <div className="flex items-start gap-3">
                  <div className="home-insight-icon w-8 h-8 rounded-lg bg-danger/10 flex items-center justify-center flex-shrink-0">
                    <svg className="w-4 h-4 text-danger" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                    </svg>
                  </div>
                  <div className="space-y-1.5 flex-1">
                    <h4 className="home-insight-title text-[11px] font-medium uppercase tracking-[0.16em]">风控约束</h4>
                    <div className="home-insight-body text-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 mt-2">
                      {Object.entries((details!.rawResult!.risk_controls || details!.rawResult!.riskControls) as Record<string, string>).map(([key, value]) => (
                        <div key={key} className="flex items-center gap-2">
                          <span className="text-muted-text text-xs uppercase">{key}:</span>
                          <span className="font-mono text-foreground font-medium">{value}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              </Card>
            )}
          </div>
        </div>

      </div>
    </div>
  );
};
