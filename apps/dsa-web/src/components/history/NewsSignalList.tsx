import React from 'react';
import { RefreshCw } from 'lucide-react';
import type { NewsLinkStock, NewsLinkMeta } from '../../api/newsLink';
import { uiText } from '../../i18n/translate';

interface NewsSignalListProps {
  stocks: NewsLinkStock[];
  meta?: NewsLinkMeta;
  isLoading?: boolean;
  onRefresh?: () => void;
  onSelect?: (code: string) => void;
}

/** 姿态标签样式：资讯融合信号的三档姿态（偏多/偏空/观望） */
const STANCE_META = {
  '偏多关注': {
    className: 'border-red-500/25 bg-red-500/10 text-red-400',
    dot: 'bg-red-400',
    scoreClass: 'text-red-400',
  },
  '偏空警惕': {
    className: 'border-emerald-500/25 bg-emerald-500/10 text-emerald-400',
    dot: 'bg-emerald-400',
    scoreClass: 'text-emerald-400',
  },
  '观望': {
    className: 'border-border/40 bg-surface/40 text-muted-text',
    dot: 'bg-muted-text/50',
    scoreClass: 'text-muted-text',
  },
} as const;

const SENTIMENT_TAG: Record<string, { label: string; className: string }> = {
  positive: { label: '利好', className: 'bg-red-500/10 text-red-400' },
  negative: { label: '利空', className: 'bg-emerald-500/10 text-emerald-400' },
  neutral: { label: '中性', className: 'bg-muted/10 text-muted-text' },
};

const formatScore = (score: number) => `${score > 0 ? '+' : ''}${score.toFixed(1)}`;

/**
 * 全球资讯 → 个股影响信号列表：
 * 展示资讯影响分（±100）、融合姿态（资讯面 70% + 外围姿态 30%）、TOP 新闻与关键影响因素。
 */
export const NewsSignalList: React.FC<NewsSignalListProps> = ({
  stocks,
  meta,
  isLoading = false,
  onRefresh,
  onSelect,
}) => {
  const postureLabel = ({
    risk_on: '外围偏多',
    risk_off: '外围偏空',
    neutral: '外围中性',
    unknown: '外围未知',
  } as Record<string, string>)[meta?.global_posture ?? 'unknown'] ?? '外围未知';

  return (
    <div className="space-y-1.5">
      {/* 头部：说明 + 外围姿态 + 事件量 + 刷新 */}
      <div className="rounded-lg border border-border/40 bg-surface/30 p-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-caption font-bold text-secondary-text uppercase tracking-wider select-none">
            {uiText('auto.components.1420')}
          </span>
          <button
            type="button"
            onClick={onRefresh}
            disabled={isLoading}
            className="flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md px-1.5 py-0.5 text-caption text-muted-text transition-colors hover:bg-primary/10 hover:text-primary disabled:opacity-50"
          >
            <RefreshCw className={`h-3 w-3 ${isLoading ? 'animate-spin' : ''}`} />
            {uiText('auto.components.547')}
          </button>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-caption text-muted-text">
          <span className="rounded bg-primary/10 px-1.5 py-0.5 text-primary">{postureLabel}</span>
          {meta?.global_score != null && (
            <span className="rounded bg-surface/60 px-1.5 py-0.5">
              {uiText('auto.components.1421')} {meta.global_score > 0 ? '+' : ''}{meta.global_score.toFixed(2)}
            </span>
          )}
          <span className="rounded bg-surface/60 px-1.5 py-0.5">{uiText('auto.components.1422')} {meta?.lookback_hours ?? 24}h · {meta?.event_count ?? 0} {uiText('auto.components.1423')}</span>
        </div>
      </div>

      {isLoading && stocks.length === 0 ? (
        <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-3 text-center text-caption text-muted-text">
          {uiText('auto.components.1424')}
        </div>
      ) : stocks.length === 0 ? (
        <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-3 text-center text-caption text-muted-text">
          {uiText('auto.components.1425')}
        </div>
      ) : (
        stocks.map((stock) => {
          const stance = STANCE_META[stock.stance] ?? STANCE_META['观望'];
          const topNews = stock.top_news?.[0];
          return (
            <div
              key={stock.code}
              role="button"
              tabIndex={0}
              // 可见行预热用（见 StockBar 的可见行 IntersectionObserver）：这些票不在批量行情集合里
              data-stock-bar-code={stock.code}
              onClick={() => onSelect?.(stock.code)}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') onSelect?.(stock.code); }}
              className="cursor-pointer rounded-lg border border-border/40 bg-surface/40 p-2 transition-colors hover:border-primary/40"
              title={stock.explanation}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 text-labelToken font-bold text-foreground">
                  <span className={`h-1.5 w-1.5 rounded-full ${stance.dot}`} />
                  {stock.name || uiText('auto.components.1426')}
                  <span className="font-mono text-caption font-normal text-muted-text">{stock.code}</span>
                </span>
                <span className={`rounded border px-1.5 py-0.5 text-caption font-semibold ${stance.className}`}>
                  {stock.stance}
                </span>
              </div>

              <div className="mt-1 flex items-center gap-2 text-caption">
                <span className={`font-mono font-bold ${stance.scoreClass}`}>
                  {formatScore(stock.fused_score ?? stock.impact)}
                </span>
                <span className="text-muted-text">{uiText('auto.components.1427')} {formatScore(stock.impact)}</span>
                <span className="text-muted-text">· {stock.news_count} {uiText('auto.components.566')}</span>
              </div>

              {topNews && (
                <div className="mt-1 flex items-start gap-1.5">
                  <span className={`mt-px shrink-0 rounded px-1 py-px text-microToken ${SENTIMENT_TAG[topNews.sentiment]?.className ?? SENTIMENT_TAG.neutral.className}`}>
                    {SENTIMENT_TAG[topNews.sentiment]?.label ?? uiText('auto.components.636')}
                  </span>
                  <span className="line-clamp-2 text-caption leading-snug text-secondary-text">
                    {topNews.title}
                    {topNews.source && <span className="text-muted-text">（{topNews.source}）</span>}
                  </span>
                </div>
              )}

              {(stock.factors?.length ?? 0) > 0 && (
                <div className="mt-1 flex flex-wrap gap-1">
                  {stock.factors!.slice(0, 5).map((factor) => (
                    <span key={`${factor.category}-${factor.keyword}`} className="rounded bg-primary/5 px-1 py-px text-microToken text-primary/80">
                      {factor.keyword}
                    </span>
                  ))}
                </div>
              )}
            </div>
          );
        })
      )}
    </div>
  );
};
