import React, { useState } from 'react';
import {
  Activity,
  BarChart3,
  Layers,
  RefreshCw,
  Sliders,
  Sunrise,
} from 'lucide-react';
import type { SectorRankings } from '../../types/analysis';
import { SectorHeatmap } from './SectorHeatmap';
import { uiText } from '../../i18n/translate';

export interface SystemControlCenterProps {
  /** 正在运行中的任务数量（仅用于「就绪」判定；运行中胶囊已上移到页眉） */
  activeTaskCount?: number;
  /** 点击打开任务管理抽屉 */
  onOpenTaskDrawer?: () => void;
  /** 全量刷新回调（清系统缓存 + 刷新天气 + 复盘 + 个股） */
  onRefreshAll?: () => void | Promise<void>;
  /** 是否正在刷新中 */
  isRefreshing?: boolean;
  /** 导航到运行配置 / 工作流 */
  onNavigateWorkflows?: () => void;
  /** 打开「开盘前研判」模块：作为核心操作组的第一格，排在「运行配置」之前 */
  onOpenPreMarket?: () => void;
  /** 「开盘前研判」当前是否已激活（按下态描边） */
  preMarketActive?: boolean;
  /** 打开「大盘复盘」模块：与「开盘前研判」同一操作组，排在「运行配置」之前 */
  onOpenMarketReview?: () => void;
  /** 「大盘复盘」当前是否已激活（按下态描边） */
  marketReviewActive?: boolean;
  /** 板块热力数据 */
  marketSectors?: SectorRankings | null;
  /** 自定义外层样式 */
  className?: string;
}


