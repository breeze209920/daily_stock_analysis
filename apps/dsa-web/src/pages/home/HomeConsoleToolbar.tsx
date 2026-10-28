import type React from 'react';
import type { ComponentProps, ReactNode } from 'react';
import { ConsoleTabBar } from '../../components/dashboard/ConsoleTabBar';
import { HomeOverviewCards } from '../../components/dashboard/HomeOverviewCards';
import type { TaskInfo } from '../../types/analysis';
import type { useSmartVisibility } from '../../hooks/useSmartVisibility';
import { ModuleCollapse } from './homeConsoleUi';

type VisibilityState = ReturnType<typeof useSmartVisibility>;
type OverviewProps = ComponentProps<typeof HomeOverviewCards>;

const CONSOLE_TAB_BAR_STICKY_TOP = 'top-[50px] md:top-[52px]';

export interface HomeConsoleToolbarProps {
  reasoningHubWidget: ReactNode;
  /** 系统控制中心：独立操作行，位于中枢与 TAB 条之间，不随天气模块显隐 */
  systemControlWidget?: ReactNode;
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
  /** TAB 条右侧常驻入口：多股同屏 / 跟随交易（原为两个独立页签） */
  onOpenSimTab: (tab: 'monitor' | 'follow') => void;
  /** 悬停 / 触摸 / 聚焦 tab 时的预热回调（不改变选中态） */
  onPrefetchConsoleTab?: (id: string) => void;
  hasCollapsedModule: boolean;
  stockBarVisible: boolean;
  onRestoreStockBar: () => void;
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
}

/**
 * Sticky console navigation, module recovery controls, and first-screen
 * overview cards. This boundary is visual only; all state remains in HomePage.
 */
export const HomeConsoleToolbar: React.FC<HomeConsoleToolbarProps> = ({
  reasoningHubWidget,
  systemControlWidget,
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
  onOpenSimTab,
  onPrefetchConsoleTab,
  hasCollapsedModule,
  stockBarVisible,
  onRestoreStockBar,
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
}) => (
  <>
    <div className="shrink-0 pt-0">
      <ModuleCollapse name="weather" visible={weatherVis.visible}>
        <div className="mb-2 transition-all duration-300 ease-in-out">
          {reasoningHubWidget}
        </div>
      </ModuleCollapse>

      {/* 系统控制中心：已移出天气模块，独立成行，天气收起时依旧可操作 */}
      {systemControlWidget ? (
        <div
          data-testid="home-system-control-strip"
          className="mb-2 flex w-full justify-end"
        >
          {systemControlWidget}
        </div>
      ) : null}

      <div ref={tabBarTopRef} data-testid="console-tabbar-top" aria-hidden="true" />
    </div>

    <div
      ref={tabBarStickyRef}
      className="sticky top-0 z-40 -mt-1 pt-1 md:-mt-1.5 md:pt-1.5 mb-2 bg-background/95 backdrop-blur-sm"
    >
      <ConsoleTabBar
        tabs={consoleTabs}
        activeId={activeConsoleTab}
        onChange={onOpenConsoleTab}
        onPrefetch={onPrefetchConsoleTab}
        trailing={(
          <div className="flex items-center gap-1 border-l border-border/50 pl-1.5">
            <button
              type="button"
              onClick={() => onOpenSimTab('monitor')}
              className="rounded-md px-2 py-0.5 text-[10px] text-muted-text transition-colors hover:bg-hover hover:text-foreground"
            >
              多股同屏
            </button>
            <button
              type="button"
              onClick={() => onOpenSimTab('follow')}
              className="rounded-md px-2 py-0.5 text-[10px] text-muted-text transition-colors hover:bg-hover hover:text-foreground"
            >
              跟随交易
            </button>
          </div>
        )}
      />
    </div>

    {hasCollapsedModule || !stockBarVisible ? (
      <div
        ref={restoreBarRef}
        className={`sticky ${CONSOLE_TAB_BAR_STICKY_TOP} z-30 mb-2 ${
          hasCollapsedModule ? 'flex flex-wrap' : 'hidden lg:flex'
        } items-center gap-1.5 rounded-xl border border-amber-500/25 bg-background/95 backdrop-blur-md px-2.5 py-1.5 text-[11px] text-muted-text shadow-sm`}
      >
        {!stockBarVisible ? (
          <span className="hidden items-center gap-1.5 lg:flex">
            <span className="text-amber-400 font-medium shrink-0">个股栏已隐藏：</span>
            <button
              type="button"
              onClick={onRestoreStockBar}
              className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
            >
              个股栏 · 点击恢复
            </button>
          </span>
        ) : null}
        {hasCollapsedModule ? (
          <>
            <span className="text-amber-400 font-medium shrink-0">已收起（滚动到顶部自动展开）：</span>
            {weatherVis.mode === 'pinned-closed' && !weatherVis.visible ? (
              <button
                type="button"
                onClick={onRestoreWeather}
                className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
              >
                实时推理中枢 · 点击恢复
              </button>
            ) : null}
            {preMarketVis.mode === 'pinned-closed' && !preMarketVis.visible ? (
              <button
                type="button"
                onClick={onRestorePreMarket}
                className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
              >
                开盘前研判 · 点击恢复
              </button>
            ) : null}
            {screeningVis.mode === 'pinned-closed' && !screeningVis.visible ? (
              <button
                type="button"
                onClick={onRestoreScreening}
                className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
              >
                最新选股成果 · 点击恢复
              </button>
            ) : null}
            {t0Vis.mode === 'pinned-closed' && !t0Vis.visible ? (
              <button
                type="button"
                onClick={onRestoreT0}
                className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
              >
                T+0 矩阵 · 点击恢复
              </button>
            ) : null}
          </>
        ) : null}
      </div>
    ) : null}

    <div className="shrink-0 pt-0">
      <div className="mb-2">
        <HomeOverviewCards
          market={market}
          watchlist={watchlist}
          signals={signals}
          onLoadSignals={onLoadSignals}
          onOpenTopPick={onOpenTopPick}
          signalsLoading={signalsLoading}
          tasks={{
            running: tasks.length,
            failed: tasks.filter((task) => task.status === 'failed').length,
          }}
          onOpenModule={onOpenConsoleTab}
        />
      </div>
    </div>
  </>
);
