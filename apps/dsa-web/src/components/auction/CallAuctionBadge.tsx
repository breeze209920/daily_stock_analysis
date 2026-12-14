import React from 'react';
import { Popover } from '../common';
import { TrendingUp, ShieldAlert, Zap, Layers, Info } from 'lucide-react';
import type { CallAuctionEvaluation } from '../../types/callAuction';
import { formatNumberGrouped } from '../../utils/format';
import { uiText } from '../../i18n/translate';

interface CallAuctionBadgeProps {
  evaluation?: CallAuctionEvaluation | null;
  stockCode?: string;
  size?: 'xs' | 'sm' | 'md';
  className?: string;
}

export const CallAuctionBadge: React.FC<CallAuctionBadgeProps> = ({
  evaluation,
  stockCode,
  size = 'xs',
  className = '',
}) => {
  if (!evaluation) return null;

  const {
    pattern_label,
    pattern_type,
    auction_score,
    recommendation_label,
    matched_volume,
    unmatched_buy_volume,
    unmatched_sell_volume,
    phase2_ratio,
    reason,
    is_fallback,
    is_live_auction,
    data_warnings,
  } = evaluation;

  const totalUnmatched = unmatched_buy_volume + unmatched_sell_volume;
  const buyPct = totalUnmatched > 0 ? Math.round((unmatched_buy_volume / totalUnmatched) * 100) : 50;
  const sellPct = 100 - buyPct;
  const phase2Pct = Math.round(phase2_ratio * 100);

  // 视觉样式匹配
  const styleConfig = {
    bullish: {
      bg: 'bg-emerald-500/10',
      border: 'border-emerald-500/30',
      text: 'text-emerald-500',
      tagBg: 'bg-emerald-500/20 text-emerald-500',
    },
    bearish: {
      bg: 'bg-rose-500/10',
      border: 'border-rose-500/30',
      text: 'text-rose-500',
      tagBg: 'bg-rose-500/20 text-rose-500',
    },
    neutral: {
      bg: 'bg-amber-500/10',
      border: 'border-amber-500/30',
      text: 'text-amber-500',
      tagBg: 'bg-amber-500/20 text-amber-500',
    },
  }[pattern_type as 'bullish' | 'bearish' | 'neutral'] || {
    bg: 'bg-surface/50',
    border: 'border-border/50',
    text: 'text-foreground',
    tagBg: 'bg-muted/50 text-muted-text',
  };

  const sizeClass = {
    xs: 'text-microHalfToken px-1.5 py-0.5 rounded leading-none',
    sm: 'text-labelToken px-2 py-0.5 rounded-md font-medium',
    md: 'text-xs px-2.5 py-1 rounded-lg font-semibold',
  }[size];

  const popoverContent = (
    <div className="max-w-[320px] p-1.5 text-xs space-y-2.5 text-foreground">
      {/* 头部：形态标题与入场决策加权 */}
      <div className="flex items-center justify-between border-b border-border/40 pb-2">
        <div className="flex items-center gap-1.5 font-bold">
          <Layers className="w-3.5 h-3.5 text-primary" />
          <span>{uiText('auto.components.33')}</span>
        </div>
        <span className={`text-caption font-bold px-1.5 py-0.5 rounded ${styleConfig.tagBg}`}>
          {uiText('auto.components.34')} {auction_score > 0 ? `+${auction_score}` : auction_score} {uiText('auto.components.35')}
        </span>
      </div>

      {/* 推荐操作指示 */}
      <div className={`p-2 rounded-lg border ${styleConfig.bg} ${styleConfig.border} flex items-center justify-between`}>
        <div className="flex items-center gap-1.5 font-semibold">
          {pattern_type === 'bullish' && <Zap className="w-3.5 h-3.5 text-emerald-500" />}
          {pattern_type === 'bearish' && <ShieldAlert className="w-3.5 h-3.5 text-rose-500" />}
          {pattern_type === 'neutral' && <TrendingUp className="w-3.5 h-3.5 text-amber-500" />}
          <span className={styleConfig.text}>{pattern_label}</span>
        </div>
        <span className="text-caption font-bold px-1.5 py-0.5 rounded bg-surface/80 shadow-xs">
          {recommendation_label}
        </span>
      </div>

      {/* 集合竞价上下排成交量解构：仅在真实竞价数据可用时展示；
          推断/兜底档没有量能明细，展示占位数字会误导用户 */}
      {!is_fallback && (
      <div className="space-y-1.5 bg-muted/20 p-2 rounded-lg border border-border/30">
        <div className="flex items-center justify-between text-labelToken text-muted-text">
          <span>{uiText('auto.components.36')}</span>
          <span className="font-mono font-medium text-foreground">
            {uiText('auto.components.37')} {buyPct}{uiText('auto.components.38')} {sellPct}%
          </span>
        </div>
        {/* 买卖委托能量条 */}
        <div className="w-full h-1.5 rounded-full overflow-hidden bg-rose-500/30 flex">
          <div
            className="h-full bg-emerald-500 transition-all duration-300"
            style={{ width: `${buyPct}%` }}
          />
        </div>
        <div className="flex items-center justify-between text-caption text-muted-text/80 pt-0.5">
          <span className="text-emerald-500">{uiText('auto.components.39')} {formatNumberGrouped(unmatched_buy_volume, { digits: 3 })} {uiText('auto.components.40')}</span>
          <span className="text-rose-500">{uiText('auto.components.41')} {formatNumberGrouped(unmatched_sell_volume, { digits: 3 })} {uiText('auto.components.40')}</span>
        </div>

        <div className="pt-1.5 border-t border-border/30 grid grid-cols-2 gap-2 text-captionHalfToken">
          <div>
            <span className="text-muted-text">{uiText('auto.components.42')} </span>
            <span className="font-mono font-semibold text-foreground">{formatNumberGrouped(matched_volume, { digits: 3 })} {uiText('auto.components.40')}</span>
          </div>
          <div>
            <span className="text-muted-text">{uiText('auto.components.43')} </span>
            <span className="font-mono font-semibold text-emerald-500">{phase2Pct}%</span>
          </div>
        </div>
      </div>
      )}

      {/* 研判依据 */}
      {reason && (
        <div className="text-labelToken leading-relaxed text-gray-700 dark:text-gray-300 bg-gray-100/80 dark:bg-gray-800 p-2 rounded-lg border border-gray-200 dark:border-gray-700 shadow-sm">
          <span className="text-gray-900 dark:text-gray-100 font-semibold">{uiText('auto.components.44')}</span>
          {reason}
        </div>
      )}

      {data_warnings?.length ? (
        <div className="rounded-lg border border-amber-500/25 bg-amber-500/10 p-2 text-caption leading-relaxed text-amber-600 dark:text-amber-400">
          {data_warnings[0]}
          {!is_live_auction && !is_fallback ? uiText('auto.components.45') : ''}
        </div>
      ) : null}

      {/* 集合竞价真假单防骗提示 */}
      <div className="text-microHalfToken text-muted-text/70 flex items-start gap-1 pt-0.5">
        <Info className="w-3 h-3 text-muted-text/60 shrink-0 mt-0.5" />
        <span>{uiText('auto.components.46')}</span>
      </div>
    </div>
  );

  const isRiskAlert = evaluation.is_risk_alert || pattern_type === 'bearish';

  return (
    <Popover content={popoverContent} trigger="hover" placement="top">
      <span
        data-testid={`call-auction-badge-${stockCode || 'item'}`}
        className={`inline-flex min-w-0 max-w-full items-center gap-1 border font-bold cursor-pointer transition-all hover:scale-105 shadow-xs ${styleConfig.bg} ${styleConfig.border} ${styleConfig.text} ${sizeClass} ${
          isRiskAlert ? 'ring-1 ring-rose-500/50 shadow-rose-500/10 animate-pulse' : ''
        } ${className}`}
        aria-label={reason}
      >
        <span className="truncate">{pattern_label}</span>
      </span>
    </Popover>
  );
};
