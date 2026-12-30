import { useEffect, useState } from 'react';
import type React from 'react';
import useSWR from 'swr';
import { RefreshCw } from 'lucide-react';
import { ErrorBoundary } from '../../components/common/ErrorBoundary';
import { simApi } from '../../api/sim';
import { cn } from '../../utils/cn';
import type { MarketReviewPayload, ReportLanguage } from '../../types/analysis';
import type { useSmartVisibility } from '../../hooks/useSmartVisibility';
import {
  AccumMonitorPanel,
  DashboardNewStockStrip,
  FourPriceRankPanel,
  IndustryForceGalaxyPanel,
  IntradayWatchPanel,
  PredictionDeviationGuardPanel,
  LatestScreeningPanel,
  MarketForceMapPanel,
  MarketQuantPanel,
  MarketReviewReportView,
  MultiStockMonitorPanel,
  PreMarketAnalysisPanel,
  SimFollowPanel,
  T0WatchlistPanel,
  TradingMonitorPanel,
  prefetchIndustryForceGalaxyPanel,
  prefetchMarketForceMapPanel,
} from './lazyHomePanels';
import { prefetchT0Console } from './prefetchT0Console';
import { ModuleCollapse } from './homeConsoleUi';
import { uiText } from '../../i18n/translate';

/**
 * 「多股盯盘」页签的账号绑定：面板的持仓列需要模拟账户 id。
 * 与 FundManagementPanel 共用 'sim-account' SWR key，只有本页签首次挂载时才取号。
 */
const ConsoleMultiStockMonitorPanel: React.FC = () => {
  const { data: account } = useSWR('sim-account', () => simApi.getAccount(), {
    revalidateOnFocus: false,
    shouldRetryOnError: false,
  });
  return <MultiStockMonitorPanel accountId={account?.id ?? null} />;
};

/**
 * 「跟随交易」页签：与四价强弱榜同款卡片外壳（标题 + 账户徽标 + 刷新），
 * 面板本体复用模拟交易页的 SimFollowPanel，共用 'sim-account' 账户。
 */
const ConsoleFollowPanel: React.FC = () => {
  const { data: account, isValidating, mutate } = useSWR('sim-account', () => simApi.getAccount(), {
    revalidateOnFocus: false,
    shouldRetryOnError: false,
  });
  const [refreshToken, setRefreshToken] = useState(0);
  return (
    <div className="dashboard-card p-2.5 md:p-3" data-testid="console-follow-panel">
      <div className="flex items-center gap-2">
        <span className="min-w-0 truncate text-sm font-bold text-foreground">{uiText('auto.pages.738')}</span>
        <span className="shrink-0 rounded border border-border/50 bg-surface/40 px-1.5 py-0.5 font-mono text-caption text-muted-text">
          {account?.id ? `模拟账户 #${account.id}` : uiText('auto.pages.739')}
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={() => {
              setRefreshToken((value) => value + 1);
              void mutate();
            }}
            aria-label={uiText('auto.pages.740')}
            className="rounded-md border border-border/50 bg-background/60 p-1 text-muted-text transition-colors hover:text-foreground"
          >
            <RefreshCw className={cn('h-3 w-3', isValidating && 'animate-spin')} />
          </button>
        </div>
      </div>
      <div className="mt-2">
        {account?.id ? (
          <SimFollowPanel
            accountId={account.id}
            onChanged={() => { void mutate(); }}
            refreshToken={refreshToken}
          />
        ) : (
          <p className="rounded-xl border border-border/60 bg-background/35 p-4 text-center text-xs text-muted-text">
            {uiText('auto.pages.741')}
          </p>
        )}
      </div>
    </div>
  );
};

/**
 * 行业势力图渲染开关：true = 新版 Canvas 聚类星系图，false = 旧版 SVG 环形图。
 * 当前回退到旧版（保留新版实现，后续按原版布局风格在原组件上优化）。
 */
const USE_GALAXY_FORCE_MAP = false;

type VisibilityState = ReturnType<typeof useSmartVisibility>;

export interface ConsolePanelStackProps {
  activeConsoleTab: string;
  consoleStockCode: string;
  consoleStockName: string;
  onSelectStock: (code: string, name?: string) => void | Promise<void>;
  tabActivated: (id: string) => boolean;
  setConsoleModuleRef: (id: string) => (node: HTMLDivElement | null) => void;
  setT0Section: (node: HTMLDivElement | null) => void;
  isStockTracked: (code: string) => boolean;
  preMarketVis: VisibilityState;
  screeningVis: VisibilityState;
  t0Vis: VisibilityState;
  /** 大盘复盘的实时内容（来自复盘任务轮询），与历史报告共用同一视图 */
  marketReviewContent?: string;
  marketReviewPayload?: MarketReviewPayload | null;
  marketReviewLanguage?: ReportLanguage;
}

/**
 * Owns the mutually exclusive console tab panels. Every non-initial panel is
 * mounted only after its tab has been activated at least once.
 */
