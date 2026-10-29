import { useEffect } from 'react';
import type React from 'react';
import useSWR from 'swr';
import { ErrorBoundary } from '../../components/common/ErrorBoundary';
import { simApi } from '../../api/sim';
import type { MarketReviewPayload, ReportLanguage, SectorRankings } from '../../types/analysis';
import type { useSmartVisibility } from '../../hooks/useSmartVisibility';
import {
  AllGoodZhuangPanel,
  IntradayWatchPanel,
  MarketReviewReportView,
  MultiStockMonitorPanel,
  PreMarketAnalysisPanel,
  SectorHeatmap,
  T0TradingPredictionDock,
  T0WatchlistPanel,
} from './lazyHomePanels';
import { prefetchT0Console } from './prefetchT0Console';
import { ModuleCollapse } from './homeConsoleUi';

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

type VisibilityState = ReturnType<typeof useSmartVisibility>;

export interface ConsolePanelStackProps {
  activeConsoleTab: string;
  marketSectors?: SectorRankings;
  onSelectStock: (code: string, name?: string) => void | Promise<void>;
  tabActivated: (id: string) => boolean;
  setConsoleModuleRef: (id: string) => (node: HTMLDivElement | null) => void;
  setT0Section: (node: HTMLDivElement | null) => void;
  isStockTracked: (code: string) => boolean;
  preMarketVis: VisibilityState;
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
  onSelectStock,
  tabActivated,
  setConsoleModuleRef,
  setT0Section,
  isStockTracked,
  preMarketVis,
  t0Vis,
  marketReviewContent,
  marketReviewPayload,
  marketReviewLanguage = 'zh',
}) => {
  useEffect(() => {
    // 「T+0监控」是懒加载面板（chunk 56KB + 多个依赖模块），点开 tab 才开始下载，
    // 在 10~40KB/s 的链路上这一段就是「点开转圈」的主因。首页渲染完成后利用空闲时间
    // 预热一次，点开 tab 时就只剩已缓存的接口请求。
    // （行业势力图已并入实时推理中枢，其 chunk 预热由中枢自己负责。）
    if (typeof window === 'undefined') return undefined;
    const prefetch = () => {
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

      {activeConsoleTab === 'zhuang' ? (
        <div ref={setConsoleModuleRef('zhuang')} className="mb-2">
          <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">全善庄名单加载失败</div>}>
            <AllGoodZhuangPanel onSelectStock={onSelectStock} />
          </ErrorBoundary>
        </div>
      ) : null}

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
            {/* 原「T+0预测」独立页签并入本页签：预测与盯盘矩阵共用同一批标的 */}
            <T0TradingPredictionDock
              onSelectStock={onSelectStock}
              visible={activeConsoleTab === 't0'}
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
                暂无大盘复盘结果，点击「大盘复盘」发起一次复盘后查看。
              </p>
            )}
          </ErrorBoundary>
        </div>
      ) : null}
    </>
  );
};
