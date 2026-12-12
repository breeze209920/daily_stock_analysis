import {
  lazy,
  Suspense,
  type ComponentProps,
  type ComponentType,
  type ReactNode,
} from 'react';
import { uiText } from '../../i18n/translate';

/**
 * Registry for homepage panels that are not required by the initial workspace.
 * Keeping lazy registration here prevents the page orchestrator from importing
 * chart, report, and simulation dependency graphs during the first render.
 */
export const HomePanelSkeleton: React.FC<{ minHeight?: number }> = ({
  minHeight = 180,
}) => (
  <div
    role="status"
    aria-label={uiText('auto.pages.678')}
    className="animate-pulse rounded-xl border border-border/45 bg-background/25 p-3"
    style={{ minHeight }}
  >
    <div className="mb-3 flex items-center justify-between gap-3">
      <div className="h-4 w-32 rounded bg-hover/80" />
      <div className="h-4 w-16 rounded bg-hover/60" />
    </div>
    <div className="grid gap-2 sm:grid-cols-3">
      <div className="h-20 rounded-lg bg-background/70" />
      <div className="h-20 rounded-lg bg-background/70" />
      <div className="h-20 rounded-lg bg-background/70" />
    </div>
    <div className="mt-3 h-6 w-3/4 rounded bg-background/60" />
  </div>
);

export function lazyHomePanel<C extends ComponentType<any>>(
  loader: () => Promise<{ default: C }>,
  options: { minHeight?: number } = {},
): C {
  const Lazy = lazy(loader);
  const LazyHomePanel = (props: ComponentProps<C>) => {
    return (
      <Suspense
        fallback={<HomePanelSkeleton minHeight={options.minHeight} />}
      >
        <Lazy {...props} />
      </Suspense>
    );
  };
  return LazyHomePanel as unknown as C;
}

export const FourPriceRankPanel = lazyHomePanel(() =>
  import('../../components/dashboard/FourPriceRankPanel').then((m) => ({
    default: m.FourPriceRankPanel,
  })), { minHeight: 240 });

export const TradingMonitorPanel = lazyHomePanel(() =>
  import('../../components/dashboard/TradingMonitorPanel').then((m) => ({
    default: m.TradingMonitorPanel,
  })), { minHeight: 240 });

export const AllGoodZhuangPanel = lazyHomePanel(() =>
  import('../../components/dashboard/AllGoodZhuangPanel').then((m) => ({
    default: m.AllGoodZhuangPanel,
  })));

export const FundManagementPanel = lazyHomePanel(() =>
  import('../../components/dashboard/FundManagementPanel').then((m) => ({
    default: m.FundManagementPanel,
  })));

const loadMarketForceMapPanel = () =>
  import('../../components/dashboard/MarketForceMapPanelTemplate').then((m) => ({
    default: m.MarketForceMapPanel,
  }));

export const MarketForceMapPanel = lazyHomePanel(loadMarketForceMapPanel);

/**
 * 预热「行业势力图」面板 chunk。
 *
 * 该面板是懒加载的：实测 chunk 70.4KB JS + 62.8KB CSS（br 后 20.2KB + 9.9KB），
 * 只有点开 tab 才开始下载，在 10~40KB/s 的链路上光这一项就要 1~4s，比接口本身
 * （br 21.6KB）还贵。首页空闲时预热一次，点开 tab 时就只剩已缓存的接口请求。
 */
export const prefetchMarketForceMapPanel = (): void => {
  void loadMarketForceMapPanel().catch(() => {
    /* 预取失败不影响之后的按需加载 */
  });
};

/**
 * 新版「行业势力图」：Canvas 聚类星系图（缩放/平移/拖拽回弹/展开动画）。
 * 旧的 SVG 版 MarketForceMapPanel 保留，由 ConsolePanelStack 里的开关一键回退。
 */
const loadIndustryForceGalaxyPanel = () =>
  import('../../components/dashboard/IndustryForceGalaxyPanel').then((m) => ({
    default: m.IndustryForceGalaxyPanel,
  }));

export const IndustryForceGalaxyPanel = lazyHomePanel(loadIndustryForceGalaxyPanel);

/** 同上，只是预热新版 Canvas 面板（ConsolePanelStack 的开关切到新版时才用）。 */
export const prefetchIndustryForceGalaxyPanel = (): void => {
  void loadIndustryForceGalaxyPanel().catch(() => {
    /* 预取失败不影响之后的按需加载 */
  });
};

export const LatestScreeningPanel = lazyHomePanel(() =>
  import('../../components/dashboard/LatestScreeningPanel').then((m) => ({
    default: m.LatestScreeningPanel,
  })));

