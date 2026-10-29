import React, { Suspense, useEffect, useState } from 'react';
import { Loader2, Radar } from 'lucide-react';

import { dashboardApi, type DashboardCapabilities } from '../../api/dashboard';
import { useOptionalReasoningHub } from '../../contexts/ReasoningHubContext';
import { useInViewport } from '../../hooks/useInViewport';
import { useCrawlerStore } from '../../stores/crawlerStore';
import {
  DashboardNewStockStrip,
  FourPriceRankPanel,
  IndustryForceGalaxyPanel,
  LatestScreeningPanel,
  MarketForceMapPanel,
  MarketQuantPanel,
  prefetchIndustryForceGalaxyPanel,
  prefetchMarketForceMapPanel,
} from '../../pages/home/lazyHomePanels';
import { DashboardCrawlerConsole } from './DashboardCrawlerConsole';
import { DashboardOhlcForecastPanel } from './DashboardOhlcForecastPanel';
import { DashboardWeeklyReportPanel } from './DashboardWeeklyReportPanel';

const DEFAULT_CODE = 'SH000001';

export interface AgentDashboardInsightsProps {
  className?: string;
  /**
   * 「天气」页签内容（大盘天气雷达 + 系统控制中心），由首页注入。
   * 这样研判中枢不直连天气数据链路，天气卡片的可见性/刷新仍由首页控制。
   */
  weatherSlot?: React.ReactNode;
  /**
   * 榜单 / 行业 / 选股 / 量化面板共用的「打开这只票」动作，由首页统一注入：
   * 中枢不另建一套股票选择链路，点行仍走首页既有的浏览或分析策略。
   */
  onSelectStock?: (code: string, name?: string) => void;
  /** 行业势力图高亮当前中控台标的（沿用首页 consoleTarget，不额外取数） */
  selectedStockCode?: string;
  selectedStockName?: string;
}

type HubTabId =
  | 'weather'
  | 'premarket'
  | 'weekly'
  | 'forecast'
  | 'four-price-rank'
  | 'industry'
  | 'screening'
  | 'quant'
  | 'crawler'
  | 'signals';

const HUB_TABS: ReadonlyArray<{ id: HubTabId; label: string }> = [
  { id: 'weather', label: '天气' },
  { id: 'premarket', label: '盘前' },
  { id: 'weekly', label: '周报' },
  { id: 'forecast', label: '四价' },
  { id: 'four-price-rank', label: '强弱榜' },
  { id: 'industry', label: '行业' },
  { id: 'screening', label: '选股' },
  { id: 'quant', label: '量化' },
  { id: 'crawler', label: '蜘蛛' },
  { id: 'signals', label: '信号' },
];

/**
 * 行业势力图渲染开关：true = 新版 Canvas 聚类星系图，false = 旧版 SVG 环形图。
 * 与中控台原实现保持同一取舍（当前回退到旧版，保留新版实现待优化）。
 */
const USE_GALAXY_FORCE_MAP = false;

/** 盘前与信号面板按需加载：只在切到对应页签时才下载 chunk 与取数。 */
const LazyPreMarketConsole = React.lazy(() =>
  import('./DashboardPreMarketConsole').then((module) => ({
    default: module.DashboardPreMarketConsole,
  })),
);

const LazySignalConsole = React.lazy(() =>
  import('./DashboardSignalConsole').then((module) => ({
    default: module.DashboardSignalConsole,
  })),
);

const HubPanelSkeleton: React.FC = () => (
  <div className="h-28 animate-pulse rounded-xl border border-border/45 bg-background/25" />
);