export const SystemControlCenter: React.FC<SystemControlCenterProps> = ({
  activeTaskCount = 0,
  onOpenTaskDrawer,
  onRefreshAll,
  isRefreshing = false,
  onNavigateWorkflows,
  onOpenPreMarket,
  preMarketActive = false,
  onOpenMarketReview,
  marketReviewActive = false,
  marketSectors,
  className = '',
}) => {
  const [refreshSpin, setRefreshSpin] = useState(false);
  const actionCount = 2 + (onOpenPreMarket ? 1 : 0) + (onOpenMarketReview ? 1 : 0);
  const gridClassName = actionCount >= 4
    ? 'grid-cols-2 sm:grid-cols-4'
    : actionCount === 3
      ? 'grid-cols-3'
      : 'grid-cols-2';

  const handleRefreshClick = async () => {
    if (isRefreshing || refreshSpin) return;
    setRefreshSpin(true);
    try {
      if (onRefreshAll) {
        await onRefreshAll();
      }
    } finally {
      setTimeout(() => setRefreshSpin(false), 800);
    }
  };

  const spinning = isRefreshing || refreshSpin;

  return (
    <div
      className={`flex flex-col gap-2 w-full sm:w-auto ${
        actionCount >= 4
          ? 'sm:min-w-[430px]'
          : onOpenPreMarket
            ? 'sm:min-w-[330px]'
            : 'sm:min-w-[260px]'
      } ${className}`}
    >
      {/* ── 标题与系统状态行 ── */}
      <div className="flex items-center justify-between text-xs font-semibold text-muted-text">
        <div className="flex items-center gap-1.5">
          <Activity className="w-3.5 h-3.5 text-primary" />
          <span>{uiText('auto.components.1151')}</span>
        </div>

        <div className="flex items-center gap-1.5">
          {/* 运行中任务胶囊已上移到页眉快捷操作区之后：页面级状态与页面级动作放在一起，
              这里只保留"空闲就绪"这一种本地状态。 */}
          {activeTaskCount === 0 ? (
            <span className="flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-green-500/10 text-green-500 border border-green-500/20 text-caption font-medium">
              <span className="w-1.5 h-1.5 rounded-full bg-green-500" />
              {uiText('auto.components.568')}
            </span>
          ) : null}

          {/* 全量一键刷新与清系统缓存按钮 */}
          <button
            type="button"
            onClick={handleRefreshClick}
            disabled={spinning}
            aria-label={uiText('auto.components.1152')}
            data-tooltip="一键清理缓存"
            className="group flex items-center justify-center w-6 h-6 rounded-full bg-surface/80 border border-border/50 text-muted-text hover:text-primary hover:border-primary/40 hover:bg-primary/10 transition-all duration-200 active:scale-90 disabled:opacity-60"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 transition-transform duration-500 ${spinning ? 'animate-spin text-primary' : 'group-hover:rotate-45'}`}
            />
          </button>
        </div>
      </div>

      {/* ── 核心操作按钮组（移动端自适应等宽）；「开盘前研判 / 大盘复盘」排在「运行配置」之前 ── */}
      <div className={`grid gap-1.5 ${gridClassName}`}>
        {onOpenPreMarket ? (
          <button
            type="button"
            onClick={onOpenPreMarket}
            aria-pressed={preMarketActive}
            data-testid="system-control-pre-market-entry"
            className={`flex items-center justify-center gap-1 px-2 py-1.5 rounded-xl border text-labelToken font-semibold transition-all text-center group shadow-sm sm:text-xs ${
              preMarketActive
                ? 'border-primary/60 bg-primary/10 text-primary'
                : 'border-border/50 bg-surface/70 text-foreground hover:border-primary/40 hover:bg-surface/90 hover:text-primary'
            }`}
          >
            <Sunrise className="w-3.5 h-3.5 shrink-0 text-amber-400 transition-transform group-hover:scale-110" />
            <span className="whitespace-nowrap">{uiText('auto.components.1153')}</span>
          </button>
        ) : null}
        {onOpenMarketReview ? (
          <button
            type="button"
            onClick={onOpenMarketReview}
            aria-pressed={marketReviewActive}
            aria-label={uiText('auto.components.1154')}
            data-testid="system-control-market-review-entry"
            className={`flex items-center justify-center gap-1 px-2 py-1.5 rounded-xl border text-labelToken font-semibold transition-all text-center group shadow-sm sm:text-xs ${
              marketReviewActive
                ? 'border-primary/60 bg-primary/10 text-primary'
                : 'border-border/50 bg-surface/70 text-foreground hover:border-primary/40 hover:bg-surface/90 hover:text-primary'
            }`}
          >
            <BarChart3 className="w-3.5 h-3.5 shrink-0 text-sky-400 transition-transform group-hover:scale-110" />
            <span className="whitespace-nowrap">{uiText('auto.components.1079')}</span>
          </button>
        ) : null}
        <button
          type="button"
          onClick={onNavigateWorkflows}
          className="flex items-center justify-center gap-1.5 py-1.5 px-2 rounded-xl bg-surface/70 border border-border/50 text-foreground hover:bg-surface/90 hover:border-primary/40 hover:text-primary transition-all text-center text-xs font-semibold group shadow-sm"
        >
          <Sliders className="w-3.5 h-3.5 text-primary group-hover:scale-110 transition-transform" />
          <span>{uiText('auto.components.1155')}</span>
        </button>

        <button
          type="button"
          onClick={onOpenTaskDrawer}
          className="relative flex items-center justify-center gap-1.5 py-1.5 px-2 rounded-xl bg-surface/70 border border-border/50 text-foreground hover:bg-surface/90 hover:border-violet-500/40 hover:text-violet-500 transition-all text-center text-xs font-semibold group shadow-sm"
        >
          <Layers className="w-3.5 h-3.5 text-violet-500 group-hover:scale-110 transition-transform" />
          <span>{uiText('auto.components.1156')}</span>
          {/* 运行中任务数已由页眉胶囊统一展示，这里不再重复挂角标 */}
        </button>
      </div>

      {/* ── 板块微缩热力图（桌面展示，移动端自适应收起） ── */}
      {marketSectors && (marketSectors.top?.length || marketSectors.bottom?.length) ? (
        <div className="hidden sm:block mt-0.5 transform scale-95 origin-top">
          <SectorHeatmap sectors={marketSectors} />
        </div>
      ) : null}
    </div>
  );
};

export default SystemControlCenter;
