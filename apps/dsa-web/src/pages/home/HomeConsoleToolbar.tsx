import type React from 'react';
import { useEffect, useState, type ComponentProps } from 'react';
import { RefreshCw } from 'lucide-react';
import { ConsoleTabBar } from '../../components/dashboard/ConsoleTabBar';
import { HomeOverviewCards } from '../../components/dashboard/HomeOverviewCards';
import type { TaskInfo } from '../../types/analysis';
import type { useSmartVisibility } from '../../hooks/useSmartVisibility';
import { uiText } from '../../i18n/translate';
import { cn } from '../../utils/cn';

type VisibilityState = ReturnType<typeof useSmartVisibility>;
type OverviewProps = ComponentProps<typeof HomeOverviewCards>;

// 恢复条吸顶偏移由 TAB 条实际高度测量得出（原 50px/52px 魔法数字在移动端 44px 热区撑高后会重叠）
const CONSOLE_TAB_BAR_FALLBACK_TOP = 48;

export interface HomeConsoleToolbarProps {
  weatherVis: VisibilityState;
  preMarketVis: VisibilityState;
  screeningVis: VisibilityState;
  t0Vis: VisibilityState;
  tabBarTopRef: React.RefObject<HTMLDivElement | null>;
  tabBarStickyRef: React.RefObject<HTMLDivElement | null>;
  restoreBarRef: React.RefObject<HTMLDivElement | null>;
  consoleTabs: Array<{ id: string; label: string }>;
  activeConsoleTab: string;
  onOpenConsoleTab: (id: string) => void;
  /** 悬停 / 触摸 / 聚焦 tab 时的预热回调（不改变选中态） */
  onPrefetchConsoleTab?: (id: string) => void;
  hasCollapsedModule: boolean;
  onRestoreWeather: () => void;
  onRestorePreMarket: () => void;
  onRestoreScreening: () => void;
  onRestoreT0: () => void;
  market: OverviewProps['market'];
  watchlist: OverviewProps['watchlist'];
  signals: OverviewProps['signals'];
  onLoadSignals: OverviewProps['onLoadSignals'];
  onOpenTopPick: OverviewProps['onOpenTopPick'];
  signalsLoading: boolean;
  tasks: TaskInfo[];
  /** 「任务预警」卡片点击：打开任务管理抽屉 */
  onOpenTaskDrawer?: () => void;
  /** 隐藏模块（大盘复盘 / 开盘前研判等）激活时，上下文标签的返回动作 */
  onBackToDefaultTab?: () => void;
  /**
   * 全局刷新（清系统缓存 + 刷新天气 / 复盘 / 个股）。
   * 原先只在折叠工作台的 SystemControlCenter 里，默认收起后用户找不到；
   * 这里常驻到页签条右侧，不依赖工作台展开。
   */
  onRefreshAll?: () => void | Promise<void>;
  /** 全局刷新进行中（按钮禁用并旋转） */
  refreshing?: boolean;
  /** 最近一次全局刷新完成的时间戳（毫秒），用于在工具栏展示「更新 HH:mm」 */
  lastRefreshedAt?: number | null;
}

/** 不在页签条内、但可由概览卡或系统控制中心打开的模块名称 */
const HIDDEN_CONSOLE_TAB_LABELS: Record<string, string> = {
  review: '大盘复盘',
  'pre-market': '开盘前研判',
  tasks: '任务',
};

/**
 * Sticky console navigation, module recovery controls, and first-screen
 * overview cards. This boundary is visual only; all state remains in HomePage.
 *
 * 中枢 / 天气 / 系统控制中心已收进 AgentTradingScene 的大屏折叠工作台
 * （2026-10-31），这里只保留概览条、TAB 条与恢复条，TAB 条位置不变。
 */
