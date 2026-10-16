import React, { useState } from 'react';
import {
  Activity,
  Layers,
  RefreshCw,
  Sliders,
  Sunrise,
} from 'lucide-react';
import type { SectorRankings } from '../../types/analysis';
import { SectorHeatmap } from './SectorHeatmap';

export interface SystemControlCenterProps {
  /** 正在运行中的任务数量 */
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
  marketSectors,
  className = '',
}) => {
  const [refreshSpin, setRefreshSpin] = useState(false);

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
      className={`flex flex-col gap-2 w-full sm:pl-2 ${
        onOpenPreMarket ? 'sm:min-w-[330px]' : 'sm:min-w-[260px]'
      } ${className}`}
    >
      {/* ── 标题与系统状态行 ── */}
      <div className="flex items-center justify-between text-xs font-semibold text-muted-text">
        <div className="flex items-center gap-1.5">
          <Activity className="w-3.5 h-3.5 text-primary" />
          <span>系统控制中心</span>
        </div>

        <div className="flex items-center gap-1.5">
          {/* 任务状态胶囊 */}
          {activeTaskCount > 0 ? (
            <button
              type="button"
              onClick={onOpenTaskDrawer}
              aria-label="点击查看运行中任务"
              className="flex items-center gap-1 px-2 py-0.5 rounded-full bg-cyan/15 text-cyan border border-cyan/30 text-[10px] font-medium hover:bg-cyan/25 transition-all animate-pulse"
            >
              <span className="w-1.5 h-1.5 rounded-full bg-cyan" />
              <span>{activeTaskCount} 任务运行</span>
            </button>
          ) : (
            <span className="flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-green-500/10 text-green-500 border border-green-500/20 text-[10px] font-medium">
              <span className="w-1.5 h-1.5 rounded-full bg-green-500" />
              就绪
            </span>
          )}

          {/* 全量一键刷新与清系统缓存按钮 */}
          <button
            type="button"
            onClick={handleRefreshClick}
            disabled={spinning}
            aria-label="一键清理缓存"
            data-tooltip="一键清理缓存"
            className="group flex items-center justify-center w-6 h-6 rounded-full bg-surface/80 border border-border/50 text-muted-text hover:text-primary hover:border-primary/40 hover:bg-primary/10 transition-all duration-200 active:scale-90 disabled:opacity-60"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 transition-transform duration-500 ${spinning ? 'animate-spin text-primary' : 'group-hover:rotate-45'}`}
            />
          </button>
        </div>
      </div>

      {/* ── 核心操作按钮组（移动端自适应等宽）；「开盘前研判」排在「运行配置」之前 ── */}
      <div className={`grid gap-1.5 ${onOpenPreMarket ? 'grid-cols-3' : 'grid-cols-2'}`}>
        {onOpenPreMarket ? (
          <button
            type="button"
            onClick={onOpenPreMarket}
            aria-pressed={preMarketActive}
            data-testid="weather-row-pre-market-entry"
            className={`flex items-center justify-center gap-1 px-2 py-1.5 rounded-xl border text-[11px] font-semibold transition-all text-center group shadow-sm sm:text-xs ${
              preMarketActive
                ? 'border-primary/60 bg-primary/10 text-primary'
                : 'border-border/50 bg-surface/70 text-foreground hover:border-primary/40 hover:bg-surface/90 hover:text-primary'
            }`}
          >
            <Sunrise className="w-3.5 h-3.5 shrink-0 text-amber-400 transition-transform group-hover:scale-110" />
            <span className="whitespace-nowrap">开盘前研判</span>
          </button>
        ) : null}
        <button
          type="button"
          onClick={onNavigateWorkflows}
          className="flex items-center justify-center gap-1.5 py-1.5 px-2 rounded-xl bg-surface/70 border border-border/50 text-foreground hover:bg-surface/90 hover:border-primary/40 hover:text-primary transition-all text-center text-xs font-semibold group shadow-sm"
        >
          <Sliders className="w-3.5 h-3.5 text-primary group-hover:scale-110 transition-transform" />
          <span>运行配置</span>
        </button>

        <button
          type="button"
          onClick={onOpenTaskDrawer}
          className="relative flex items-center justify-center gap-1.5 py-1.5 px-2 rounded-xl bg-surface/70 border border-border/50 text-foreground hover:bg-surface/90 hover:border-violet-500/40 hover:text-violet-500 transition-all text-center text-xs font-semibold group shadow-sm"
        >
          <Layers className="w-3.5 h-3.5 text-violet-500 group-hover:scale-110 transition-transform" />
          <span>任务面板</span>
          {activeTaskCount > 0 && (
            <span className="absolute -top-1 -right-1 flex h-4 w-4 items-center justify-center rounded-full bg-cyan text-[9px] font-bold text-background shadow">
              {activeTaskCount}
            </span>
          )}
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
