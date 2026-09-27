import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { BarChart3, Check, SlidersHorizontal, X, BellRing, BellOff } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { getParsedApiError, type ParsedApiError } from '../api/error';
import { analysisApi } from '../api/analysis';
import { historyApi } from '../api/history';
import { agentApi, type SkillInfo } from '../api/agent';
import { systemConfigApi } from '../api/systemConfig';
import { ApiErrorAlert, Button, Drawer, EmptyState, InlineAlert, ErrorBoundary, ThemeToggle, Tooltip } from '../components/common';
import { UiLanguageToggle } from '../components/i18n/UiLanguageToggle';
import {
  DashboardStateBlock,
  LatestScreeningPanel,
  MarketWeatherRadar,
  MarketQuantPanel,
  PreMarketAnalysisPanel,
  SystemControlCenter,
  T0WatchlistPanel,
  T0TradingPredictionDock,
  T0QuickNavDock,
} from '../components/dashboard';

import { SetupWizard } from '../components/layout/SetupWizard';
import { StockAutocomplete } from '../components/StockAutocomplete';
import { StockHistoryTrendDrawer, StockBar } from '../components/history';

import { ReportMarkdownDrawer } from '../components/report/ReportMarkdownDrawer';
import { MarketReviewReportView } from '../components/report/MarketReviewReportView';
import { ReportSummary } from '../components/report/ReportSummary';
import { RunFlowPanel } from '../components/run-flow';
import {
  AuthorizationCapsule,
  MembershipNotice,
  TaskPanel,
  TaskDrawer,
} from '../components/tasks';

import { useDashboardLifecycle, useHomeDashboardState, useScreenMode } from '../hooks';
import { useSmartVisibility } from '../hooks/useSmartVisibility';
import { useOptionalAuth } from '../contexts/AuthContext';
import { useUiLanguage } from '../contexts/UiLanguageContext';
import { useStockPoolStore } from '../stores/stockPoolStore';
import { useT0Store } from '../stores/t0Store';
import { useUIStore } from '../stores/uiStore';
import { requestNotificationPermission, sendNotification } from '../utils/notificationUtils';
import { areStockCodesEquivalent } from '../utils/stockCode';
import type { SetupStatusResponse } from '../types/systemConfig';
import { normalizeReportLanguage } from '../utils/reportLanguage';
import type { MarketReviewPayload, StockBarItem, TaskInfo } from '../types/analysis';
import type { RunFlowSnapshotSource } from '../types/runFlow';

type MarketReviewNotice = {
  variant: 'success' | 'warning' | 'danger';
  title: string;
  message: string;
} | null;

type RunFlowDrawerState =
  | { open: false }
  | { open: true; source: RunFlowSnapshotSource; title: string };

type StockAnalysisNavigationState = {
  stockCode?: string;
  stockName?: string;
  autoAnalyze?: boolean;
  selectionSource?: string;
};

const DUPLICATE_BANNER_AUTO_DISMISS_MS = 5000;

/**
 * 模块折叠容器：隐藏时 CSS 折叠（grid-rows 0fr）而非卸载，
 * 保持面板挂载避免重复拉取数据，并用过渡动画实现无缝展开/收起。
 */
function ModuleCollapse({ name, visible, children }: { name: string; visible: boolean; children: React.ReactNode }) {
  return (
    <div
      data-testid={`module-collapse-${name}`}
      data-visible={visible ? 'true' : 'false'}
      aria-hidden={!visible}
      className={`grid transition-[grid-template-rows,opacity] duration-300 ease-in-out ${
        visible ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0'
      }`}
    >
      <div className="min-h-0 overflow-hidden">{children}</div>
    </div>
  );
}

