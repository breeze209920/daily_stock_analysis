import { useEffect } from 'react';
import type React from 'react';
import { ErrorBoundary } from '../../components/common/ErrorBoundary';
import type { SectorRankings } from '../../types/analysis';
import type { useSmartVisibility } from '../../hooks/useSmartVisibility';
import {
  AllGoodZhuangPanel,
  FourPriceRankPanel,
  FundManagementPanel,
  IndustryForceGalaxyPanel,
  IntradayWatchPanel,
  LatestScreeningPanel,
  MarketForceMapPanel,
  MarketQuantPanel,
  PreMarketAnalysisPanel,
  SectorHeatmap,
  T0TradingPredictionDock,
  T0WatchlistPanel,
  prefetchIndustryForceGalaxyPanel,
  prefetchMarketForceMapPanel,
} from './lazyHomePanels';
import { prefetchT0Console } from './prefetchT0Console';
import { ModuleCollapse } from './homeConsoleUi';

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
  fundVis: VisibilityState;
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
  fundVis,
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
                暂无板块数据，完成一次大盘复盘后查看。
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
          <div ref={setConsoleModuleRef('screening')} className="mb-2 transition-all duration-300 ease-in-out">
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

      <ModuleCollapse name="t0-prediction" visible={activeConsoleTab === 't0-prediction'}>
        {tabActivated('t0-prediction') ? (
          <div ref={setConsoleModuleRef('t0-prediction')} className="mb-2 transition-all duration-300 ease-in-out">
            <T0TradingPredictionDock
              onSelectStock={onSelectStock}
              visible={activeConsoleTab === 't0-prediction'}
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

      <ModuleCollapse
        name="fund-management"
        visible={activeConsoleTab === 'fund' && fundVis.visible}
      >
        {tabActivated('fund') ? (
          <div ref={setConsoleModuleRef('fund')} className="mb-2 transition-all duration-300 ease-in-out">
            <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">资金管理模块加载失败</div>}>
              <FundManagementPanel
                onSelectStock={onSelectStock}
                visible={fundVis.visible}
                visibilityMode={fundVis.mode as 'auto' | 'pinned'}
                onToggleVisibility={fundVis.togglePin}
              />
            </ErrorBoundary>
          </div>
        ) : null}
      </ModuleCollapse>
    </>
  );
};
