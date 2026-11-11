import type React from 'react';
import { lazy, useEffect } from 'react';
import { BrowserRouter as Router, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { ApiErrorAlert, Shell, GlobalAlertModal, GlobalTaskWatcher } from './components/common';
import {
  PageLoadingFallback,
  RouteOutletBoundary,
  StandaloneRouteBoundary,
} from './components/layout/RouteBoundary';
import { AuthProvider, useAuth } from './contexts/AuthContext';
import { UiLanguageProvider, useUiLanguage } from './contexts/UiLanguageContext';
import { useAgentChatStore } from './stores/agentChatStore';
import { DebugConsole } from './components/common/DebugConsole';
import { MessageContainer } from './components/common/Message';
import { DataTooltipProvider } from './components/common/DataTooltipProvider';
import { WebBrowserDeviceNotice } from './components/tasks/WebBrowserDeviceNotice';
import { DeferredGlobalWidgets } from './components/layout/DeferredGlobalWidgets';
import { GlobalFloatingToolbar } from './components/layout/GlobalFloatingToolbar';
import { ReasoningHubProvider } from './contexts/ReasoningHubContext';
import { useSyncManager } from './hooks/useSyncManager';
import { useActivityTracker } from './hooks/useActivityTracker';
import { PAGE_LOADERS, prefetchRoute } from './app/pageLoaders';
import './App.css';

const CHUNK_RELOAD_KEY = 'dsa:route-chunk-reload-at';
const CHUNK_RELOAD_COOLDOWN_MS = 30_000;

const lazyPage = (loader: () => Promise<{ default: React.ComponentType<any> }>) => lazy(async () => {
  try {
    return await loader();
  } catch (error) {
    if (typeof window !== 'undefined') {
      const now = Date.now();
      const lastReloadAt = Number(window.sessionStorage.getItem(CHUNK_RELOAD_KEY) || '0');
      if (!Number.isFinite(lastReloadAt) || now - lastReloadAt > CHUNK_RELOAD_COOLDOWN_MS) {
        window.sessionStorage.setItem(CHUNK_RELOAD_KEY, String(now));
        window.location.reload();
        return await new Promise<never>(() => undefined);
      }
    }
    throw error;
  }
});

const HomePage = lazyPage(PAGE_LOADERS['/']);
// The root route is the product entry screen. Start its lazy chunk in parallel
// with the app shell, while preserving route-level code splitting for every
// other page and for all secondary homepage modules.
if (typeof window !== 'undefined' && window.location.pathname === '/') {
  prefetchRoute('/');
}
const BacktestPage = lazyPage(PAGE_LOADERS['/backtest']);
const SettingsPage = lazyPage(PAGE_LOADERS['/settings']);
const LoginPage = lazyPage(() => import('./pages/LoginPage'));
const NotFoundPage = lazyPage(() => import('./pages/NotFoundPage'));
// 禅静室 (Sanctum) —— 页面占位，侧边栏默认隐藏。
// 启用时把 SidebarNav.tsx 的 showSanctumNav 初始值改为 true。
const SanctumSeatsPage = lazyPage(() => import('./pages/sanctum/SanctumSeatsPage'));
const SanctumWorkbenchPage = lazyPage(() => import('./pages/sanctum/SanctumWorkbenchPage'));
const SanctumHubPage = lazyPage(() => import('./pages/sanctum/SanctumHubPage'));
const ChatPage = lazyPage(PAGE_LOADERS['/chat']);
const PortfolioPage = lazyPage(PAGE_LOADERS['/portfolio']);
const DecisionSignalsPage = lazyPage(PAGE_LOADERS['/decision-signals']);
const AlertsPage = lazyPage(PAGE_LOADERS['/alerts']);
const NewStockPage = lazyPage(PAGE_LOADERS['/ipo']);
const TokenUsagePage = lazyPage(PAGE_LOADERS['/usage']);
const StockScreeningPage = lazyPage(PAGE_LOADERS['/screening']);
const AgentWorkflowsPage = lazyPage(PAGE_LOADERS['/workflows']);
const TradingPlaybookPage = lazyPage(PAGE_LOADERS['/playbook']);
const ShadowTradingPage = lazyPage(PAGE_LOADERS['/shadow-trading']);
const RobotDashboardPage = lazyPage(PAGE_LOADERS['/robot-dashboard']);
const GridStrategyPage = lazyPage(PAGE_LOADERS['/grid']);
const ServerFilesPage = lazyPage(PAGE_LOADERS['/server-files']);
const TradingPlatformPage = lazyPage(PAGE_LOADERS['/trading-platform']);
const SimTradingPage = lazyPage(PAGE_LOADERS['/sim']);
const ToolsPage = lazyPage(PAGE_LOADERS['/tools']);
const NotepadPage = lazyPage(PAGE_LOADERS['/notepad']);
const ForceMapPreviewPage = lazyPage(PAGE_LOADERS['/force-map-preview']);

/** 全局筛选任务监听：仅登录后挂载，避免未登录时每 5s 轮询触发 401 风暴 */
const AuthAwareTaskWatcher: React.FC = () => {
  const { authEnabled, loggedIn, isLoading } = useAuth();
  if (isLoading || (authEnabled && !loggedIn)) return null;
  return <GlobalTaskWatcher />;
};

const SyncManager: React.FC<{ pathname: string }> = ({ pathname }) => {
  useSyncManager();
  const { track } = useActivityTracker();
  // 页面浏览自动埋点
  useEffect(() => {
    track({ activity_type: 'view_page', target: pathname, title: pathname });
  }, [pathname, track]);
  return null;
};

const resolveLoginRedirect = (search: string): string => {
  const rawRedirect = new URLSearchParams(search).get('redirect') ?? '';
  return rawRedirect.startsWith('/') && !rawRedirect.startsWith('//')
    ? rawRedirect
    : '/';
};

const AppContent: React.FC = () => {
  const location = useLocation();
  const { authEnabled, loggedIn, isLoading, loadError, refreshStatus } = useAuth();
  const { t } = useUiLanguage();

  useEffect(() => {
    useAgentChatStore.getState().setCurrentRoute(location.pathname);
  }, [location.pathname]);

  if (isLoading) {
    return <PageLoadingFallback />;
  }

  if (loadError) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-base px-4">
        <div className="w-full max-w-lg">
          <ApiErrorAlert error={loadError} />
        </div>
        <button
          type="button"
          className="btn-primary"
          onClick={() => void refreshStatus()}
        >
          {t('common.retry')}
        </button>
      </div>
    );
  }

  if (authEnabled && !loggedIn) {
    if (location.pathname === '/login') {
      return (
        <StandaloneRouteBoundary>
          <LoginPage />
        </StandaloneRouteBoundary>
      );
    }
    const redirect = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?redirect=${redirect}`} replace />;
  }

  if (location.pathname === '/login') {
    return <Navigate to={resolveLoginRedirect(location.search)} replace />;
  }

  return (
    <ReasoningHubProvider>
      <Routes>
        <Route path="/force-map-preview" element={<ForceMapPreviewPage />} />
        <Route
          element={(
            <Shell>
              <SyncManager pathname={location.pathname} />
              <RouteOutletBoundary />
            </Shell>
          )}
        >
          <Route path="/" element={<HomePage />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/portfolio" element={<PortfolioPage initialMainTab="tactical" />} />
          <Route path="/decision-signals" element={<DecisionSignalsPage />} />
          <Route path="/screening" element={<StockScreeningPage />} />
          <Route path="/workflows" element={<AgentWorkflowsPage />} />
          <Route path="/backtest" element={<BacktestPage />} />
          <Route path="/alerts" element={<AlertsPage />} />
          <Route path="/ipo" element={<NewStockPage />} />
          <Route path="/usage" element={<TokenUsagePage />} />
          <Route path="/playbook" element={<TradingPlaybookPage />} />
          <Route path="/grid" element={<GridStrategyPage />} />
          <Route path="/shadow-trading" element={<ShadowTradingPage />} />
          <Route path="/robot-dashboard" element={<RobotDashboardPage />} />
          <Route path="/server-files" element={<ServerFilesPage />} />
          <Route path="/trading-platform" element={<TradingPlatformPage />} />
          <Route path="/sim" element={<SimTradingPage />} />
          <Route path="/tools" element={<ToolsPage />} />
          <Route path="/notepad" element={<NotepadPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          {/* 静研堂 (Sanctum) —— 侧边栏默认隐藏；正式启用时把 SidebarNav 的 showSanctumNav 改为 true。
              /sanctum/seats 已替换为真实 SanctumSeatsPage；workbench / review / hub 仍占位 404，
              后续迭代对应页面时替换即可。 */}
          <Route path="/sanctum/seats" element={<SanctumSeatsPage />} />
          <Route path="/sanctum/workbench" element={<SanctumWorkbenchPage />} />
          <Route path="/sanctum/review" element={<NotFoundPage />} />
          <Route path="/sanctum/hub" element={<SanctumHubPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
      <GlobalFloatingToolbar />
    </ReasoningHubProvider>
  );
};

const App: React.FC = () => {
  return (
    <UiLanguageProvider>
      <Router>
        <DebugConsole />
        <WebBrowserDeviceNotice mode="modal" />
        <AuthProvider>
          <GlobalAlertModal />
          <MessageContainer />
          <DataTooltipProvider />
          <AuthAwareTaskWatcher />
          <DeferredGlobalWidgets />
          <AppContent />
        </AuthProvider>
      </Router>
    </UiLanguageProvider>
  );
};

export default App;
