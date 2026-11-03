import { useEffect } from 'react';
import type React from 'react';
import useSWR from 'swr';
import { ErrorBoundary } from '../../components/common/ErrorBoundary';
import { simApi } from '../../api/sim';
import type { MarketReviewPayload, ReportLanguage, SectorRankings } from '../../types/analysis';
import type { useSmartVisibility } from '../../hooks/useSmartVisibility';
import {
  AllGoodZhuangPanel,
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
  SectorHeatmap,
  T0WatchlistPanel,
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
 * 行业势力图渲染开关：true = 新版 Canvas 聚类星系图，false = 旧版 SVG 环形图。
 * 当前回退到旧版（保留新版实现，后续按原版布局风格在原组件上优化）。
 */
const USE_GALAXY_FORCE_MAP = false;

type VisibilityState = ReturnType<typeof useSmartVisibility>;

export interface ConsolePanelStackProps {
  activeConsoleTab: string;
  marketSectors?: SectorRankings;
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
  marketSectors,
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
      {activeConsoleTab === 'sector' ? (
        <div ref={setConsoleModuleRef('sector')} className="mb-2">
          <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">板块方向加载失败</div>}>
            {marketSectors ? (
              <SectorHeatmap sectors={marketSectors} />
            ) : (
              <p className="rounded-xl border border-border/60 bg-card p-4 text-center text-xs text-muted-text">
                {uiText('auto.pages.664')}
              </p>
            )}
          </ErrorBoundary>
        </div>
      ) : null}

      {activeConsoleTab === 'industry' ? (
        <div ref={setConsoleModuleRef('industry')} className="mb-2">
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

      {activeConsoleTab === 'zhuang' ? (
        <div ref={setConsoleModuleRef('zhuang')} className="mb-2">
          <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">全善庄名单加载失败</div>}>
            <AllGoodZhuangPanel onSelectStock={onSelectStock} />
          </ErrorBoundary>
        </div>
      ) : null}

      <ModuleCollapse name="four-price-rank" visible={activeConsoleTab === 'four-price-rank'}>
        <div className="mb-2 transition-all duration-300 ease-in-out">
          <FourPriceRankPanel onSelectStock={onSelectStock} />
        </div>
      </ModuleCollapse>

      <ModuleCollapse
        name="pre-market"
        visible={activeConsoleTab === 'pre-market' && preMarketVis.visible}
      >
        {tabActivated('pre-market') ? (
          <div ref={setConsoleModuleRef('pre-market')} className="mb-2 transition-all duration-300 ease-in-out">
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
          <div ref={setConsoleModuleRef('intraday')} className="mb-2 transition-all duration-300 ease-in-out">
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
          <div ref={setConsoleModuleRef('quant')} className="mb-2 transition-all duration-300 ease-in-out">
            <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">全市场量化雷达加载失败</div>}>
              <MarketQuantPanel onSelectStock={onSelectStock} />
            </ErrorBoundary>
          </div>
        ) : null}
      </ModuleCollapse>

      <ModuleCollapse name="multi-monitor" visible={activeConsoleTab === 'multi-monitor'}>
        {tabActivated('multi-monitor') ? (
          <div ref={setConsoleModuleRef('multi-monitor')} className="mb-2 transition-all duration-300 ease-in-out">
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