export const DashboardNewStockStrip = lazyHomePanel(() =>
  import('../../components/dashboard/DashboardNewStockStrip').then((m) => ({
    default: m.DashboardNewStockStrip,
  })));

export const IntradayWatchPanel = lazyHomePanel(() =>
  import('../../components/dashboard/IntradayWatchPanel').then((m) => ({
    default: m.IntradayWatchPanel,
  })));

export const PredictionDeviationGuardPanel = lazyHomePanel(() =>
  import('../../components/dashboard/PredictionDeviationGuardPanel').then((m) => ({
    default: m.PredictionDeviationGuardPanel,
  })), { minHeight: 160 });

export const MarketQuantPanel = lazyHomePanel(() =>
  import('../../components/dashboard/MarketQuantPanel').then((m) => ({
    default: m.MarketQuantPanel,
  })));

export const PreMarketAnalysisPanel = lazyHomePanel(() =>
  import('../../components/dashboard/PreMarketAnalysisPanel').then((m) => ({
    default: m.PreMarketAnalysisPanel,
  })));

export const SectorHeatmap = lazyHomePanel(() =>
  import('../../components/dashboard/SectorHeatmap').then((m) => ({
    default: m.SectorHeatmap,
  })));

export const SystemControlCenter = lazyHomePanel(() =>
  import('../../components/dashboard/SystemControlCenter').then((m) => ({
    default: m.SystemControlCenter,
  })));

const loadT0WatchlistPanel = () =>
  import('../../components/dashboard/T0WatchlistPanel').then((m) => ({
    default: m.T0WatchlistPanel,
  }));

export const T0WatchlistPanel = lazyHomePanel(loadT0WatchlistPanel);

/**
 * 预热「T+0监控」面板 chunk。
 *
 * 该面板连带 kline / jiayiScore / alerts / lockedStocks / vendor-motion 等依赖，
 * 点开 tab 才开始下载；在慢链路上这一段就是「点开转圈」的主因。首页空闲时以及
 * 鼠标移到 tab 上时提前拉一次，点开时只剩接口数据等待。
 */
export const prefetchT0WatchlistPanel = (): void => {
  void loadT0WatchlistPanel().catch(() => {
    /* 预取失败不影响之后的按需加载 */
  });
};

const loadMultiStockMonitorPanel = () =>
  import('../../components/sim/MultiStockMonitorPanel').then((m) => ({
    default: m.MultiStockMonitorPanel,
  }));

/** 首页「多股盯盘」页签：图表体系较重，与 /sim 页共用同一懒加载入口。 */
export const MultiStockMonitorPanel = lazyHomePanel(loadMultiStockMonitorPanel, {
  minHeight: 320,
});

/** 悬停 / 首屏空闲时预热多股盯盘 chunk，避免首次点开等待下载。 */
export const prefetchMultiStockMonitorPanel = (): void => {
  void loadMultiStockMonitorPanel().catch(() => {
    /* 预取失败不影响之后的按需加载 */
  });
};

/** 首页「跟随交易」页签：复用模拟交易页的跟随面板，随页签按需加载。 */
const loadSimFollowPanel = () =>
  import('../../components/sim/SimFollowPanel').then((m) => ({ default: m.SimFollowPanel }));

export const SimFollowPanel = lazyHomePanel(loadSimFollowPanel, { minHeight: 320 });

/** 悬停 / 聚焦「跟随交易」页签时预热 chunk，避免首次点开等待下载。 */
export const prefetchSimFollowPanel = (): void => {
  void loadSimFollowPanel().catch(() => {
    /* 预取失败不影响之后的按需加载 */
  });
};

export const StockHistoryTrendDrawer = lazyHomePanel(() =>
  import('../../components/history/StockHistoryTrendDrawer').then((m) => ({
    default: m.StockHistoryTrendDrawer,
  })), { minHeight: 320 });

export const ReportMarkdownDrawer = lazyHomePanel(() =>
  import('../../components/report/ReportMarkdownDrawer').then((m) => ({
    default: m.ReportMarkdownDrawer,
  })), { minHeight: 320 });

export const MarketReviewReportView = lazyHomePanel(() =>
  import('../../components/report/MarketReviewReportView').then((m) => ({
    default: m.MarketReviewReportView,
  })), { minHeight: 320 });

export const ReportSummary = lazyHomePanel(() =>
  import('../../components/report/ReportSummary').then((m) => ({
    default: m.ReportSummary,
  })), { minHeight: 320 });

export const HomeOverlayBoundary: React.FC<{ children: ReactNode }> = ({ children }) => (
  <Suspense fallback={<HomePanelSkeleton minHeight={240} />}>
    {children}
  </Suspense>
);