const HomePage: React.FC = () => {
  const { notificationsEnabled, setNotificationsEnabled } = useUIStore();
  const optionalAuth = useOptionalAuth();
  const authorizationEnabled = Boolean(optionalAuth?.platformEnabled || optionalAuth?.accessInfo);
  const navigate = useNavigate();
  const location = useLocation();
  const { language: uiLanguage, t } = useUiLanguage();
  const { isFullscreenOrMaximized } = useScreenMode();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // 个股栏独立显示/隐藏开关（持久化；桌面端隐藏时保留恢复条）
  const [stockBarVisible, setStockBarVisible] = useState(() => {
    if (typeof window === 'undefined') return true;
    try {
      return window.localStorage.getItem('dsa_stock_bar_visible') !== 'false';
    } catch {
      return true;
    }
  });
  useEffect(() => {
    try {
      window.localStorage.setItem('dsa_stock_bar_visible', String(stockBarVisible));
    } catch {
      /* localStorage 不可用时忽略 */
    }
  }, [stockBarVisible]);

  useEffect(() => {
    if (sidebarOpen) {
      document.body.style.overflow = 'hidden';
    } else {
      document.body.style.overflow = '';
    }
    return () => {
      document.body.style.overflow = '';
    };
  }, [sidebarOpen]);

  const [isSubmittingMarketReview, setIsSubmittingMarketReview] = useState(false);
  const [isPollingMarketReview, setIsPollingMarketReview] = useState(false);
  const isMarketReviewRunning = isSubmittingMarketReview || isPollingMarketReview;
  const [marketReviewNotice, setMarketReviewNotice] = useState<MarketReviewNotice>(null);
  const [weatherRefreshKey, setWeatherRefreshKey] = useState(0); // 系统控制中心刷新按钮 → 天气雷达刷新信号
  const [marketReviewError, setMarketReviewError] = useState<ParsedApiError | null>(null);
  const [is409Locked, setIs409Locked] = useState(false);          // 大盘复盘锁占用
  const [isUnlockingMarketReview, setIsUnlockingMarketReview] = useState(false);
  const [deleteStockError, setDeleteStockError] = useState<ParsedApiError | null>(null);
  const [marketReviewReport, setMarketReviewReport] = useState<string | null>(null);
  const [marketReviewPayload, setMarketReviewPayload] = useState<MarketReviewPayload | null>(null);
  const [analysisSkills, setAnalysisSkills] = useState<SkillInfo[]>([]);
  const [selectedStrategyId, setSelectedStrategyId] = useState('');
  const [strategyMenuOpen, setStrategyMenuOpen] = useState(false);
  const [runFlowDrawer, setRunFlowDrawer] = useState<RunFlowDrawerState>({ open: false });
  const [duplicateBannerVisible, setDuplicateBannerVisible] = useState(false);
  const duplicateBannerTimer = useRef<number | null>(null);
  const marketReviewPollTimer = useRef<number | null>(null);
  const dashboardScrollRef = useRef<HTMLElement | null>(null);
  const strategyMenuRef = useRef<HTMLDivElement | null>(null);
  const strategyButtonRef = useRef<HTMLButtonElement | null>(null);
  const strategyItemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const strategyInitialFocusIndexRef = useRef<number | null>(null);

  const stopMarketReviewPolling = useCallback(() => {
    if (marketReviewPollTimer.current !== null) {
      window.clearInterval(marketReviewPollTimer.current);
      marketReviewPollTimer.current = null;
    }
    setIsPollingMarketReview(false);
  }, []);

  const scrollMarketReviewFeedbackIntoView = useCallback(() => {
    const scrollContainer = dashboardScrollRef.current;
    if (!scrollContainer) {
      return;
    }

    if (typeof scrollContainer.scrollTo === 'function') {
      scrollContainer.scrollTo({ top: 0, behavior: 'smooth' });
      return;
    }

    scrollContainer.scrollTop = 0;
  }, []);

  useEffect(() => stopMarketReviewPolling, [stopMarketReviewPolling]);
  const [setupStatus, setSetupStatus] = useState<SetupStatusResponse | null>(null);
  // 天气雷达 / T+0 矩阵智能显隐（auto 随滚动显隐，pinned 手动锁定）
  const weatherVis = useSmartVisibility('dsa_weather_vis_mode');
  const t0Vis = useSmartVisibility('dsa_t0_vis_mode');
  // 最新选股成果默认智能跟随滚动（不锁定，避免挡住下方内容）；用户可固定/隐藏
  const screeningVis = useSmartVisibility('dsa_screening_vis_mode', 'auto');
  // 开盘前市场研判：默认跟随智能显隐，位于天气模块正下方
  const preMarketVis = useSmartVisibility('dsa_pre_market_vis_mode', 'auto');
  const {
    query,
    inputError,
    duplicateError,
    error,
    isAnalyzing,
    selectedReport,
    isLoadingReport,
    isHistoryTrendOpen,
    marketReviewHistoryItems,
    stockHistoryItems,
    stockHistoryTotal,
    stockHistoryHasMore,
    isLoadingStockHistory,
    isLoadingMoreStockHistory,
    stockHistoryError,
    stockHistoryFilters,
    activeTasks,
    markdownDrawerOpen,
    setQuery,
    clearError,
    loadInitialHistory,
    refreshHistory,
    refreshHistoryForCompletedTask,
    loadMarketReviewHistory,
    refreshMarketReviewHistory,
    selectHistoryItem,
    submitAnalysis,
    notify,
    setNotify,
    syncTaskCreated,
    syncTaskUpdated,
    syncTaskFailed,
    refreshActiveTasks,
    removeTask,
    openMarkdownDrawer,
    closeMarkdownDrawer,
    openHistoryTrend,
    closeHistoryTrend,
    setStockHistoryRange,
    loadMoreStockHistory,
    stockBarItems,
    isLoadingStockBar,
    loadStockBar,
    refreshStockBar,
  } = useHomeDashboardState();

  const pushEnabled = notificationsEnabled && notify;
  const handleToggleNotifications = async () => {
    if (!pushEnabled) {
      const granted = await requestNotificationPermission();
      setNotificationsEnabled(granted);
      setNotify(granted);
      if (granted) {
        sendNotification("推送已开启", "当有强买卖信号时，您将第一时间收到提醒！");
      }
    } else {
      setNotificationsEnabled(false);
      setNotify(false);
    }
  };

  // 控制台（个股详情）滚动定位：用户点击个股后，待报告渲染完成自动滚动至控制台页眉
  const consoleNavSeq = useStockPoolStore((state) => state.consoleNavSeq);
  const consumeConsoleNav = useStockPoolStore((state) => state.consumeConsoleNav);
  const consoleSectionRef = useRef<HTMLDivElement | null>(null);
  // T+0 实时监控矩阵锚点：供右下角快速定位浮标使用
  const t0SectionRef = useRef<HTMLDivElement | null>(null);
  const t0NavSeq = useStockPoolStore((state) => state.t0NavSeq);
  const consumeT0Nav = useStockPoolStore((state) => state.consumeT0Nav);
  const t0Watchlist = useT0Store((state) => state.t0Watchlist);
  useEffect(() => {
    if (consoleNavSeq <= 0 || !selectedReport || selectedReport.meta.reportType === 'market_review') {
      return;
    }
    const scrollContainer = dashboardScrollRef.current;
    const target = consoleSectionRef.current;
    if (!scrollContainer || !target) {
      return;
    }
    const raf = window.requestAnimationFrame(() => {
      const top = target.getBoundingClientRect().top - scrollContainer.getBoundingClientRect().top + scrollContainer.scrollTop;
      if (typeof scrollContainer.scrollTo === 'function') {
        scrollContainer.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
      } else {
        scrollContainer.scrollTop = Math.max(0, top);
      }
      consumeConsoleNav();
    });
    return () => window.cancelAnimationFrame(raf);
  }, [consoleNavSeq, selectedReport, consumeConsoleNav]);

  // 右下角浮标 / 全局通知：滚动定位到 T+0 实时监控矩阵
  const jumpToT0Matrix = useCallback(() => {
    const scrollContainer = dashboardScrollRef.current;
    const target = t0SectionRef.current;
    if (!scrollContainer || !target) {
      return;
    }
    if (t0Vis.mode === 'pinned-closed' && !t0Vis.visible) {
      t0Vis.backToAuto();
    }
    // 双 rAF：等被收起模块展开后的下一帧再定位，避免滚到 0 高度位置
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
      const top = target.getBoundingClientRect().top - scrollContainer.getBoundingClientRect().top + scrollContainer.scrollTop;
      if (typeof scrollContainer.scrollTo === 'function') {
        scrollContainer.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
      } else {
        scrollContainer.scrollTop = Math.max(0, top);
      }
    }));
  }, [t0Vis.mode, t0Vis.visible, t0Vis.backToAuto]);

  useEffect(() => {
    if (t0NavSeq <= 0) {
      return;
    }
    jumpToT0Matrix();
    consumeT0Nav();
  }, [t0NavSeq, jumpToT0Matrix, consumeT0Nav]);

  // 是否有被手动锁定收起的模块：决定恢复条常显（有）还是仅桌面显示（只有个股栏被隐藏）
  const hasCollapsedModule =
    (weatherVis.mode === 'pinned-closed' && !weatherVis.visible)
    || (t0Vis.mode === 'pinned-closed' && !t0Vis.visible)
    || (screeningVis.mode === 'pinned-closed' && !screeningVis.visible)
    || (preMarketVis.mode === 'pinned-closed' && !preMarketVis.visible);

  // ---- 定时刷新大盘天气 (Market Weather) ----
  useEffect(() => {
    const timer = setInterval(() => {
      // 传入 true 表示静默刷新，不显示 loading
      void refreshMarketReviewHistory(true);
    }, 30000); // 30秒更新一次
    
    return () => clearInterval(timer);
  }, [refreshMarketReviewHistory]);
  // ----------------------------------------

  const clearDuplicateBannerTimer = useCallback(() => {
    if (duplicateBannerTimer.current !== null) {
      window.clearTimeout(duplicateBannerTimer.current);
      duplicateBannerTimer.current = null;
    }
  }, []);

  const dismissDuplicateBanner = useCallback(() => {
    clearDuplicateBannerTimer();
    setDuplicateBannerVisible(false);
  }, [clearDuplicateBannerTimer]);

  useEffect(() => {
    if (!duplicateError) {
      clearDuplicateBannerTimer();
      setDuplicateBannerVisible(false);
      return undefined;
    }

    setDuplicateBannerVisible(true);
    clearDuplicateBannerTimer();
    duplicateBannerTimer.current = window.setTimeout(() => {
      duplicateBannerTimer.current = null;
      setDuplicateBannerVisible(false);
    }, DUPLICATE_BANNER_AUTO_DISMISS_MS);

    return clearDuplicateBannerTimer;
  }, [clearDuplicateBannerTimer, duplicateError]);

  useEffect(() => {
    document.title = t('home.pageTitle');
  }, [t]);

  useEffect(() => {
    let active = true;
    // 双重检查：sessionStorage（当次会话）+ localStorage（跨会话持久化）
    // 任一为 'true' 则不再弹出向导
    const dismissed =
      sessionStorage.getItem('dsa_setup_wizard_dismissed') === 'true' ||
      localStorage.getItem('dsa_setup_wizard_dismissed') === 'true';
    if (dismissed) {
      return;
    }
    systemConfigApi.getSetupStatus()
      .then((status) => {
        if (active) {
          setSetupStatus(status);
        }
      })
      .catch(() => {
        if (active) {
          // API 失败时视为已完成，不弹向导
          setSetupStatus(null);
        }
      });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    agentApi.getSkills()
      .then((response) => {
        if (active) {
          setAnalysisSkills(response.skills);
        }
      })
      .catch(() => {
        if (active) {
          setAnalysisSkills([]);
        }
      });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!strategyMenuOpen) {
      return;
    }

    const handlePointerDown = (event: MouseEvent) => {
      const target = event.target;
      if (target instanceof Node && strategyMenuRef.current?.contains(target)) {
        return;
      }
      setStrategyMenuOpen(false);
    };

    document.addEventListener('mousedown', handlePointerDown);
    return () => document.removeEventListener('mousedown', handlePointerDown);
  }, [strategyMenuOpen]);

  useEffect(() => {
    if (selectedStrategyId && !analysisSkills.some((skill) => skill.id === selectedStrategyId)) {
      setSelectedStrategyId('');
    }
  }, [analysisSkills, selectedStrategyId]);

  const reportLanguage = normalizeReportLanguage(selectedReport?.meta.reportLanguage);
  const liveMarketReviewLanguage = normalizeReportLanguage(marketReviewPayload?.language);
  const isMarketReviewHistoryReport = selectedReport?.meta.reportType === 'market_review';
  const isHistoryTrendUnavailable = !selectedReport || !selectedReport.meta.stockCode;

  useEffect(() => {
    if (!isHistoryTrendUnavailable || !isHistoryTrendOpen) {
      return;
    }
    closeHistoryTrend();
  }, [closeHistoryTrend, isHistoryTrendOpen, isHistoryTrendUnavailable]);

  const selectedStrategy = useMemo(
    () => analysisSkills.find((skill) => skill.id === selectedStrategyId),
    [analysisSkills, selectedStrategyId],
  );
  const selectedAnalysisSkills = useMemo(
    () => (selectedStrategyId ? [selectedStrategyId] : undefined),
    [selectedStrategyId],
  );
  const strategyOptions = useMemo(
    () => [
      { id: '', name: t('home.defaultStrategyName'), description: t('home.defaultStrategyDescription') },
      ...analysisSkills.map((skill) => ({
        id: skill.id,
        name: skill.name,
        description: skill.description,
      })),
    ],
    [analysisSkills, t],
  );
  const closeStrategyMenu = useCallback((restoreFocus = false) => {
    setStrategyMenuOpen(false);
    if (restoreFocus) {
      strategyButtonRef.current?.focus();
    }
  }, []);
  const selectStrategy = useCallback((strategyId: string) => {
    setSelectedStrategyId(strategyId);
    setStrategyMenuOpen(false);
  }, []);
  const focusStrategyItem = useCallback((index: number) => {
    const itemCount = strategyOptions.length;
    if (itemCount === 0) {
      return;
    }
    const nextIndex = (index + itemCount) % itemCount;
    strategyItemRefs.current[nextIndex]?.focus();
  }, [strategyOptions.length]);
  const getSelectedStrategyIndex = useCallback(() => {
    const selectedIndex = strategyOptions.findIndex((option) => option.id === selectedStrategyId);
    return selectedIndex >= 0 ? selectedIndex : 0;
  }, [selectedStrategyId, strategyOptions]);
  useEffect(() => {
    strategyItemRefs.current = strategyItemRefs.current.slice(0, strategyOptions.length);
  }, [strategyOptions.length]);
  useEffect(() => {
    if (!strategyMenuOpen) {
      return undefined;
    }

    const targetIndex = strategyInitialFocusIndexRef.current ?? getSelectedStrategyIndex();
    strategyInitialFocusIndexRef.current = null;
    const timeout = window.setTimeout(() => focusStrategyItem(targetIndex), 0);
    return () => window.clearTimeout(timeout);
  }, [focusStrategyItem, getSelectedStrategyIndex, strategyMenuOpen]);
  const handleStrategyButtonKeyDown = useCallback((event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') {
      return;
    }

    event.preventDefault();
    const targetIndex = event.key === 'ArrowUp' ? strategyOptions.length - 1 : 0;
    if (strategyMenuOpen) {
      focusStrategyItem(targetIndex);
      return;
    }
    strategyInitialFocusIndexRef.current = targetIndex;
    setStrategyMenuOpen(true);
  }, [focusStrategyItem, strategyMenuOpen, strategyOptions.length]);
  const handleStrategyMenuKeyDown = useCallback((event: React.KeyboardEvent<HTMLDivElement>) => {
    const itemCount = strategyOptions.length;
    if (itemCount === 0) {
      return;
    }

    const currentIndex = strategyItemRefs.current.findIndex((item) => item === document.activeElement);
    switch (event.key) {
      case 'Escape':
        event.preventDefault();
        closeStrategyMenu(true);
        break;
      case 'ArrowDown':
        event.preventDefault();
        focusStrategyItem(currentIndex >= 0 ? currentIndex + 1 : 0);
        break;
      case 'ArrowUp':
        event.preventDefault();
        focusStrategyItem(currentIndex >= 0 ? currentIndex - 1 : itemCount - 1);
        break;
      case 'Home':
        event.preventDefault();
        focusStrategyItem(0);
        break;
      case 'End':
        event.preventDefault();
        focusStrategyItem(itemCount - 1);
        break;
      case 'Tab':
        setStrategyMenuOpen(false);
        break;
      default:
        break;
    }
  }, [closeStrategyMenu, focusStrategyItem, strategyOptions.length]);
  const setupNeedsAction = setupStatus ? !setupStatus.isComplete : false;
  const setupMissingLabels = useMemo(() => {
    if (!setupStatus) {
      return '';
    }
    const requiredNeedsAction = setupStatus.checks
      .filter((check) => check.required && check.status === 'needs_action')
      .map((check) => check.title);
    return requiredNeedsAction.slice(0, 3).join(uiLanguage === 'en' ? ', ' : '、');
  }, [setupStatus, uiLanguage]);

  useDashboardLifecycle({
    loadInitialHistory,
    refreshHistory,
    refreshHistoryForCompletedTask,
    loadMarketReviewHistory,
    refreshMarketReviewHistory,
    loadStockBar,
    refreshStockBar,
    syncTaskCreated,
    syncTaskUpdated,
    syncTaskFailed,
    refreshActiveTasks,
    removeTask,
  });



  const clearMarketReviewState = useCallback(() => {
    stopMarketReviewPolling();
    setMarketReviewReport(null);
    setMarketReviewPayload(null);
    setMarketReviewNotice(null);
    setMarketReviewError(null);
  }, [stopMarketReviewPolling]);



  const [isDeletingStock, setIsDeletingStock] = useState(false);
  const handleDeleteStock = useCallback(async (stockCode: string) => {
    if (isDeletingStock) return;
    setIsDeletingStock(true);
    setDeleteStockError(null);
    try {
      await historyApi.deleteByCode(stockCode);
      await refreshStockBar();
      await refreshHistory(true);
      if (stockCode === 'MARKET') {
        await refreshMarketReviewHistory(false);
      }
    } catch (err) {
      setDeleteStockError(getParsedApiError(err));
    } finally {
      setIsDeletingStock(false);
    }
  }, [isDeletingStock, refreshMarketReviewHistory, refreshStockBar, refreshHistory]);

  const handleSubmitAnalysis = useCallback(
    (
      stockCode?: string,
      stockName?: string,
      selectionSource?: 'manual' | 'autocomplete' | 'import' | 'image',
    ) => {
      void submitAnalysis({
        stockCode,
        stockName,
        originalQuery: query,
        selectionSource: selectionSource ?? 'manual',
        skills: selectedAnalysisSkills,
      });
    },
    [query, selectedAnalysisSkills, submitAnalysis],
  );

  useEffect(() => {
    const state = location.state as StockAnalysisNavigationState | null;
    const stockCode = typeof state?.stockCode === 'string' ? state.stockCode.trim() : '';
    if (!stockCode) {
      return;
    }
    const stockName = typeof state?.stockName === 'string' ? state.stockName.trim() : '';
    setQuery(stockCode);
    navigate(location.pathname, { replace: true, state: null });
    if (state?.autoAnalyze) {
      handleSubmitAnalysis(stockCode, stockName || undefined, 'import');
    }
  }, [handleSubmitAnalysis, location.pathname, location.state, navigate, setQuery]);

  const handleAskFollowUp = useCallback(() => {
    if (selectedReport?.meta.id === undefined || selectedReport.meta.reportType === 'market_review') {
      return;
    }

    const code = selectedReport.meta.stockCode;
    const name = selectedReport.meta.stockName;
    const rid = selectedReport.meta.id;
    navigate(`/chat?stock=${encodeURIComponent(code)}&name=${encodeURIComponent(name)}&recordId=${rid}`);
  }, [navigate, selectedReport]);

  const handleReanalyze = useCallback(() => {
    if (!selectedReport || selectedReport.meta.reportType === 'market_review') {
      return;
    }

    void submitAnalysis({
      stockCode: selectedReport.meta.stockCode,
      stockName: selectedReport.meta.stockName,
      originalQuery: selectedReport.meta.stockCode,
      selectionSource: 'manual',
      forceRefresh: true,
      skills: selectedAnalysisSkills,
    });
  }, [selectedAnalysisSkills, selectedReport, submitAnalysis]);

  // 个股栏快捷重新分析——固化 selectionSource='manual' 形成稳定引用，避免 sidebarContent useMemo 每轮重建
  const handleReanalyzeStockBarItem = useCallback(
    (stockCode: string, stockName: string) => handleSubmitAnalysis(stockCode, stockName, 'manual'),
    [handleSubmitAnalysis],
  );

  const openTaskRunFlow = useCallback((task: TaskInfo) => {
    const stock = task.stockName || task.stockCode || task.taskId;
    setRunFlowDrawer({
      open: true,
      source: { type: 'task', taskId: task.taskId },
      title: t('runFlow.taskDrawerTitle', { stock }),
    });
  }, [t]);

  const handleCancelTask = useCallback(async (taskId: string) => {
    try {
      await analysisApi.cancelTask(taskId);
      refreshActiveTasks();
    } catch (err) {
      setDeleteStockError(getParsedApiError(err));
      setTimeout(() => setDeleteStockError(null), 3000);
    }
  }, [refreshActiveTasks]);

  const openHistoryRunFlow = useCallback((recordId: number) => {
    const meta = selectedReport?.meta.id === recordId ? selectedReport.meta : null;
    const stock = meta?.stockName || meta?.stockCode || String(recordId);
    setRunFlowDrawer({
      open: true,
      source: { type: 'history', recordId },
      title: t('runFlow.historyDrawerTitle', { stock }),
    });
  }, [selectedReport, t]);

  const closeRunFlowDrawer = useCallback(() => {
    setRunFlowDrawer({ open: false });
  }, []);

  const pollMarketReviewStatus = useCallback(
    async (taskId: string) => {
      stopMarketReviewPolling();

      const maxAttempts = 240;   // 240 × 2s = 8分钟，覆盖大盘复盘 LLM 调用的最长时延
      const intervalMs = 2000;
      let attempts = 0;

      const poll = async (): Promise<boolean> => {
        if (attempts >= maxAttempts) {
          stopMarketReviewPolling();
          setMarketReviewReport(null);
          setMarketReviewPayload(null);
          setMarketReviewNotice({
            variant: 'danger',
            title: t('home.marketReviewTimeout'),
            message: t('home.marketReviewTimeoutMessage'),
          });
          scrollMarketReviewFeedbackIntoView();
          return false;
        }

        attempts += 1;

        try {
          const status = await analysisApi.getStatus(taskId);
          if (status.status === 'pending' || status.status === 'processing') {
            setMarketReviewReport(null);
            setMarketReviewPayload(null);
            const progress = typeof status.progress === 'number'
              ? `${status.progress}%`
              : t('home.progressActive');
            setMarketReviewNotice({
              variant: 'warning',
              title: t('home.marketReviewInProgress'),
              message: t('home.taskStatus', { status: status.status, progress }),
            });
            return true;
          }

          if (status.status === 'completed') {
            stopMarketReviewPolling();
            const marketReviewText = typeof status.marketReviewReport === 'string'
              ? status.marketReviewReport
              : '';
            setMarketReviewReport(marketReviewText ? marketReviewText.trim() : null);
            setMarketReviewPayload(status.marketReviewPayload ?? null);
            setMarketReviewNotice({
              variant: 'success',
              title: t('home.marketReviewCompleted'),
              message: marketReviewText ? t('home.marketReviewCompletedWithReport') : t('home.marketReviewCompletedWithoutReport'),
            });
            setMarketReviewError(null);
            await refreshMarketReviewHistory(true);
            scrollMarketReviewFeedbackIntoView();
            return false;
          }

          if (status.status === 'failed') {
            stopMarketReviewPolling();
            setMarketReviewReport(null);
            setMarketReviewPayload(null);
            setMarketReviewError(
              getParsedApiError({
                response: {
                  status: 500,
                  data: {
                    error: 'market_review_failed',
                    message: status.error || t('home.marketReviewFailed'),
                  },
                },
              }),
            );
            setMarketReviewNotice(null);
            scrollMarketReviewFeedbackIntoView();
            return false;
          }

          stopMarketReviewPolling();
          setMarketReviewReport(null);
          setMarketReviewPayload(null);
          setMarketReviewNotice({
            variant: 'danger',
            title: t('home.marketReviewUnknownStatus'),
            message: t('home.unknownTaskStatus', { status: status.status }),
          });
          scrollMarketReviewFeedbackIntoView();
          return false;
        } catch (err: unknown) {
          const parsed = getParsedApiError(err);
          if (attempts >= maxAttempts) {
            stopMarketReviewPolling();
            setMarketReviewReport(null);
            setMarketReviewPayload(null);
            setMarketReviewError(parsed);
            setMarketReviewNotice(null);
            scrollMarketReviewFeedbackIntoView();
            return false;
          }
          return true;
        }

      };

      if (await poll()) {
        setIsPollingMarketReview(true);
        marketReviewPollTimer.current = window.setInterval(() => {
          void poll().then((shouldContinue) => {
            if (!shouldContinue) {
              stopMarketReviewPolling();
            }
          });
        }, intervalMs);
      }
    },
    [refreshMarketReviewHistory, scrollMarketReviewFeedbackIntoView, stopMarketReviewPolling, t],
  );

  const handleForceReleaseLock = useCallback(async () => {
    setIsUnlockingMarketReview(true);
    try {
      const res = await analysisApi.forceReleaseMarketReviewLock();
      setIs409Locked(false);
      setMarketReviewError(null);
      setMarketReviewNotice({
        variant: 'success',
        title: '锁已解除',
        message: res.message,
      });
    } catch (err) {
      setMarketReviewError(getParsedApiError(err));
    } finally {
      setIsUnlockingMarketReview(false);
    }
  }, []);

  const handleTriggerMarketReview = useCallback(async () => {
    setIsSubmittingMarketReview(true);
    setMarketReviewNotice(null);
    setMarketReviewError(null);
    setMarketReviewReport(null);
    setMarketReviewPayload(null);
    setIs409Locked(false);
    scrollMarketReviewFeedbackIntoView();
    try {
      const result = await analysisApi.triggerMarketReview({ sendNotification: notify });
      setMarketReviewNotice({
        variant: 'success',
        title: t('home.marketReviewSubmitted'),
        message: result.message,
      });
      scrollMarketReviewFeedbackIntoView();

      if (result.taskId) {
        await pollMarketReviewStatus(result.taskId);
      }
    } catch (err: unknown) {
      // 检查是否是 409 锁冲突
      const raw = err as { response?: { status?: number } };
      const httpStatus = raw?.response?.status;
      if (httpStatus === 409) {
        setIs409Locked(true);
        setMarketReviewNotice(null);
      } else {
        setMarketReviewError(getParsedApiError(err));
        setMarketReviewNotice(null);
      }
      scrollMarketReviewFeedbackIntoView();
    } finally {
      setIsSubmittingMarketReview(false);
    }
  }, [notify, pollMarketReviewStatus, scrollMarketReviewFeedbackIntoView, t]);

  const mergedStockBarItems = useMemo<StockBarItem[]>(() => {
    const latestMarketReview = marketReviewHistoryItems[0];
    const stockItems = stockBarItems.filter((item) => item.stockCode !== 'MARKET');
    if (!latestMarketReview) {
      return stockItems;
    }

    const marketReviewItem: StockBarItem = {
      id: latestMarketReview.id,
      stockCode: 'MARKET',
      stockName: latestMarketReview.stockName || t('home.marketReview'),
      reportType: 'market_review',
      sentimentScore: latestMarketReview.sentimentScore,
      operationAdvice: latestMarketReview.operationAdvice,
      analysisCount: Math.max(marketReviewHistoryItems.length, 1),
      lastAnalysisTime: latestMarketReview.createdAt,
      modelUsed: latestMarketReview.modelUsed,
      marketPhaseSummary: latestMarketReview.marketPhaseSummary,
    };

    return [marketReviewItem, ...stockItems].sort((left, right) => {
      const leftTime = left.lastAnalysisTime ? Date.parse(left.lastAnalysisTime) : 0;
      const rightTime = right.lastAnalysisTime ? Date.parse(right.lastAnalysisTime) : 0;
      return rightTime - leftTime;
    });
  }, [marketReviewHistoryItems, stockBarItems, t]);

  const { marketScore, marketTrend, marketHistoryScores, marketSectors } = useMemo(() => {
    const latest = marketReviewHistoryItems?.[0];
    const score = latest?.sentimentScore;
    let trend: 'up' | 'down' | 'flat' | undefined = undefined;
    if (score !== undefined) {
      if (score >= 60) trend = 'up';
      else if (score <= 40) trend = 'down';
      else trend = 'flat';
    }
    // 提取最近 10 次复盘的情绪分数（用于雷达迷你折线）
    const historyScores = marketReviewHistoryItems
      .slice(0, 10)
      .map((item) => item.sentimentScore)
      .filter((s): s is number => s !== undefined && s !== null)
      .reverse(); // 时间升序（最新在最右）
    return { marketScore: score, marketTrend: trend, marketHistoryScores: historyScores, marketSectors: latest?.sectors };
  }, [marketReviewHistoryItems]);

  const handleHistoryItemClick = useCallback((recordId: number) => {
    clearMarketReviewState();

    // 大盘复盘历史（MARKET）与个股一致：直接极速加载历史报告快照。
    // 如需重新复盘，使用顶部「大盘复盘」按钮或报告内的「重新复盘」按钮，避免误触发新任务。
    // 实时的行情数据将在 ReportOverview 中通过自动轮询获取更新
    useStockPoolStore.getState().markConsoleNav();
    void selectHistoryItem(recordId);

    setSidebarOpen(false);
  }, [clearMarketReviewState, selectHistoryItem]);

  /**
   * T+0 监控矩阵点击行为：
   * - 该股已在个股栏 → 不重新分析，直接极速加载分析报告快照
   * - 不在个股栏 → 必然先分析再看结果
   */
  const handleT0SelectStock = useCallback(
    (code: string) => {
      const item = mergedStockBarItems.find(
        (i) => i.stockCode !== 'MARKET' && areStockCodesEquivalent(i.stockCode, code),
      );
      if (item) {
        clearMarketReviewState();
        useStockPoolStore.getState().markConsoleNav();
        void selectHistoryItem(item.id);
        setSidebarOpen(false);
        return;
      }
      // 未分析股票：先触发分析，报告生成后自动选中并定位控制台页眉
      useStockPoolStore.getState().markConsoleNav();
      handleSubmitAnalysis(code, '', 'manual');
    },
    [clearMarketReviewState, handleSubmitAnalysis, mergedStockBarItems, selectHistoryItem],
  );

  const isStockTracked = useCallback(
    (code: string) =>
      mergedStockBarItems.some(
        (i) => i.stockCode !== 'MARKET' && areStockCodesEquivalent(i.stockCode, code),
      ),
    [mergedStockBarItems],
  );

  const sidebarContent = useMemo(
    () => (
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
        {deleteStockError && (
          <div className="px-2">
            <ApiErrorAlert error={deleteStockError} />
          </div>
        )}
        <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">任务面板加载失败</div>}>
          <div className="task-panel-container shrink-0">
            <TaskPanel
              tasks={activeTasks}
              authorization={authorizationEnabled ? <AuthorizationCapsule /> : undefined}
              emptyState={<MembershipNotice />}
              onOpenRunFlow={openTaskRunFlow}
              onCancelTask={handleCancelTask}
            />
          </div>
        </ErrorBoundary>
        <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">股票列表加载失败</div>}>
          <StockBar
            items={mergedStockBarItems}
            isLoading={isLoadingStockBar}
            selectedStockCode={selectedReport?.meta.stockCode}
            selectedRecordId={selectedReport?.meta.id}
            onItemClick={handleHistoryItemClick}
            onDeleteStock={handleDeleteStock}
            onReanalyzeStock={handleReanalyzeStockBarItem}
            onAddStock={(code, name, source) => handleSubmitAnalysis(code, name ?? '', source ?? 'manual')}
            onSelectAlertLog={(log) => handleT0SelectStock(log.code)}
            onOpenStockConsole={(code) => handleT0SelectStock(code)}
            isDeleting={isDeletingStock}
            className="flex-1 overflow-hidden min-h-0"
          />
        </ErrorBoundary>
      </div>
    ),
    [
      activeTasks,
      mergedStockBarItems,
      isLoadingStockBar,
      handleHistoryItemClick,
      handleDeleteStock,
      handleReanalyzeStockBarItem,
      handleSubmitAnalysis,
      isDeletingStock,
      openTaskRunFlow,
      handleCancelTask,
      selectedReport?.meta.stockCode,
      selectedReport?.meta.id,
      deleteStockError,
      handleT0SelectStock,
      authorizationEnabled,
    ],
  );

  const [isTaskDrawerOpen, setIsTaskDrawerOpen] = useState(false);

  const handleSystemControlRefreshAll = useCallback(async () => {
    setWeatherRefreshKey((k) => k + 1);
    await Promise.all([
      refreshMarketReviewHistory(true),
      refreshStockBar(),
      refreshActiveTasks(),
    ]);
  }, [refreshMarketReviewHistory, refreshStockBar, refreshActiveTasks]);

  const marketWeatherRadarWidget = useMemo(() => (
    <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">大盘天气雷达加载失败</div>}>
      <MarketWeatherRadar
        score={marketScore}
        trend={marketTrend}
        historyScores={marketHistoryScores}
        visibilityMode={weatherVis.mode}
        onToggleVisibility={weatherVis.togglePin}
        refreshKey={weatherRefreshKey}
      >
        <SystemControlCenter
          activeTaskCount={activeTasks.length}
          onOpenTaskDrawer={() => setIsTaskDrawerOpen(true)}
          onRefreshAll={handleSystemControlRefreshAll}
          onNavigateWorkflows={() => navigate('/workflows')}
          marketSectors={marketSectors}
        />
      </MarketWeatherRadar>
    </ErrorBoundary>
  ), [
    marketScore,
    marketTrend,
    marketHistoryScores,
    handleSystemControlRefreshAll,
    navigate,
    marketSectors,
    weatherRefreshKey,
    weatherVis.mode,
    weatherVis.togglePin,
    activeTasks.length,
  ]);


  return (
    <div
      data-testid="home-dashboard"
      className="flex h-full w-full flex-col overflow-hidden md:flex-row"
    >
      <div className="flex flex-col flex-1 min-h-0 overflow-hidden px-0 py-0 md:pl-2 md:pr-4 lg:pl-3 lg:pr-6 w-full max-w-none transition-all duration-300 ease-in-out">
        {/* Setup Wizard Overlay */}
        <SetupWizard 
          status={setupStatus} 
          onClose={() => {
            // 双重写入：当次会话 + 跨会话持久化
            sessionStorage.setItem('dsa_setup_wizard_dismissed', 'true');
            localStorage.setItem('dsa_setup_wizard_dismissed', 'true');
            setSetupStatus(prev => prev ? { ...prev, isComplete: true } : null);
          }} 
        />

        <header
          className={`sticky top-0 z-30 flex min-w-0 flex-shrink-0 items-center overflow-visible bg-background/95 backdrop-blur-sm transform-gpu transition-all duration-300 ease-in-out ${
            isFullscreenOrMaximized
              ? "px-3 py-2.5 md:px-5 md:py-3.5"
              : "px-1 py-1.5 md:px-2.5 md:py-2"
          }`}
        >
          <div className="flex min-w-0 flex-1 flex-col gap-2.5 md:flex-row md:items-center">
            <div className="flex min-w-0 flex-1 items-center gap-2.5">
              <button
                onClick={() => setSidebarOpen(true)}
                className="lg:hidden -ml-1 flex-shrink-0 rounded-lg p-1.5 text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
                aria-label={t('home.historyButton')}
              >
                <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
                </svg>
              </button>
              {/* 桌面端：个股栏独立显示/隐藏开关（持久化） */}
              <button
                type="button"
                onClick={() => setStockBarVisible((v) => !v)}
                className="hidden lg:flex -ml-1 flex-shrink-0 rounded-lg p-1.5 text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
                aria-label={stockBarVisible ? '隐藏个股栏' : '显示个股栏'}
              >
                {stockBarVisible ? (
                  <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17.94 17.94A10.07 10.07 0 0112 20c-7 0-11-8-11-8a18.45 18.45 0 015.06-5.94M9.9 4.24A9.12 9.12 0 0112 4c7 0 11 8 11 8a18.5 18.5 0 01-2.16 3.19m-6.72-1.07a3 3 0 11-4.24-4.24M1 1l22 22" />
                  </svg>
                ) : (
                  <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                    <circle cx="12" cy="12" r="3" />
                  </svg>
                )}
              </button>
              <div className="relative min-w-0 flex-1">
                <StockAutocomplete
                  value={query}
                  onChange={setQuery}
                  onSubmit={(stockCode, stockName, selectionSource) => {
                    handleSubmitAnalysis(stockCode, stockName, selectionSource);
                  }}
                  placeholder={t('home.placeholder')}
                  disabled={isAnalyzing}
                  className={inputError ? 'border-danger/50' : undefined}
                />
              </div>
              {analysisSkills.length > 0 ? (
                <div ref={strategyMenuRef} className="relative flex-shrink-0">
                  <button
                    ref={strategyButtonRef}
                    id="strategy-menu-button"
                    type="button"
                    aria-haspopup="menu"
                    aria-expanded={strategyMenuOpen}
                    aria-controls={strategyMenuOpen ? 'strategy-menu' : undefined}
                    onClick={() => setStrategyMenuOpen((open) => !open)}
                    onKeyDown={handleStrategyButtonKeyDown}
                    disabled={isAnalyzing}
                    className="home-surface-button flex h-10 max-w-[8.5rem] items-center gap-1.5 rounded-xl px-3 text-xs text-foreground disabled:cursor-not-allowed disabled:opacity-60 sm:max-w-[11rem]"
                  >
                    <SlidersHorizontal className="h-4 w-4 flex-shrink-0" aria-hidden="true" />
                    <span className="truncate">{selectedStrategy?.name || t('home.strategy')}</span>
                  </button>
                  {strategyMenuOpen ? (
                    <div
                      id="strategy-menu"
                      role="menu"
                      aria-labelledby="strategy-menu-button"
                      onKeyDown={handleStrategyMenuKeyDown}
                      className="absolute right-0 top-11 z-[120] max-h-80 w-[min(18rem,calc(100vw-1.5rem))] overflow-y-auto rounded-xl border border-subtle bg-elevated p-1.5 text-sm text-foreground shadow-2xl"
                    >
                      {strategyOptions.map((option, index) => {
                        const selected = selectedStrategyId === option.id;
                        return (
                          <button
                            key={option.id || 'default'}
                            ref={(node) => {
                              strategyItemRefs.current[index] = node;
                            }}
                            type="button"
                            role="menuitemradio"
                            aria-checked={selected}
                            tabIndex={-1}
                            onClick={() => selectStrategy(option.id)}
                            className="flex w-full items-start gap-2 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-hover"
                          >
                            <Check className={`mt-0.5 h-4 w-4 flex-shrink-0 ${selected ? 'opacity-100' : 'opacity-0'}`} aria-hidden="true" />
                            <span className="min-w-0">
                              <span className="block font-medium">{option.name}</span>
                              <span className="mt-0.5 line-clamp-2 block text-xs leading-5 text-muted-text">{option.description}</span>
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
            <div className="flex min-w-0 flex-1 items-center gap-2.5 flex-wrap sm:flex-nowrap">
              <button
                onClick={handleToggleNotifications}
                className={`flex h-10 w-10 flex-shrink-0 items-center justify-center gap-1.5 rounded-xl border px-0 text-xs font-bold transition-all sm:w-auto sm:px-3 ${
                  pushEnabled
                    ? 'border-blue-500/40 bg-blue-500/10 text-blue-500 hover:bg-blue-500/20'
                    : 'border-subtle bg-surface/60 text-secondary-text hover:border-subtle-hover hover:text-foreground'
                }`}
                aria-label={pushEnabled ? '关闭推送通知' : '开启推送通知'}
              >
                {pushEnabled ? (
                  <BellRing className="hidden w-4 h-4 sm:block" />
                ) : (
                  <BellOff className="hidden w-4 h-4 sm:block" />
                )}
                <span className="sm:hidden text-base leading-none" aria-hidden="true">
                  {pushEnabled ? '🔔' : '🔕'}
                </span>
                <span className="hidden whitespace-nowrap sm:inline">{t('home.notify')}</span>
              </button>

              <Tooltip content={t('theme.toggle')}>
                <ThemeToggle variant="icon" />
              </Tooltip>

              <Tooltip content={t('language.toggle')}>
                <UiLanguageToggle variant="icon" />
              </Tooltip>

              <Button
                type="button"
                variant="secondary"
                size="md"
                isLoading={isMarketReviewRunning}
                loadingText={t('home.submitMarketReview')}
                onClick={() => void handleTriggerMarketReview()}
                className="h-10 shrink-0 whitespace-nowrap px-4"
              >
                <BarChart3 className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span className="whitespace-nowrap">{t('home.marketReview')}</span>
              </Button>
              <button
                type="button"
                onClick={() => handleSubmitAnalysis()}
                disabled={!query || isAnalyzing}
                className="btn-primary flex h-10 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap px-4"
              >
                {isAnalyzing ? (
                  <>
                    <svg className="h-3.5 w-3.5 animate-spin" fill="none" viewBox="0 0 24 24">
                      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                      <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
                    </svg>
                    {t('home.analyzing')}
                  </>
                ) : (
                  t('home.analyze')
                )}
              </button>
            </div>
          </div>
        </header>

        {inputError || (duplicateError && duplicateBannerVisible) ? (
          <div className="px-3 pb-2 md:px-4">
            {inputError ? (
              <InlineAlert
                variant="danger"
                title={t('home.inputInvalid')}
                message={inputError}
                className="rounded-xl px-3 py-2 text-xs shadow-none"
              />
            ) : null}
            {!inputError && duplicateError && duplicateBannerVisible ? (
              <InlineAlert
                variant="warning"
                title={t('home.duplicateTask')}
                message={duplicateError}
                action={(
                  <button
                    type="button"
                    onClick={dismissDuplicateBanner}
                    aria-label={t('common.close')}
                    className="-my-1 -mr-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg opacity-70 transition-colors hover:bg-warning/15 hover:opacity-100"
                  >
                    <X className="h-4 w-4" aria-hidden="true" />
                  </button>
                )}
                className="rounded-xl px-3 py-2 text-xs shadow-none"
              />
            ) : null}
          </div>
        ) : null}

        {setupNeedsAction ? (
          <div className="px-3 pb-2 md:px-4">
            <InlineAlert
              variant="warning"
              title={t('home.setupIncomplete')}
              message={
                setupMissingLabels
                  ? t('home.setupMissingWithLabels', { labels: setupMissingLabels })
                  : t('home.setupMissingGeneric')
              }
              action={(
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => navigate('/settings')}
                >
                  {t('home.goSettings')}
                </Button>
              )}
              className="rounded-xl px-3 py-2 text-xs shadow-none"
            />
          </div>
        ) : null}

        <div className="flex-1 flex min-h-0 overflow-hidden">
          {stockBarVisible && (
            <div
              className={`hidden min-h-0 shrink-0 flex-col overflow-hidden transition-all duration-300 ease-in-out lg:flex ${
                isFullscreenOrMaximized
                  ? "w-84 pl-3 pb-3"
                  : "w-80 pl-2 pb-2.5"
              }`}
            >
              {sidebarContent}
            </div>
          )}

          {sidebarOpen ? (
            <div className="fixed inset-0 z-40 lg:hidden" onClick={() => setSidebarOpen(false)}>
              <div className="page-drawer-overlay absolute inset-0" />
              <div
                className="dashboard-card absolute bottom-0 left-0 top-0 h-full flex w-72 flex-col overflow-hidden min-h-0 !rounded-none !rounded-r-xl p-3 shadow-2xl"
                onClick={(event) => event.stopPropagation()}
              >
                {sidebarContent}
              </div>
            </div>
          ) : null}

          <motion.section
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, delay: 0.1 }}
            ref={dashboardScrollRef}
            data-testid="home-dashboard-scroll"
            className={`flex-1 min-w-0 min-h-0 overflow-x-hidden overflow-y-auto overscroll-contain touch-pan-y transition-all duration-300 ease-in-out ${
              isFullscreenOrMaximized
                ? "px-3 pb-0 md:px-5"
                : "px-0.5 pb-0 md:px-2"
            }`}
            onScroll={(e) => {
              const currentScrollY = e.currentTarget.scrollTop;
              weatherVis.handleScroll(currentScrollY);
              t0Vis.handleScroll(currentScrollY);
              screeningVis.handleScroll(currentScrollY);
              preMarketVis.handleScroll(currentScrollY);
            }}
          >
            {/* 功能模块区：并入主滚动流（连续页面），收起模块 CSS 折叠、保持挂载；
                滚动到子页面顶部时，固定隐藏模块自动展开。 */}
            <div className="shrink-0 pt-0">
              <ModuleCollapse name="weather" visible={weatherVis.visible}>
                <div className={`mb-2 md:mb-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                  {marketWeatherRadarWidget}
                </div>
              </ModuleCollapse>
              <ModuleCollapse name="pre-market" visible={preMarketVis.visible}>
                <div className={`mb-2 md:mb-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                  <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">开盘前市场研判加载失败</div>}>
                    <PreMarketAnalysisPanel
                      visibilityMode={preMarketVis.mode}
                      onToggleVisibility={preMarketVis.togglePin}
                      onSelectStock={handleT0SelectStock}
                    />
                  </ErrorBoundary>
                </div>
              </ModuleCollapse>
              <ModuleCollapse name="screening" visible={screeningVis.visible}>
                <div className={`mb-2 md:mb-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                  <LatestScreeningPanel
                    onSelectStock={handleT0SelectStock}
                    visible={screeningVis.visible}
                    visibilityMode={screeningVis.mode}
                    onToggleVisibility={screeningVis.togglePin}
                  />
                </div>
              </ModuleCollapse>
              <ModuleCollapse name="t0" visible={t0Vis.visible}>
                <div ref={t0SectionRef} className={`pb-2 md:pb-3 flex flex-col gap-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                  <T0WatchlistPanel
                    onSelectStock={handleT0SelectStock}
                    isTracked={isStockTracked}
                    visible={t0Vis.visible}
                    visibilityMode={t0Vis.mode}
                    onToggleVisibility={t0Vis.togglePin}
                  />
                  <T0TradingPredictionDock
                    onSelectStock={handleT0SelectStock}
                    visible={t0Vis.visible}
                  />
                  <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">全市场量化雷达加载失败</div>}>
                    <MarketQuantPanel onSelectStock={handleT0SelectStock} />
                  </ErrorBoundary>
                </div>
              </ModuleCollapse>
            </div>
            {/* 快速恢复条（sticky 置顶）：个股栏被隐藏 / 模块被手动锁定收起时出现。
                原先两条各自渲染，同时命中会叠成两条占高度，这里合并为一条。 */}
            {hasCollapsedModule || !stockBarVisible ? (
              <div
                className={`sticky top-0 z-30 mb-2 ${
                  hasCollapsedModule ? 'flex flex-wrap' : 'hidden lg:flex'
                } items-center gap-1.5 rounded-xl border border-amber-500/25 bg-background/95 backdrop-blur-md px-2.5 py-1.5 text-[11px] text-muted-text shadow-sm`}
              >
                {!stockBarVisible ? (
                  <span className="hidden items-center gap-1.5 lg:flex">
                    <span className="text-amber-400 font-medium shrink-0">🔒 个股栏已隐藏：</span>
                    <button
                      type="button"
                      onClick={() => setStockBarVisible(true)}
                      className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
                    >
                      📊 个股栏 · 点击恢复
                    </button>
                  </span>
                ) : null}
                {hasCollapsedModule ? (
                  <>
                    <span className="text-amber-400 font-medium shrink-0">🔒 已收起（滚动到顶部自动展开）：</span>
                    {weatherVis.mode === 'pinned-closed' && !weatherVis.visible ? (
                      <button
                        type="button"
                        onClick={weatherVis.backToAuto}
                        className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
                      >
                        ☁️ 大盘天气 · 点击恢复
                      </button>
                    ) : null}
                    {preMarketVis.mode === 'pinned-closed' && !preMarketVis.visible ? (
                      <button
                        type="button"
                        onClick={preMarketVis.backToAuto}
                        className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
                      >
                        🌐 开盘前研判 · 点击恢复
                      </button>
                    ) : null}
                    {screeningVis.mode === 'pinned-closed' && !screeningVis.visible ? (
                      <button
                        type="button"
                        onClick={screeningVis.backToAuto}
                        className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
                      >
                        🎯 最新选股成果 · 点击恢复
                      </button>
                    ) : null}
                    {t0Vis.mode === 'pinned-closed' && !t0Vis.visible ? (
                      <button
                        type="button"
                        onClick={t0Vis.backToAuto}
                        className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
                      >
                        🎯 T+0 矩阵 · 点击恢复
                      </button>
                    ) : null}
                  </>
                ) : null}
              </div>
            ) : null}

            {marketReviewNotice ? (
              <div className="mb-3">
                <InlineAlert
                  variant={marketReviewNotice.variant}
                  title={marketReviewNotice.title}
                  message={marketReviewNotice.message}
                  className="rounded-xl px-3 py-2 text-xs shadow-none"
                />
              </div>
            ) : null}

            {marketReviewError ? (
              <div className="mb-3">
                <ApiErrorAlert
                  error={marketReviewError}
                  className="mb-1"
                  onDismiss={() => setMarketReviewError(null)}
                />
              </div>
            ) : null}

            {is409Locked ? (
              <div className="mb-3">
                <InlineAlert
                  variant="danger"
                  title="大盘复盘正在执行中"
                  message="若任务已因意外退出导致卡死（锁未释放），您可尝试强制解锁："
                  className="rounded-xl px-3 py-2 text-xs shadow-none"
                  action={(
                    <Button
                      type="button"
                      variant="primary"
                      size="sm"
                      isLoading={isUnlockingMarketReview}
                      loadingText="解锁中..."
                      onClick={() => void handleForceReleaseLock()}
                      className="whitespace-nowrap shadow-glow-red bg-red-600/90 hover:bg-red-500 border-red-500 text-white"
                    >
                      <X className="h-4 w-4" />
                      强制解锁
                    </Button>
                  )}
                />
              </div>
            ) : null}

            {(marketReviewReport || marketReviewPayload) ? (
              <motion.div
                initial={{ opacity: 0, scale: 0.98 }}
                animate={{ opacity: 1, scale: 1 }}
                transition={{ duration: 0.3 }}
              >
                <MarketReviewReportView
                  content={marketReviewReport || undefined}
                  payload={marketReviewPayload}
                  reportLanguage={liveMarketReviewLanguage}
                  className="mb-3 shadow-soft-card"
                />
              </motion.div>
            ) : null}

            {error ? (
              <ApiErrorAlert
                error={error}
                className="mb-3"
                onDismiss={clearError}
              />
            ) : null}
            {!marketReviewReport && isLoadingReport ? (
              <div className="flex h-full flex-col items-center justify-center">
                <DashboardStateBlock title={t('home.loadingReport')} loading />
              </div>
            ) : !marketReviewReport && selectedReport ? (
              <div
                ref={consoleSectionRef}
                className={isHistoryTrendOpen ? "space-y-4 pb-0 transition-all max-w-none" : "space-y-4 pb-0 transition-all max-w-[100rem]"}
              >
                <div className="flex flex-wrap items-center justify-start sm:justify-end gap-2">
                  {!isMarketReviewHistoryReport ? (
                    <>
                      <Button
                        variant="home-action-ai"
                        size="sm"
                        disabled={isAnalyzing || selectedReport.meta.id === undefined}
                        onClick={handleReanalyze}
                      >
                        <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                        </svg>
                        {t('home.reanalyze')}
                      </Button>
                      <Button
                        variant="home-action-ai"
                        size="sm"
                        disabled={selectedReport.meta.id === undefined}
                        onClick={handleAskFollowUp}
                      >
                        <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
                        </svg>
                        {t('home.askAi')}
                      </Button>
                    </>
                  ) : (
                    <Button
                      variant="home-action-ai"
                      size="sm"
                      disabled={isMarketReviewRunning}
                      isLoading={isMarketReviewRunning}
                      loadingText={t('home.submitMarketReview')}
                      onClick={() => void handleTriggerMarketReview()}
                    >
                      <BarChart3 className="h-4 w-4" />
                      {t('home.rerunMarketReview')}
                    </Button>
                  )}
                  <Button
                    variant="home-action-ai"
                    size="sm"
                    disabled={selectedReport.meta.id === undefined || isHistoryTrendUnavailable}
                    className={isHistoryTrendOpen ? 'border-primary/70 bg-primary/15 text-primary shadow-glow-cyan' : undefined}
                    onClick={() => {
                      if (isHistoryTrendOpen) {
                        closeHistoryTrend();
                        return;
                      }
                      void openHistoryTrend();
                    }}
                  >
                    <BarChart3 className="h-4 w-4" />
                    {t('home.historyTrend')}
                  </Button>
                  <Button
                    variant="home-action-ai"
                    size="sm"
                    disabled={selectedReport.meta.id === undefined}
                    onClick={openMarkdownDrawer}
                  >
                    <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                    </svg>
                    {t('home.fullReport')}
                  </Button>
                </div>
                {isHistoryTrendOpen ? (
                  <StockHistoryTrendDrawer
                    key={`stock-history-${selectedReport.meta.id}`}
                    report={selectedReport}
                    items={stockHistoryItems}
                    total={stockHistoryTotal}
                    hasMore={stockHistoryHasMore}
                    isLoading={isLoadingStockHistory}
                    isLoadingMore={isLoadingMoreStockHistory}
                    error={stockHistoryError}
                    filters={stockHistoryFilters}
                    onClose={closeHistoryTrend}
                    onRangeChange={(range) => void setStockHistoryRange(range)}
                    onLoadMore={() => void loadMoreStockHistory()}
                    onSelectRecord={(recordId) => void selectHistoryItem(recordId)}
                    onRetry={() => void openHistoryTrend()}
                  />
                ) : (
                  <motion.div
                    initial={{ opacity: 0, y: 10 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ duration: 0.4 }}
                  >
                    <ReportSummary
                      data={selectedReport}
                      isHistory
                      onOpenRunFlow={openHistoryRunFlow}
                    />
                  </motion.div>
                )}
              </div>
            ) : !marketReviewReport ? (
              <div className="flex flex-col h-full items-center justify-center gap-8 pb-8">
                <EmptyState
                  title={t('home.startAnalysisTitle')}
                  description={t('home.startAnalysisDescription')}
                  className="max-w-xl border-dashed"
                  icon={(
                    <svg className="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
                    </svg>
                  )}
                />
              </div>
            ) : null}
          </motion.section>
        </div>
      </div>

      {markdownDrawerOpen && selectedReport?.meta.id ? (
        <ReportMarkdownDrawer
          key={selectedReport.meta.id}
          recordId={selectedReport.meta.id}
          stockName={selectedReport.meta.stockName || ''}
          stockCode={selectedReport.meta.stockCode}
          reportLanguage={reportLanguage}
          onClose={closeMarkdownDrawer}
        />
      ) : null}

      {runFlowDrawer.open ? (
        <Drawer
          isOpen={runFlowDrawer.open}
          onClose={closeRunFlowDrawer}
          title={t('runFlow.drawerTitle')}
          width="max-w-[96vw]"
          zIndex={80}
        >
          <RunFlowPanel
            key={`${runFlowDrawer.source.type}-${runFlowDrawer.source.type === 'task' ? runFlowDrawer.source.taskId : runFlowDrawer.source.recordId}`}
            source={runFlowDrawer.source}
            title={runFlowDrawer.title}
          />
        </Drawer>
      ) : null}

      <TaskDrawer
        isOpen={isTaskDrawerOpen}
        onClose={() => setIsTaskDrawerOpen(false)}
        tasks={activeTasks}
        onOpenRunFlow={openTaskRunFlow}
        onCancelTask={handleCancelTask}
        onRefreshTasks={refreshActiveTasks}
      />

      {/* 右下角 T+0 快速定位浮标：定位监控矩阵 + 上下切换监控个股 */}
      <T0QuickNavDock
        codes={t0Watchlist}
        currentCode={selectedReport?.meta.reportType === 'market_review' ? undefined : selectedReport?.meta.stockCode}
        onSelectStock={handleT0SelectStock}
        onJumpToMatrix={jumpToT0Matrix}
      />

    </div>
  );
};

export default HomePage;