/**
 * 实时推理中枢：把大盘天气、个股周报、OHLC 四价预测与蜘蛛调度收进同一张卡。
 *
 * - 顶部只有一个标的输入，四块共用同一份取数口径；
 * - 一条页签、一次只展开一块：切到哪块才挂载哪块，避免首屏同时打四个接口；
 * - 强弱榜 / 行业 / 选股 / 量化并入本中枢（原中控台页签），复用同一批面板组件；
 * - 能力开关由 `GET /dashboard/capabilities` 下发，停用的模块只显示停用说明；
 * - 手动刷新 / 采集动作登记到推理中枢流水（`pushEvent`），便于和其它模块对齐。
 */
export const AgentDashboardInsights: React.FC<AgentDashboardInsightsProps> = ({
  className,
  weatherSlot,
  onSelectStock,
  selectedStockCode,
  selectedStockName,
}) => {
  const activeStock = useCrawlerStore((state) => state.activeStock);
  const hub = useOptionalReasoningHub();
  const [code, setCode] = useState(activeStock || DEFAULT_CODE);
  const [draft, setDraft] = useState(activeStock || DEFAULT_CODE);
  const [activeTab, setActiveTab] = useState<HubTabId>('weather');
  const [capabilities, setCapabilities] = useState<DashboardCapabilities | null>(null);
  const [capsError, setCapsError] = useState(false);
  /** 首屏不抢带宽：滚到面板附近（200px 预取）后再挂载当前页签的数据面板。 */
  const [wrapRef, inView] = useInViewport<HTMLDivElement>({ rootMargin: '200px' });

  useEffect(() => {
    let disposed = false;
    void dashboardApi.getCapabilities()
      .then((data) => {
        if (!disposed) setCapabilities(data);
      })
      .catch(() => {
        // 能力清单读取失败时按「全部启用」降级，接口自身仍会按配置返回 404
        if (!disposed) setCapsError(true);
      });
    return () => {
      disposed = true;
    };
  }, []);

  const weatherEnabled = capabilities?.weatherEnabled ?? true;
  const weeklyEnabled = capabilities?.weeklyReportEnabled ?? true;
  const forecastEnabled = capabilities?.ohlcForecastEnabled ?? true;
  const crawlerEnabled = capabilities?.crawlerEnabled ?? true;
  const pushEvent = hub?.pushEvent;

  // 「行业」页签的 chunk 较重（约 70KB JS + 63KB CSS），首次点开在慢链路上要 1~4s。
  // 首页空闲时预热一次（只下 chunk、不取数），点开时只剩接口等待；与首屏按需挂载策略不冲突。
  useEffect(() => {
    if (typeof window === 'undefined') return undefined;
    const prefetchIndustry = USE_GALAXY_FORCE_MAP
      ? prefetchIndustryForceGalaxyPanel
      : prefetchMarketForceMapPanel;
    if (typeof window.requestIdleCallback === 'function') {
      const idleId = window.requestIdleCallback(prefetchIndustry, { timeout: 5000 });
      return () => window.cancelIdleCallback?.(idleId);
    }
    const timer = window.setTimeout(prefetchIndustry, 3000);
    return () => window.clearTimeout(timer);
  }, []);

  const onActivity = (title: string, detail: string) => {
    pushEvent?.(title, detail);
  };

  return (
    <div
      ref={wrapRef}
      data-testid="agent-dashboard-insights"
      className={`mb-2 w-full ${className ?? ''}`}
    >
      {/* 标题、标的输入与页签同处一行：标的代码只在输入框里出现一次，
          页签不再单独占一整行，中枢卡首屏高度少一行。窄屏时按 gap 自然换行。 */}
      <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1">
        <Radar className="h-4 w-4 text-primary" />
        <h2 className="text-sm font-semibold text-foreground">实时推理中枢</h2>
        <form
          className="flex items-center gap-1.5"
          onSubmit={(event) => {
            event.preventDefault();
            const next = draft.trim().toUpperCase();
            if (next) setCode(next);
          }}
        >
          <input
            data-testid="agent-dashboard-code-input"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            aria-label="研判标的代码"
            placeholder="如 600519 / hk00700 / AAPL"
            className="w-36 rounded-md border border-border/50 bg-background/40 px-2 py-1 font-mono text-[11px] text-foreground outline-none focus:border-primary/50"
          />
          <button
            type="submit"
            className="rounded-md border border-border/50 px-2 py-1 text-[10px] text-muted-foreground hover:border-primary/50 hover:text-foreground"
          >
            切换
          </button>
        </form>
        {capsError ? (
          <span className="text-[10px] text-muted-foreground">能力清单读取失败，按默认启用</span>
        ) : null}
        {!capabilities && !capsError ? (
          <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />
        ) : null}

        <div
          role="tablist"
          aria-label="实时推理中枢模块"
          className="ml-auto flex flex-wrap items-center gap-1"
        >
          {HUB_TABS.map((tab) => {
            const selected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={selected}
                data-testid={`agent-hub-tab-${tab.id}`}
                onClick={() => setActiveTab(tab.id)}
                className={`rounded-md border px-2 py-0.5 text-[10px] transition-colors ${
                  selected
                    ? 'border-primary/50 bg-primary/10 text-foreground'
                    : 'border-border/50 text-muted-foreground hover:border-primary/40 hover:text-foreground'
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      {inView ? (
        <div role="tabpanel" data-testid="agent-hub-tabpanel">
          {activeTab === 'weather' ? (
            weatherSlot ?? (
              <p className="text-[10px] text-muted-foreground">天气预测面板未注入，请检查首页挂载。</p>
            )
          ) : null}
          {activeTab === 'premarket' ? (
            <Suspense fallback={<HubPanelSkeleton />}>
              <LazyPreMarketConsole />
            </Suspense>
          ) : null}
          {activeTab === 'signals' ? (
            <Suspense fallback={<HubPanelSkeleton />}>
              <LazySignalConsole />
            </Suspense>
          ) : null}
          {activeTab === 'weekly' ? (
            <DashboardWeeklyReportPanel
              code={code}
              enabled={weeklyEnabled}
              onActivity={onActivity}
            />
          ) : null}
          {activeTab === 'forecast' ? (
            <DashboardOhlcForecastPanel
              code={code}
              enabled={forecastEnabled}
              onActivity={onActivity}
            />
          ) : null}
          {activeTab === 'crawler' ? (
            <DashboardCrawlerConsole
              code={code}
              enabled={crawlerEnabled}
              onActivity={onActivity}
            />
          ) : null}
          {activeTab === 'four-price-rank' ? (
            <FourPriceRankPanel onSelectStock={onSelectStock} />
          ) : null}
          {activeTab === 'industry' ? (
            /* 统一的数据测试钩子：新旧两版实现共用，避免测试随实现切换而漂移 */
            <div data-testid="industry-force-map-frame">
              {USE_GALAXY_FORCE_MAP ? (
                <IndustryForceGalaxyPanel
                  selectedStockCode={selectedStockCode}
                  selectedStockName={selectedStockName}
                  onSelectStock={onSelectStock}
                />
              ) : (
                <MarketForceMapPanel
                  selectedStockCode={selectedStockCode}
                  selectedStockName={selectedStockName}
                  onSelectStock={onSelectStock}
                />
              )}
            </div>
          ) : null}
          {activeTab === 'screening' ? (
            <div className="flex flex-col gap-2">
              <DashboardNewStockStrip />
              <LatestScreeningPanel onSelectStock={onSelectStock} visible />
            </div>
          ) : null}
          {activeTab === 'quant' ? (
            <MarketQuantPanel onSelectStock={onSelectStock} />
          ) : null}
        </div>
      ) : (
        <div className="h-28 animate-pulse rounded-xl border border-border/45 bg-background/25" />
      )}

      {!weatherEnabled ? (
        <p className="mt-1 text-[10px] text-muted-foreground">
          天气预测已按配置停用（DSA_WEATHER_ENABLED=false），不影响 K 线与四价数据链路。
        </p>
      ) : null}
    </div>
  );
};
