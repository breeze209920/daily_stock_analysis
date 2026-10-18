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
import { TodayRecommendWidget } from './components/dashboard/TodayRecommendWidget';
import { RobotFloatingWidget } from './components/robot/RobotFloatingWidget';
import { WeightTrendLogFloatingWidget } from './components/floating/WeightTrendLogFloatingWidget';
import { PriceAlertWatcher } from './components/alerts/PriceAlertWatcher';
import { WebBrowserDeviceNotice } from './components/tasks/WebBrowserDeviceNotice';
import { useSyncManager } from './hooks/useSyncManager';
import { useActivityTracker } from './hooks/useActivityTracker';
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

const HomePage = lazyPage(() => import('./pages/HomePage'));
const BacktestPage = lazyPage(() => import('./pages/BacktestPage'));
const SettingsPage = lazyPage(() => import('./pages/SettingsPage'));
const LoginPage = lazyPage(() => import('./pages/LoginPage'));
const NotFoundPage = lazyPage(() => import('./pages/NotFoundPage'));
const ChatPage = lazyPage(() => import('./pages/ChatPage'));
const PortfolioPage = lazyPage(() => import('./pages/PortfolioPage'));
const DecisionSignalsPage = lazyPage(() => import('./pages/DecisionSignalsPage'));
const AlertsPage = lazyPage(() => import('./pages/AlertsPage'));
const NewStockPage = lazyPage(() => import('./pages/NewStockPage'));
const TokenUsagePage = lazyPage(() => import('./pages/TokenUsagePage'));
const StockScreeningPage = lazyPage(() => import('./pages/StockScreeningPage'));
const AgentWorkflowsPage = lazyPage(() => import('./pages/AgentWorkflowsPage').then(m => ({ default: m.AgentWorkflowsPage })));
const TradingPlaybookPage = lazyPage(() => import('./pages/TradingPlaybookPage'));
const ShadowTradingPage = lazyPage(() => import('./pages/ShadowTradingPage'));
const RobotDashboardPage = lazyPage(() => import('./pages/RobotDashboardPage').then(module => ({ default: module.RobotDashboardPage })));
const GridStrategyPage = lazyPage(() => import('./pages/GridStrategyPage').then(module => ({ default: module.GridStrategyPage })));
const ServerFilesPage = lazyPage(() => import('./pages/ServerFilesPage').then(module => ({ default: module.ServerFilesPage })));
const TradingPlatformPage = lazyPage(() => import('./pages/TradingPlatformPage'));
const SimTradingPage = lazyPage(() => import('./pages/SimTradingPage'));
const ToolsPage = lazyPage(() => import('./pages/ToolsPage'));
const NotepadPage = lazyPage(() => import('./pages/NotepadPage'));
const ForceMapPreviewPage = lazyPage(() => import('./pages/ForceMapPreviewPage').then(module => ({ default: module.ForceMapPreviewPage })));

/** 全局筛选任务监听：仅登录后挂载，避免未登录时每 5s 轮询触发 401 风暴 */
const AuthAwareTaskWatcher: React.FC = () => {
  const { authEnabled, loggedIn, isLoading } = useAuth();
  if (isLoading || (authEnabled && !loggedIn)) return null;
  return <GlobalTaskWatcher />;
};

const AuthAwareTodayRecommend: React.FC = () => {
  const { authEnabled, loggedIn, isLoading } = useAuth();
  if (isLoading || (authEnabled && !loggedIn)) return null;
  return <TodayRecommendWidget />;
};

const AuthAwareWidget: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { authEnabled, loggedIn, isLoading } = useAuth();
  if (isLoading || (authEnabled && !loggedIn)) return null;
  return <>{children}</>;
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
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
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
          <AuthAwareTodayRecommend />
          <AuthAwareWidget>
            <RobotFloatingWidget />
            <WeightTrendLogFloatingWidget />
            {/* 智能提醒：新的个股价位信号以醒目弹窗即时推送（见 PriceAlertWatcher 的去重与静音策略） */}
            <PriceAlertWatcher />
          </AuthAwareWidget>
          <AppContent />
        </AuthProvider>
      </Router>
    </UiLanguageProvider>
  );
};

export default App;