export const HomeConsoleToolbar: React.FC<HomeConsoleToolbarProps> = ({
  weatherVis,
  preMarketVis,
  screeningVis,
  t0Vis,
  tabBarTopRef,
  tabBarStickyRef,
  restoreBarRef,
  consoleTabs,
  activeConsoleTab,
  onOpenConsoleTab,
  onPrefetchConsoleTab,
  hasCollapsedModule,
  onRestoreWeather,
  onRestorePreMarket,
  onRestoreScreening,
  onRestoreT0,
  market,
  watchlist,
  signals,
  onLoadSignals,
  onOpenTopPick,
  signalsLoading,
  tasks,
  onOpenTaskDrawer,
  onBackToDefaultTab,
  onRefreshAll,
  refreshing = false,
  lastRefreshedAt = null,
}) => {
  const [tabBarHeight, setTabBarHeight] = useState(0);
  const hiddenTabLabel = consoleTabs.some((tab) => tab.id === activeConsoleTab)
    ? null
    : (HIDDEN_CONSOLE_TAB_LABELS[activeConsoleTab] ?? activeConsoleTab);
  const lastRefreshedLabel = lastRefreshedAt
    ? new Intl.DateTimeFormat('zh-CN', {
        timeZone: 'Asia/Shanghai',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).format(new Date(lastRefreshedAt))
    : null;

  // 用 ResizeObserver 跟踪吸顶 TAB 条真实高度（含 pt 内边距与 44px 热区），避免魔法数字漂移
  useEffect(() => {
    const el = tabBarStickyRef.current;
    if (!el) return undefined;
    const sync = () => {
      const next = Math.round(el.getBoundingClientRect().height);
      setTabBarHeight((prev) => (prev === next ? prev : next));
    };
    sync();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(sync);
    observer.observe(el);
    return () => observer.disconnect();
  }, [tabBarStickyRef]);

  return (
  <>
    <div className="shrink-0 pt-0">
      {/* 预测速览：保持在大屏顶部区、TAB 条之前。
          原先它排在 TAB 条下方，一个只有 4 个数字的概览条却独占一整行，
          是首屏纵向松散的主要来源。 */}
      <div className="mb-1">
        <HomeOverviewCards
          market={market}
          watchlist={watchlist}
          signals={signals}
          onLoadSignals={onLoadSignals}
          onOpenTopPick={onOpenTopPick}
          signalsLoading={signalsLoading}
          onOpenTaskDrawer={onOpenTaskDrawer}
          tasks={{
            running: tasks.length,
            failed: tasks.filter((task) => task.status === 'failed').length,
          }}
          onOpenModule={onOpenConsoleTab}
        />
      </div>

      <div ref={tabBarTopRef} data-testid="console-tabbar-top" aria-hidden="true" />
    </div>

    <div
      ref={tabBarStickyRef}
      // 不再用负外边距把吸顶盒向上拉：负偏移会让吸顶背景盖住上一块
      //（大屏卡片 / 概览条）的下沿，看起来像「工作台压住了 TAB 条」。
      // 上内边距保留，吸顶时仍是一条完整的背景带，恢复条偏移量（50px/52px）不变。
      className="sticky top-0 z-40 pt-1 md:pt-1.5 mb-1.5 bg-background/95 backdrop-blur-sm"
    >
      <ConsoleTabBar
        tabs={consoleTabs}
        activeId={activeConsoleTab}
        onChange={onOpenConsoleTab}
        onPrefetch={onPrefetchConsoleTab}
        trailing={hiddenTabLabel || onRefreshAll ? (
          <span className="flex items-center gap-1.5">
            {hiddenTabLabel ? (
              <span
                data-testid="console-tab-context"
                className="flex items-center gap-1 rounded-lg border border-primary/50 bg-hover px-2 py-1 text-xs font-semibold text-primary"
              >
                <span className="whitespace-nowrap">当前：{hiddenTabLabel}</span>
                {onBackToDefaultTab ? (
                  <button
                    type="button"
                    data-testid="console-tab-context-back"
                    aria-label="返回默认页签"
                    onClick={onBackToDefaultTab}
                    className="inline-flex h-5 w-5 items-center justify-center rounded-md text-sm leading-none transition-colors hover:bg-primary/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    ×
                  </button>
                ) : null}
              </span>
            ) : null}
            {onRefreshAll ? (
              <span className="flex items-center gap-1">
                {lastRefreshedLabel ? (
                  <span
                    data-testid="console-last-refreshed"
                    className="hidden whitespace-nowrap font-mono text-caption text-muted-text sm:inline"
                  >
                    更新 {lastRefreshedLabel}
                  </span>
                ) : null}
                <button
                  type="button"
                  data-testid="console-global-refresh"
                  onClick={() => void onRefreshAll()}
                  disabled={refreshing}
                  aria-label={lastRefreshedLabel
                    ? `一键清理缓存并全量刷新，上次更新 ${lastRefreshedLabel}`
                    : '一键清理缓存并全量刷新'}
                  title="一键清理缓存并全量刷新"
                  className={cn(
                    'inline-flex h-7 w-7 items-center justify-center rounded-lg border border-border/60 bg-background/60 text-muted-text transition-colors',
                    'hover:border-primary/40 hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60',
                  )}
                >
                  <RefreshCw className={cn('h-3.5 w-3.5', refreshing && 'animate-spin')} />
                </button>
              </span>
            ) : null}
          </span>
        ) : undefined}
      />
    </div>

    {hasCollapsedModule ? (
      <div
        ref={restoreBarRef}
        style={{ top: tabBarHeight || CONSOLE_TAB_BAR_FALLBACK_TOP }}
        className="sticky z-30 mb-1.5 flex flex-wrap items-center gap-1.5 rounded-lg border border-amber-500/25 bg-background px-2.5 py-1.5 text-labelToken text-muted-text"
      >
        <>
            <span className="text-amber-400 font-medium shrink-0">{uiText('auto.pages.668')}</span>
            {weatherVis.mode === 'pinned-closed' && !weatherVis.visible ? (
              <button
                type="button"
                onClick={onRestoreWeather}
                className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
              >
                {uiText('auto.pages.669')}
              </button>
            ) : null}
            {preMarketVis.mode === 'pinned-closed' && !preMarketVis.visible ? (
              <button
                type="button"
                onClick={onRestorePreMarket}
                className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
              >
                {uiText('auto.pages.670')}
              </button>
            ) : null}
            {screeningVis.mode === 'pinned-closed' && !screeningVis.visible ? (
              <button
                type="button"
                onClick={onRestoreScreening}
                className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
              >
                {uiText('auto.pages.671')}
              </button>
            ) : null}
            {t0Vis.mode === 'pinned-closed' && !t0Vis.visible ? (
              <button
                type="button"
                onClick={onRestoreT0}
                className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
              >
                {uiText('auto.pages.672')}
              </button>
            ) : null}
        </>
      </div>
    ) : null}
  </>
  );
};
