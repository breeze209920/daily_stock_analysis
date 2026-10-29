import React, { Suspense, useEffect, useState } from 'react';
import { Loader2, Radar } from 'lucide-react';

import { dashboardApi, type DashboardCapabilities } from '../../api/dashboard';
import { useOptionalReasoningHub } from '../../contexts/ReasoningHubContext';
import { useInViewport } from '../../hooks/useInViewport';
import { useCrawlerStore } from '../../stores/crawlerStore';
import { DashboardCrawlerConsole } from './DashboardCrawlerConsole';
import { DashboardOhlcForecastPanel } from './DashboardOhlcForecastPanel';
import { DashboardWeeklyReportPanel } from './DashboardWeeklyReportPanel';
import { uiText } from '../../i18n/translate';

const DEFAULT_CODE = 'SH000001';

export interface AgentDashboardInsightsProps {
  className?: string;
  /**
   * 「天气」页签内容（大盘天气雷达 + 系统控制中心），由首页注入。
   * 这样研判中枢不直连天气数据链路，天气卡片的可见性/刷新仍由首页控制。
   */
  weatherSlot?: React.ReactNode;
}

type HubTabId = 'weather' | 'premarket' | 'weekly' | 'forecast' | 'crawler' | 'signals';

const HUB_TABS: ReadonlyArray<{ id: HubTabId; label: string }> = [
  { id: 'weather', label: '天气' },
  { id: 'premarket', label: '盘前' },
  { id: 'weekly', label: '周报' },
  { id: 'forecast', label: '四价' },
  { id: 'crawler', label: '蜘蛛' },
  { id: 'signals', label: '信号' },
];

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
  <div className="h-24 animate-pulse rounded-xl border border-border/45 bg-background/25" />
);

/**
 * 实时推理中枢：把大盘天气、个股周报、OHLC 四价预测与蜘蛛调度收进同一张卡。
 *
 * - 顶部只有一个标的输入，四块共用同一份取数口径；
 * - 一条页签、一次只展开一块：切到哪块才挂载哪块，避免首屏同时打四个接口；
 * - 能力开关由 `GET /dashboard/capabilities` 下发，停用的模块只显示停用说明；
 * - 手动刷新 / 采集动作登记到推理中枢流水（`pushEvent`），便于和其它模块对齐。
 */
export const AgentDashboardInsights: React.FC<AgentDashboardInsightsProps> = ({
  className,
  weatherSlot,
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

  const onActivity = (title: string, detail: string) => {
    pushEvent?.(title, detail);
  };

  return (
    <div
      ref={wrapRef}
      data-testid="agent-dashboard-insights"
      className={`mb-1.5 w-full rounded-xl border border-border/45 bg-background/40 px-2 py-1.5 backdrop-blur-sm ${className ?? ''}`}
    >
      {/* 标题、标的输入与页签同处一行：标的代码只在输入框里出现一次，
          页签不再单独占一整行，中枢卡首屏高度少一行。窄屏时按 gap 自然换行。 */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Radar className="h-3.5 w-3.5 flex-shrink-0 text-primary" />
        <h2 className="text-[13px] font-semibold leading-none text-foreground">{uiText('auto.components.532')}</h2>
        <form
          className="flex items-center gap-1"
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
            aria-label={uiText('auto.components.533')}
            placeholder={uiText('auto.components.534')}
            className="w-28 rounded-md border border-border/50 bg-background/40 px-1.5 py-0.5 font-mono text-[11px] text-foreground outline-none focus:border-primary/50"
          />
          <button
            type="submit"
            className="rounded-md border border-border/50 px-1.5 py-0.5 text-[10px] text-muted-foreground hover:border-primary/50 hover:text-foreground"
          >
            {uiText('auto.components.535')}
          </button>
        </form>
        {capsError ? (
          <span className="text-[10px] text-muted-foreground">{uiText('auto.components.536')}</span>
        ) : null}
        {!capabilities && !capsError ? (
          <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />
        ) : null}

        <div
          role="tablist"
          aria-label={uiText('auto.components.537')}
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
                className={`rounded-md border px-1.5 py-0.5 text-[10px] transition-colors ${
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
        <div role="tabpanel" data-testid="agent-hub-tabpanel" className="mt-1">
          {activeTab === 'weather' ? (
            weatherSlot ?? (
              <p className="text-[10px] text-muted-foreground">{uiText('auto.components.538')}</p>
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
        </div>
      ) : (
        <div className="mt-1 h-24 animate-pulse rounded-xl border border-border/45 bg-background/25" />
      )}

      {!weatherEnabled ? (
        <p className="mt-1 text-[10px] text-muted-foreground">
          {uiText('auto.components.539')}
        </p>
      ) : null}
    </div>
  );
};
