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
import { AuthorizationCapsule } from './components/tasks/AuthorizationCapsule';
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
// 禅静室 (Sanctum) —— 空间预约、投研工作台与在线交流统一在一个模块内。
const SanctumPage = lazyPage(PAGE_LOADERS['/sanctum']);


const ChatPage = lazyPage(PAGE_LOADERS['/chat']);
const PortfolioPage = lazyPage(PAGE_LOADERS['/portfolio']);
const DecisionSignalsPage = lazyPage(PAGE_LOADERS['/decision-signals']);
const AlertsPage = lazyPage(PAGE_LOADERS['/alerts']);
const NewStockPage = lazyPage(PAGE_LOADERS['/ipo']);
const TokenUsagePage = lazyPage(PAGE_LOADERS['/usage']);
const StockScreeningPage = lazyPage(PAGE_LOADERS['/screening']);
const AgentWorkflowsPage = lazyPage(PAGE_LOADERS['/workflows']);
const TradingPlaybookPage = lazyPage(PAGE_LOADERS['/playbook']);
const RobotDashboardPage = lazyPage(PAGE_LOADERS['/robot-dashboard']);
const ServerFilesPage = lazyPage(PAGE_LOADERS['/server-files']);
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
        {/* 独立预览页：不在 Shell 布局内渲染，用于势力图模板的隔离预览/联调，
            日常入口从主布局页面进入，此路由仅供开发与视觉验收使用。 */}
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
          <Route path="/robot-dashboard" element={<RobotDashboardPage />} />
          <Route path="/server-files" element={<ServerFilesPage />} />
          <Route path="/sim" element={<SimTradingPage />} />
          <Route path="/tools" element={<ToolsPage />} />
          <Route path="/notepad" element={<NotepadPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          {/* 静研堂 (Sanctum) —— 所有子功能收敛到单一模块与单一入口。 */}
          <Route path="/sanctum/seats" element={<Navigate to="/sanctum?tab=seats" replace />} />
          <Route path="/sanctum/workbench" element={<Navigate to="/sanctum?tab=workbench" replace />} />
          <Route path="/sanctum/hub" element={<Navigate to="/sanctum?tab=hub" replace />} />
          <Route path="/sanctum" element={<SanctumPage />} />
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
        <AuthProvider>
          {/* 放在 AuthProvider 内：授权说明弹窗要展示当前登录账号与机器码 */}
          <WebBrowserDeviceNotice mode="modal" />
          {/* 全局授权详情宿主：供「账号授权说明」信息卡点击后展开「授权有效」详情 */}
          <AuthorizationCapsule showTrigger={false} />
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