export const ConsolePanelStack: React.FC<ConsolePanelStackProps> = ({
  activeConsoleTab,
  consoleStockCode,
  consoleStockName,
  onSelectStock,
  tabActivated,
  setConsoleModuleRef,
  setT0Section,
  isStockTracked,
  preMarketVis,
  screeningVis,
  t0Vis,
  marketReviewContent,
  marketReviewPayload,
  marketReviewLanguage = 'zh',
}) => {
  const selectedStockCode = consoleStockCode && consoleStockCode !== 'MARKET'
    ? consoleStockCode
    : undefined;

  useEffect(() => {
    // 「行业势力图」是懒加载面板：chunk 70.4KB JS + 62.8KB CSS（br 后 20.2KB + 9.9KB），
    // 点开 tab 才开始下载，在 10~40KB/s 的链路上光这一项就要 1~4s，比接口本身还贵。
    // 「T+0监控」同理（chunk 56KB + 多个依赖模块）。首页渲染完成后利用空闲时间
    // 各预热一次，点开 tab 时就只剩已缓存的接口请求。
    if (typeof window === 'undefined') return undefined;
    const prefetchIndustry = USE_GALAXY_FORCE_MAP
      ? prefetchIndustryForceGalaxyPanel
      : prefetchMarketForceMapPanel;
    const prefetch = () => {
      prefetchIndustry();
      prefetchT0Console();
    };
    if (typeof window.requestIdleCallback === 'function') {
      const idleId = window.requestIdleCallback(prefetch, { timeout: 5000 });
      return () => window.cancelIdleCallback?.(idleId);
    }
    const timer = window.setTimeout(prefetch, 3000);
    return () => window.clearTimeout(timer);
  }, []);

  return (
    <>
      {/* 已移除不可达的 'sector'（板块方向）与 'zhuang'（全善庄）死面板：
          SectorHeatmap 由 SystemControlCenter 展示，AllGoodZhuangPanel 在
          PreMarketAnalysisPanel 内渲染；这两个 id 不在 CONSOLE_TABS 中，也没有任何入口激活。 */}
      {activeConsoleTab === 'industry' ? (
        <div
          ref={setConsoleModuleRef('industry')}
          id="console-tabpanel-industry"
          role="tabpanel"
          aria-labelledby="console-tabpanel-tab-industry"
          className="mb-2"
        >
          <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">行业势力图加载失败</div>}>
            {/* 统一的数据测试钩子：新旧两版实现共用，避免测试与外部依赖随实现切换而漂移 */}
            <div data-testid="industry-force-map-frame">
              {USE_GALAXY_FORCE_MAP ? (
                <IndustryForceGalaxyPanel
                  selectedStockCode={selectedStockCode}
                  selectedStockName={consoleStockName || undefined}
                  onSelectStock={onSelectStock}
                />
              ) : (
                <MarketForceMapPanel
                  selectedStockCode={selectedStockCode}
                  selectedStockName={consoleStockName || undefined}
                  onSelectStock={onSelectStock}
                />
              )}
            </div>
          </ErrorBoundary>
        </div>
      ) : null}

      <ModuleCollapse name="four-price-rank" visible={activeConsoleTab === 'four-price-rank'}>
        <div
          id="console-tabpanel-four-price-rank"
          role="tabpanel"
          aria-labelledby="console-tabpanel-tab-four-price-rank"
          className="mb-2 transition-all duration-300 ease-in-out"
        >
          <FourPriceRankPanel onSelectStock={onSelectStock} />
        </div>
      </ModuleCollapse>

      <ModuleCollapse name="trading-monitor" visible={activeConsoleTab === 'trading-monitor'}>
        <div
          id="console-tabpanel-trading-monitor"
          role="tabpanel"
          aria-labelledby="console-tabpanel-tab-trading-monitor"
          className="mb-2 transition-all duration-300 ease-in-out"
        >
          <TradingMonitorPanel onSelectStock={onSelectStock} />
        </div>
        <div className="mb-2 transition-all duration-300 ease-in-out">
          <AccumMonitorPanel
            onSelectStock={onSelectStock}
            active={activeConsoleTab === 'trading-monitor'}
          />
        </div>
      </ModuleCollapse>

      <ModuleCollapse name="follow" visible={activeConsoleTab === 'follow'}>
        {tabActivated('follow') ? (
          <div
            ref={setConsoleModuleRef('follow')}
            id="console-tabpanel-follow"
            role="tabpanel"
            aria-labelledby="console-tabpanel-tab-follow"
            className="mb-2 transition-all duration-300 ease-in-out"
          >
            <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">跟随交易加载失败</div>}>
              <ConsoleFollowPanel />
            </ErrorBoundary>
          </div>
        ) : null}
      </ModuleCollapse>

      <ModuleCollapse
        name="pre-market"
        visible={activeConsoleTab === 'pre-market' && preMarketVis.visible}
      >
        {tabActivated('pre-market') ? (
          <div
            ref={setConsoleModuleRef('pre-market')}
            id="console-tabpanel-pre-market"
            role="tabpanel"
            aria-labelledby="console-tabpanel-tab-pre-market"
            className="mb-2 transition-all duration-300 ease-in-out"
          >
            <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">开盘前市场研判加载失败</div>}>
              <PreMarketAnalysisPanel
                visibilityMode={preMarketVis.mode}
                onToggleVisibility={preMarketVis.togglePin}
                onSelectStock={onSelectStock}
              />
            </ErrorBoundary>
          </div>
        ) : null}
      </ModuleCollapse>

      <ModuleCollapse
        name="screening"
        visible={activeConsoleTab === 'screening' && screeningVis.visible}
      >
        {tabActivated('screening') ? (
          <div
            ref={setConsoleModuleRef('screening')}
            id="console-tabpanel-screening"
            role="tabpanel"
            aria-labelledby="console-tabpanel-tab-screening"
            className="mb-2 flex flex-col gap-2 transition-all duration-300 ease-in-out"
          >
            <DashboardNewStockStrip />
            <LatestScreeningPanel
              onSelectStock={onSelectStock}
              visible={activeConsoleTab === 'screening' && screeningVis.visible}
              visibilityMode={screeningVis.mode}
              onToggleVisibility={screeningVis.togglePin}
            />
          </div>
        ) : null}
      </ModuleCollapse>

      <ModuleCollapse name="t0" visible={activeConsoleTab === 't0' && t0Vis.visible}>
        {tabActivated('t0') ? (
          <div
            ref={(node) => {
              setT0Section(node);
              setConsoleModuleRef('t0')(node);
            }}
            id="console-tabpanel-t0"
            role="tabpanel"
            aria-labelledby="console-tabpanel-tab-t0"
            className="mb-2 flex flex-col gap-3 transition-all duration-300 ease-in-out"
          >
            <T0WatchlistPanel
              onSelectStock={onSelectStock}
              isTracked={isStockTracked}
              visible={activeConsoleTab === 't0' && t0Vis.visible}
              visibilityMode={t0Vis.mode}
              onToggleVisibility={t0Vis.togglePin}
            />
          </div>
        ) : null}
      </ModuleCollapse>

      <ModuleCollapse name="intraday" visible={activeConsoleTab === 'intraday'}>
        {tabActivated('intraday') ? (
          <div
            ref={setConsoleModuleRef('intraday')}
            id="console-tabpanel-intraday"
            role="tabpanel"
            aria-labelledby="console-tabpanel-tab-intraday"
            className="mb-2 transition-all duration-300 ease-in-out"
          >
            <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">分钟级动态预测加载失败</div>}>
              <IntradayWatchPanel
                onSelectStock={onSelectStock}
                visible={activeConsoleTab === 'intraday'}
              />
              <PredictionDeviationGuardPanel
                className="mt-2"
                onSelectStock={onSelectStock}
                visible={activeConsoleTab === 'intraday'}
              />
            </ErrorBoundary>
          </div>
        ) : null}
      </ModuleCollapse>

      <ModuleCollapse name="quant" visible={activeConsoleTab === 'quant'}>
        {tabActivated('quant') ? (
          <div
            ref={setConsoleModuleRef('quant')}
            id="console-tabpanel-quant"
            role="tabpanel"
            aria-labelledby="console-tabpanel-tab-quant"
            className="mb-2 transition-all duration-300 ease-in-out"
          >
            <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">全市场量化雷达加载失败</div>}>
              <MarketQuantPanel onSelectStock={onSelectStock} />
            </ErrorBoundary>
          </div>
        ) : null}
      </ModuleCollapse>

      <ModuleCollapse name="multi-monitor" visible={activeConsoleTab === 'multi-monitor'}>
        {tabActivated('multi-monitor') ? (
          <div
            ref={setConsoleModuleRef('multi-monitor')}
            id="console-tabpanel-multi-monitor"
            role="tabpanel"
            aria-labelledby="console-tabpanel-tab-multi-monitor"
            className="mb-2 transition-all duration-300 ease-in-out"
          >
            <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">多股盯盘加载失败</div>}>
              <ConsoleMultiStockMonitorPanel />
            </ErrorBoundary>
          </div>
        ) : null}
      </ModuleCollapse>

      {/* 大盘复盘与「开盘前研判」同属系统控制中心的模块入口，面板与其他 TAB 互斥。
          这里按需挂载（切走即卸载），避免历史断言/滚动定位残留一份隐藏的复盘正文。 */}
      {activeConsoleTab === 'review' ? (
        <div ref={setConsoleModuleRef('review')} data-testid="market-review-panel" className="mb-2 animate-fade-in">
          <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">大盘复盘加载失败</div>}>
            {marketReviewContent || marketReviewPayload ? (
              <MarketReviewReportView
                content={marketReviewContent || undefined}
                payload={marketReviewPayload}
                reportLanguage={marketReviewLanguage}
                className="shadow-soft-card"
              />
            ) : (
              <p className="rounded-xl border border-border/60 bg-card p-4 text-center text-xs text-muted-text">
                {uiText('auto.pages.665')}
              </p>
            )}
          </ErrorBoundary>
        </div>
      ) : null}
    </>
  );
};
