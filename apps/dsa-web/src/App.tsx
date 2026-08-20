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
import { TodayRecommendWidget } from './components/dashboard/TodayRecommendWidget';
import { RobotFloatingWidget } from './components/robot/RobotFloatingWidget';
import { WeightTrendLogFloatingWidget } from './components/floating/WeightTrendLogFloatingWidget';
import './App.css';

const HomePage = lazy(() => import('./pages/HomePage'));
const BacktestPage = lazy(() => import('./pages/BacktestPage'));
const SettingsPage = lazy(() => import('./pages/SettingsPage'));
const LoginPage = lazy(() => import('./pages/LoginPage'));
const NotFoundPage = lazy(() => import('./pages/NotFoundPage'));
const ChatPage = lazy(() => import('./pages/ChatPage'));
const PortfolioPage = lazy(() => import('./pages/PortfolioPage'));
const DecisionSignalsPage = lazy(() => import('./pages/DecisionSignalsPage'));
const AlertsPage = lazy(() => import('./pages/AlertsPage'));
const TokenUsagePage = lazy(() => import('./pages/TokenUsagePage'));
const StockScreeningPage = lazy(() => import('./pages/StockScreeningPage'));
const AgentWorkflowsPage = lazy(() => import('./pages/AgentWorkflowsPage').then(m => ({ default: m.AgentWorkflowsPage })));
const TradingPlaybookPage = lazy(() => import('./pages/TradingPlaybookPage'));
const ShadowTradingPage = lazy(() => import('./pages/ShadowTradingPage'));
const RobotDashboardPage = lazy(() => import('./pages/RobotDashboardPage').then(module => ({ default: module.RobotDashboardPage })));
const GridStrategyPage = lazy(() => import('./pages/GridStrategyPage').then(module => ({ default: module.GridStrategyPage })));
const ServerFilesPage = lazy(() => import('./pages/ServerFilesPage').then(module => ({ default: module.ServerFilesPage })));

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
    return <Navigate to="/" replace />;
  }

  return (
    <Routes>
      <Route
        element={(
          <Shell>
            <RouteOutletBoundary />
          </Shell>
        )}
      >
        <Route path="/" element={<HomePage />} />
        <Route path="/chat" element={<ChatPage />} />
        <Route path="/portfolio" element={<PortfolioPage />} />
        <Route path="/decision-signals" element={<DecisionSignalsPage />} />
        <Route path="/screening" element={<StockScreeningPage />} />
        <Route path="/workflows" element={<AgentWorkflowsPage />} />
        <Route path="/backtest" element={<BacktestPage />} />
        <Route path="/alerts" element={<AlertsPage />} />
        <Route path="/usage" element={<TokenUsagePage />} />
        <Route path="/playbook" element={<TradingPlaybookPage />} />
        <Route path="/grid" element={<GridStrategyPage />} />
        <Route path="/shadow-trading" element={<ShadowTradingPage />} />
        <Route path="/robot-dashboard" element={<RobotDashboardPage />} />
        <Route path="/server-files" element={<ServerFilesPage />} />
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
        <AuthProvider>
          <GlobalAlertModal />
          <MessageContainer />
          <AuthAwareTaskWatcher />
          <AuthAwareTodayRecommend />
          <RobotFloatingWidget />
          <WeightTrendLogFloatingWidget />
          <AppContent />
        </AuthProvider>
      </Router>
    </UiLanguageProvider>
  );
};

export default App;
