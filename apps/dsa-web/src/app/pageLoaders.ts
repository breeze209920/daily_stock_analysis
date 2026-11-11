import type React from 'react';

type PageModule = { default: React.ComponentType<any> };
type PageLoader = () => Promise<PageModule>;

const namedDefault = <T extends Record<string, unknown>, K extends keyof T>(
  loader: () => Promise<T>,
  exportName: K,
) => async (): Promise<PageModule> => {
  const module = await loader();
  return { default: module[exportName] as React.ComponentType<any> };
};

export const PAGE_LOADERS = {
  '/': () => import('../pages/HomePage'),
  '/chat': () => import('../pages/ChatPage'),
  '/portfolio': () => import('../pages/PortfolioPage'),
  '/decision-signals': () => import('../pages/DecisionSignalsPage'),
  '/screening': () => import('../pages/StockScreeningPage'),
  '/workflows': namedDefault(() => import('../pages/AgentWorkflowsPage'), 'AgentWorkflowsPage'),
  '/backtest': () => import('../pages/BacktestPage'),
  '/alerts': () => import('../pages/AlertsPage'),
  '/ipo': () => import('../pages/NewStockPage'),
  '/usage': () => import('../pages/TokenUsagePage'),
  '/playbook': () => import('../pages/TradingPlaybookPage'),
  '/grid': namedDefault(() => import('../pages/GridStrategyPage'), 'GridStrategyPage'),
  '/shadow-trading': () => import('../pages/ShadowTradingPage'),
  '/robot-dashboard': namedDefault(() => import('../pages/RobotDashboardPage'), 'RobotDashboardPage'),
  '/server-files': namedDefault(() => import('../pages/ServerFilesPage'), 'ServerFilesPage'),
  '/trading-platform': () => import('../pages/TradingPlatformPage'),
  '/sim': () => import('../pages/SimTradingPage'),
  '/tools': () => import('../pages/ToolsPage'),
  '/notepad': () => import('../pages/NotepadPage'),
  '/settings': () => import('../pages/SettingsPage'),
  // 禅静室：导航里登记的 4 个入口必须与路由表同源，否则 navigation.test 会判定为死链
  '/sanctum/seats': () => import('../pages/sanctum/SanctumSeatsPage'),
  '/sanctum/workbench': () => import('../pages/sanctum/SanctumWorkbenchPage'),
  // review 页面尚未落地，先复用 404 占位，避免导航指向不存在的路由
  '/sanctum/review': () => import('../pages/NotFoundPage'),
  '/sanctum/hub': () => import('../pages/sanctum/SanctumHubPage'),
  '/force-map-preview': namedDefault(() => import('../pages/ForceMapPreviewPage'), 'ForceMapPreviewPage'),
} satisfies Record<string, PageLoader>;

export type AppPagePath = keyof typeof PAGE_LOADERS;

const prefetchedPages = new Map<AppPagePath, Promise<PageModule>>();

export function prefetchRoute(path: string): void {
  if (!(path in PAGE_LOADERS)) return;
  const route = path as AppPagePath;
  if (!prefetchedPages.has(route)) {
    prefetchedPages.set(route, PAGE_LOADERS[route]().catch((error) => {
      prefetchedPages.delete(route);
      throw error;
    }));
  }
  void prefetchedPages.get(route)?.catch(() => undefined);
}
