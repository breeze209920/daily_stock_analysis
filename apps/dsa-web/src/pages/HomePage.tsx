import type React from 'react';
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { getParsedApiError, type ParsedApiError } from '../api/error';
import { analysisApi } from '../api/analysis';
import { historyApi } from '../api/history';
import { poolAnalysisApi } from '../api/poolAnalysis';
import { systemConfigApi } from '../api/systemConfig';
import { ApiErrorAlert } from '../components/common/ApiErrorAlert';
import { Button } from '../components/common/Button';
import { InlineAlert } from '../components/common/InlineAlert';
import { DashboardStateBlock } from '../components/dashboard/DashboardStateBlock';
import { lockAppScroll } from '../utils/scrollRoot';

/**
 * 首屏瘦身（2026-10-17）：重面板一律按需加载。
 *
 * 这些面板只在切到对应 TAB 时才渲染，但静态 import 会把它们的代码（以及
 * recharts / lightweight-charts / 预测图表等大依赖）全部塞进首屏 chunk。
 * 改成 lazy 后，首屏只下当前 TAB 需要的代码。
 */
import { SystemControlCenter } from './home/lazyHomePanels';
import { ConsolePanelStack } from './home/ConsolePanelStack';
import { ConsoleBrowseWorkspace } from './home/ConsoleBrowseWorkspace';
import { prefetchT0Console } from './home/prefetchT0Console';
import { HomeHeader } from './home/HomeHeader';
import { MarketWeatherWidget } from './home/MarketWeatherWidget';
import { HomeSidebarLayout } from './home/HomeSidebarLayout';
import { HomeConsoleToolbar } from './home/HomeConsoleToolbar';
import { ModuleCollapse } from './home/homeConsoleUi';
import type { RunFlowDrawerState } from './home/HomeOverlays';
import { HomePanelSkeleton, prefetchMultiStockMonitorPanel, prefetchSimFollowPanel } from './home/lazyHomePanels';
import { HomeSidebarContent } from './home/HomeSidebarContent';
import {
  DEFAULT_CONSOLE_TAB,
  useHomeConsoleNavigation,
} from './home/useHomeConsoleNavigation';
import { useHomeInsights } from './home/useHomeInsights';
import { useHomeStrategySelector } from './home/useHomeStrategySelector';
import { useMarketReviewController } from './home/useMarketReviewController';

const SelectedReportWorkspace = lazy(() =>
  import('./home/SelectedReportWorkspace').then((module) => ({
    default: module.SelectedReportWorkspace,
  })));
const HomeOverlays = lazy(() =>
  import('./home/HomeOverlays').then((module) => ({
    default: module.HomeOverlays,
  })));
const SetupWizard = lazy(() =>
  import('../components/layout/SetupWizard').then((module) => ({
    default: module.SetupWizard,
  })));

import { AgentTradingScene } from '../components/home/AgentTradingScene';
import { AgentDashboardInsights } from '../components/dashboard/AgentDashboardInsights';

import {
  useDashboardLifecycle,
  useHomeDashboardState,
  useRealtimeQuote,
  useScreenMode,
} from '../hooks';
import { useSmartVisibility } from '../hooks/useSmartVisibility';
import { useOptionalAuth } from '../contexts/AuthContext';
import { useUiLanguage } from '../contexts/UiLanguageContext';
import { useStockPoolStore } from '../stores/stockPoolStore';
import { useUIStore } from '../stores/uiStore';
import { requestNotificationPermission, sendNotification } from '../utils/notificationUtils';
import { areStockCodesEquivalent } from '../utils/stockCode';
import { pollIntervalMs } from '../utils/realtime';
import type { SetupStatusResponse } from '../types/systemConfig';
import { normalizeReportLanguage } from '../utils/reportLanguage';
import type { TaskInfo } from '../types/analysis';
import { uiText } from '../i18n/translate';

type StockAnalysisNavigationState = {
  stockCode?: string;
  stockName?: string;
  autoAnalyze?: boolean;
  /** 只打开中控台（池优先，没有报告才提交分析），不强制新跑一次 */
  openConsole?: boolean;
  selectionSource?: string;
};

const DUPLICATE_BANNER_AUTO_DISMISS_MS = 5000;

/** 最近一次全局刷新完成时间的本地存储键：工具栏常驻刷新按钮据此显示「更新 HH:mm」。 */
const GLOBAL_REFRESH_AT_STORAGE_KEY = 'dsa:last-global-refresh-at';

/**
 * 首屏稳定后按顺序预热多少只"池里已有"的个股报告（2026-10-17）。
 * 触摸端没有 hover，这一步是它们点开就能直接上屏的唯一机会；取小值是因为
 * 这台服务器到客户端的链路很慢（约 200ms RTT / 几十 KB/s），多取一只都在抢带宽。
 */
const POOL_REPORT_PREFETCH_COUNT = 4;

/** 吸顶 TAB 卡片条的高度（px）= ConsoleTabBar 的 p-1.5(12) + 按钮 h-8(32) + 上下边框(2)。
 * 「快速恢复条」与 TAB 条同处吸顶栈（见下方渲染处注释），偏移量要含 TAB 条外层 sticky 盒的
 * 上内边距（base 4px / md 6px），否则会压住 TAB 条。
 */
// Sticky offset for the quick-restore bar = tab bar 46px + the tab bar wrapper's own
// top padding (pt-1 = 4px, md:pt-1.5 = 6px) => 50px / 52px. A bare 46px let the
// restore bar cover the tab bar by 6px once both were stuck.
/**
 * 中控台内容区的**唯一**横向内边距来源。
 *
 * 背景：此前「滚动容器 px-0.5/md:px-2」与「每个子块 px-0/md:px-1.5」两级叠加，
 * 桌面端实际内边距 14px、移动端却只有 2px（忽宽忽挤），且模块卡（含这 6px）
 * 与报告区（不含）横向错位 6px。现收口为单点：子块一律不再自带横向 padding，
 * 由滚动容器统一提供，普通态与全屏态各一套值。
 */
const CONSOLE_CONTENT_PAD = 'px-2 md:px-3';
const CONSOLE_CONTENT_PAD_FULLSCREEN = 'px-4 md:px-6';
/**
 * 中控台统一骨架（2026-10-17）：
 * - 宽度：所有状态（加载占位 / 已加载报告 / 历史趋势）共用同一个上限，避免"窄卡→全宽"跳变；
 * - 节奏：模块之间统一 8px，不再混用 8/12px；
 * - 圆角/内边距：统一 rounded-xl + 小屏 p-3 / 大屏 p-4。
 */
const CONSOLE_MAX_W = 'mx-auto w-full max-w-[100rem]';
const CONSOLE_CARD = 'rounded-xl border border-border/45 bg-background/25';
/** 被误填成账号名的权益 / 身份占位词：命中时改用真实登录名。 */
const OPERATOR_PLACEHOLDER_NAMES = new Set([
  '授权用户',
  '高级用户',
  '试用用户',
  '管理员',
  '本地账户',
  '访客',
]);

/**
 * 模块折叠容器：隐藏时 CSS 折叠（grid-rows 0fr）而非卸载，
 * 保持面板挂载避免重复拉取数据，并用过渡动画实现无缝展开/收起。
 */
const HomePage: React.FC = () => {
  const { notificationsEnabled, setNotificationsEnabled } = useUIStore();
  /** 屏上报告来自公共池时的元信息（"更新于 X 前 / 正在后台刷新"轻提示用） */
  const poolReport = useStockPoolStore((state) => state.poolReport);
  const optionalAuth = useOptionalAuth();
  const authorizationEnabled = Boolean(optionalAuth?.platformEnabled || optionalAuth?.accessInfo);
  /**
   * 大屏操作员身份：平台模式下取真实账号名（display_name → username → 邮箱前缀），
   * 老版本地口令模式没有账号概念，统一按「本地账户」展示。
   * display_name 可能被填成权益套餐名（如「授权用户」「高级用户」），
   * 这类占位值不能当作账号名，命中时回退到 username / 邮箱前缀。
   */
  const rawDisplayName = (optionalAuth?.platformUser?.display_name || '').trim();
  const loginName = (
    optionalAuth?.platformUser?.username
    || optionalAuth?.platformUser?.email?.split('@')[0]
    || ''
  ).trim();
  const operatorName = (
    rawDisplayName && !OPERATOR_PLACEHOLDER_NAMES.has(rawDisplayName)
      ? rawDisplayName
      : loginName
  ).trim();
  const accessLabel = optionalAuth?.accessInfo?.label ?? '';
  const operatorTier = accessLabel === '注册版'
    ? '授权用户'
    : accessLabel === '试用版'
      ? '试用用户'
      : accessLabel || (optionalAuth?.platformEnabled ? '未授权' : '本地账户');
  const operatorBinding = optionalAuth?.loggedIn
    ? `本机已绑定${optionalAuth?.machineCode ? ` · ${optionalAuth.machineCode.slice(-4).toUpperCase()}` : ''}`
    : '未绑定设备';
  const navigate = useNavigate();
  const location = useLocation();
  const { language: uiLanguage, t } = useUiLanguage();
  const { isFullscreenOrMaximized } = useScreenMode();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  useEffect(() => {
    if (!sidebarOpen) return undefined;
    // 首页滚动发生在 dashboard section 内，body 本身不滚动；统一走 lockAppScroll 锁定真实滚动容器
    return lockAppScroll();
  }, [sidebarOpen]);

  const [weatherRefreshKey, setWeatherRefreshKey] = useState(0); // 系统控制中心刷新按钮 → 天气雷达刷新信号
  const [deleteStockError, setDeleteStockError] = useState<ParsedApiError | null>(null);
  const [runFlowDrawer, setRunFlowDrawer] = useState<RunFlowDrawerState>({ open: false });
  const [duplicateBannerVisible, setDuplicateBannerVisible] = useState(false);
  const duplicateBannerTimer = useRef<number | null>(null);
  const dashboardScrollRef = useRef<HTMLElement | null>(null);
  const [setupStatus, setSetupStatus] = useState<SetupStatusResponse | null>(null);
  // 天气雷达 / T+0 矩阵智能显隐（auto 随滚动显隐，pinned 手动锁定）
  // 天气模块默认「智能跟随」（常驻页面流）：它是「开盘前研判」入口所在的那张卡，
  // 默认收起会让入口在第一屏彻底看不见（2026-10-16 用户反馈后调整默认值）。
  // 已手动固定隐藏过的浏览器仍沿用本地存的模式。
  const weatherVis = useSmartVisibility('dsa_weather_vis_mode', 'auto');
  // 【不要】再给天气加"随滚动折叠"：它在吸顶 TAB 条的**上方**，折叠会改变 TAB 条的
  // 静态偏移，从而把吸顶条从"未吸顶"直接顶到"吸顶"（或反向），看着就是 TAB 条上下跳。
  // 2026-10-08 真机复现：auto 模式 + 阈值 160 时，滚动锚定会把 scrollTop 的补偿值再喂回
  // 阈值判断，形成自激振荡 —— 实测 scrollTop 在 112↔177 之间来回、天气高度在 110↔176
  // 之间反复动画、永不停止（旧注释里"锚定方向一致所以不抖动"的判断是错的）。
  // 天气现在就像普通模块一样随页面滚出视口，TAB 条滚过它后自然吸顶，布局不会跳。
  const t0Vis = useSmartVisibility('dsa_t0_vis_mode');
  // 最新选股成果默认智能跟随滚动（不锁定，避免挡住下方内容）；用户可固定/隐藏
  const screeningVis = useSmartVisibility('dsa_screening_vis_mode', 'auto');
  // 开盘前市场研判：默认跟随智能显隐；入口在天气卡的操作组里，面板仍渲染在模块区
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
    consoleTarget,
    openConsoleForStock,
    clearConsoleTarget,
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

  const {
    analysisSkills,
    selectedStrategy,
    selectedAnalysisSkills,
    strategyOptions,
    selectedStrategyId,
    strategyMenuOpen,
    strategyMenuRef,
    strategyButtonRef,
    strategyItemRefs,
    setStrategyMenuOpen,
    selectStrategy,
    handleStrategyButtonKeyDown,
    handleStrategyMenuKeyDown,
  } = useHomeStrategySelector(t);

  const {
    marketReviewReport,
    marketReviewPayload,
    marketReviewNotice,
    marketReviewError,
    setMarketReviewError,
    is409Locked,
    isUnlockingMarketReview,
    isMarketReviewRunning,
    clearMarketReviewState,
    handleForceReleaseLock,
    handleTriggerMarketReview,
  } = useMarketReviewController({
    dashboardScrollRef,
    notify,
    refreshMarketReviewHistory,
    t,
  });

  const {
    activeConsoleTab,
    consoleTabs,
    tabBarTopRef,
    tabBarStickyRef,
    restoreBarRef,
    consoleSectionRef,
    t0SectionRef,
    openConsoleTab,
    tabActivated,
    setConsoleModuleRef,
    hasCollapsedModule,
  } = useHomeConsoleNavigation({
    dashboardScrollRef,
    selectedReport,
    consoleTarget,
    isLoadingReport,
    marketReviewReport,
    marketReviewPayload,
    weatherVis,
    preMarketVis,
    screeningVis,
    t0Vis,
  });

  // 中控台 tab 预热：悬停 / 触摸 / 聚焦即预取懒加载 chunk 与首屏数据，
  // 抹平「点开后先下 chunk、再等接口」的转圈（目前只有 T+0 面板有独立数据预热）。
  const handlePrefetchConsoleTab = useCallback((id: string) => {
    if (id === 't0') prefetchT0Console();
    if (id === 'multi-monitor') prefetchMultiStockMonitorPanel();
    if (id === 'follow') prefetchSimFollowPanel();
  }, []);

  /** 当前页签的展示名（含页签条之外的隐藏模块）：用于报告区顶部标注「下方为 XX 模块」 */
  const activeConsoleTabLabel = useMemo(() => {
    const matched = consoleTabs.find((tab) => tab.id === activeConsoleTab);
    if (matched) return matched.label;
    if (activeConsoleTab === 'pre-market') return '开盘前研判';
    if (activeConsoleTab === 'review') return '大盘复盘';
    if (activeConsoleTab === 'tasks') return '任务';
    return activeConsoleTab;
  }, [consoleTabs, activeConsoleTab]);

  const {
    mergedStockBarItems,
    marketScore,
    marketTrend,
    marketHistoryScores,
    taskProgressByCode,
    overviewWatchlist,
    dailySignals,
    signalsLoading,
    loadDailySignals,
  } = useHomeInsights({
    marketReviewHistoryItems,
    stockBarItems,
    activeTasks,
    t,
  });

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

  // ---- 定时刷新大盘天气 (Market Weather)----
  // 盘中 30s、收盘后 2 分钟：复盘数据在休市后基本不再变化，没必要持续 30s 打接口
  useEffect(() => {
    const timer = setInterval(() => {
      // 传入 true 表示静默刷新，不显示 loading
      void refreshMarketReviewHistory(true);
    }, pollIntervalMs(30_000, 120_000));
    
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
    let idleId: number | null = null;
    const scheduler = window as Window & {
      requestIdleCallback?: (callback: () => void, options?: { timeout: number }) => number;
      cancelIdleCallback?: (id: number) => void;
    };
    const checkSetupStatus = () => {
      const dismissed =
        sessionStorage.getItem('dsa_setup_wizard_dismissed') === 'true' ||
        localStorage.getItem('dsa_setup_wizard_dismissed') === 'true';
      if (dismissed) return;
      systemConfigApi.getSetupStatus()
        .then((status) => {
          if (active) setSetupStatus(status);
        })
        .catch(() => {
          // API 失败时视为已完成，不弹向导
          if (active) setSetupStatus(null);
        });
    };

    if (scheduler.requestIdleCallback) {
      idleId = scheduler.requestIdleCallback(checkSetupStatus, { timeout: 2000 });
    } else {
      idleId = window.setTimeout(checkSetupStatus, 600);
    }

    return () => {
      active = false;
      if (idleId === null) return;
      if (scheduler.cancelIdleCallback) scheduler.cancelIdleCallback(idleId);
      else window.clearTimeout(idleId);
    };
  }, []);

  const reportLanguage = normalizeReportLanguage(selectedReport?.meta.reportLanguage);
  const liveMarketReviewLanguage = normalizeReportLanguage(marketReviewPayload?.language);
  const isMarketReviewHistoryReport = selectedReport?.meta.reportType === 'market_review';
  const isHistoryTrendUnavailable = !selectedReport || !selectedReport.meta.stockCode;

  // 中控台「正在浏览」标识：个股名 + 代码（市场复盘不适用）。
  // 中控台内容很长，滚动后容易忘了当前看的是哪只票，所以顶部常驻一个标识 + 一层浅水印。
  // 乐观态（刚点开、报告还没到）也要显示名字：否则用户在"点了没反应"的空窗里没有任何反馈。
  const consoleReportMatchesTarget = consoleTarget
    ? !!selectedReport && areStockCodesEquivalent(selectedReport.meta.stockCode || '', consoleTarget.code)
    : true;
  const pendingConsoleTarget = consoleReportMatchesTarget ? null : consoleTarget;
  const consoleStockName = (
    selectedReport?.meta.stockName || pendingConsoleTarget?.name || ''
  ).trim();
  const consoleStockCode = (
    selectedReport?.meta.stockCode || pendingConsoleTarget?.code || ''
  ).trim();
  const { quote: consoleLiveQuote } = useRealtimeQuote(
    isMarketReviewHistoryReport ? null : consoleStockCode || null,
    // 中控台当前查看的个股：后端据此走 0.5s 行情快通道，价格不再被全量订阅的 5s/10s 节奏拖慢
    { focus: true },
  );
  const consoleStockPrice = typeof consoleLiveQuote?.price === 'number'
    ? consoleLiveQuote.price
    : typeof selectedReport?.meta.currentPrice === 'number'
      ? selectedReport.meta.currentPrice
      : null;
  const consoleStockChangePct = typeof consoleLiveQuote?.changePct === 'number'
    ? consoleLiveQuote.changePct
    : typeof selectedReport?.meta.changePct === 'number'
      ? selectedReport.meta.changePct
      : null;
  const consoleStockLabel =
    isMarketReviewHistoryReport || (!consoleStockName && !consoleStockCode)
      ? ''
      : [consoleStockName, consoleStockCode].filter(Boolean).join(' ');

  // 乐观态对应的分析任务（拿进度/阶段文案）；没有任务时按"启动中"处理
  const pendingTask = useMemo(() => {
    if (!pendingConsoleTarget) return null;
    return (
      activeTasks.find(
        (task) =>
          task.stockCode !== 'MARKET'
          && areStockCodesEquivalent(task.stockCode, pendingConsoleTarget.code),
      ) ?? null
    );
  }, [activeTasks, pendingConsoleTarget]);
  const analyzingTarget = !!(pendingConsoleTarget && (pendingTask || pendingConsoleTarget.analyzing));
  const pendingTaskProgress = Math.max(0, Math.min(100, Math.round(pendingTask?.progress ?? 0)));

  // 分析任务失败/被取消：撤掉乐观态，别让控制台一直挂着"正在分析"
  useEffect(() => {
    if (!pendingConsoleTarget || !pendingTask) return;
    if (pendingTask.status === 'failed' || pendingTask.status === 'cancelled') {
      clearConsoleTarget();
    }
  }, [pendingConsoleTarget, pendingTask, clearConsoleTarget]);

  // 水印外观来自「设置 → 系统 → 中控台水印」，改完即时生效（无需刷新）
  const consoleWatermark = useUIStore((state) => state.consoleWatermark);

  // 水印文字 = 可选自定义前缀 + 个股名，例如「正在浏览 华谊集团 600623」
  const consoleWatermarkText = useMemo(() => {
    const prefix = consoleWatermark.prefixEnabled ? consoleWatermark.prefix.trim() : '';
    return prefix ? `${prefix} ${consoleStockLabel}` : consoleStockLabel;
  }, [consoleStockLabel, consoleWatermark.prefix, consoleWatermark.prefixEnabled]);

  useEffect(() => {
    if (!isHistoryTrendUnavailable || !isHistoryTrendOpen) {
      return;
    }
    closeHistoryTrend();
  }, [closeHistoryTrend, isHistoryTrendOpen, isHistoryTrendUnavailable]);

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
      forceRefresh = false,
    ) => {
      void submitAnalysis({
        stockCode,
        stockName,
        originalQuery: query,
        selectionSource: selectionSource ?? 'manual',
        forceRefresh,
        skills: selectedAnalysisSkills,
      });
    },
    [query, selectedAnalysisSkills, submitAnalysis],
  );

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

  // 个股栏快捷重新分析：显式 forceRefresh，确保已有本账户记录时也真正重跑，
  // 而不是被 submitAnalysis 的“已有记录直接打开”分支截住。
  const handleReanalyzeStockBarItem = useCallback(
    (stockCode: string, stockName: string) => handleSubmitAnalysis(stockCode, stockName, 'manual', true),
    [handleSubmitAnalysis],
  );

  /**
   * 「池↻更新」：把公共池里那份**照搬**成本账户的一条历史（2026-10-17 用户诉求 ①）。
   *
   * 口径：不重跑模型、秒回；落完立刻刷新个股栏并打开本账户这份 ——
   * 之后它和本账户自己跑出来的记录完全一样（能看诊断、能删、能重新分析）。
   */
  const handleImportPoolNewer = useCallback(
    async (stockCode: string) => {
      const code = (stockCode || '').trim();
      if (!code) return;
      try {
        const imported = await poolAnalysisApi.importToAccount(code);
        if (!imported?.ok || !imported.recordId) return;
        await refreshStockBar();
        clearMarketReviewState();
        useStockPoolStore.getState().markConsoleNav();
        await selectHistoryItem(imported.recordId);
      } catch {
        /* 导入失败不影响浏览：用户仍可点卡片看池里那份、或点「重新分析」 */
      }
    },
    [clearMarketReviewState, refreshStockBar, selectHistoryItem],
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

  /**
   * 池优先的"只看不提交"：命中公共池 → 立刻上屏（不等待、不提交任务）；
   * 报告旧了（stale）才在后台静默重跑，用户继续读旧的。
   *
   * 返回 false = 池里没有这只票，调用方自己决定要不要提交分析。
   */
  const showPoolReportFor = useCallback(
    async (stockCode: string, stockName?: string) => {
      const queryText = (stockCode || '').trim();
      if (!queryText) return false;
      // ① 先把控制台切到这只票（乐观态：点开就有反应，不等任何网络）
      openConsoleForStock({ code: queryText, name: stockName });
      useStockPoolStore.getState().markConsoleNav();
      try {
        // 命中缓存 / 悬停预取在途 → 立即返回，不再打接口（池里那只票"秒开"的关键）
        const pooled = await useStockPoolStore.getState().loadPoolReport(queryText);
        if (pooled?.available && pooled.report) {
          useStockPoolStore.getState().showPoolReport(pooled.report, {
            poolId: pooled.poolId,
            generatedAt: pooled.generatedAt,
            stale: pooled.stale,
            source: pooled.source,
          });
          if (pooled.stale) {
            // ② 池里的报告旧了 → 后台静默刷新（读旧的，新报告回来自动换）
            handleSubmitAnalysis(queryText, stockName ?? '', 'manual', true);
          }
          return true;
        }
      } catch {
        /* 池不可用（网络/服务异常）→ 退回"提交分析"路径 */
      }
      return false;
    },
    [handleSubmitAnalysis, openConsoleForStock],
  );

  /**
   * 池优先、池里真的没有才提交分析。
   *
   * 所有"点开一只票就想看看"的入口共用它（榜单、T+0 矩阵、资讯信号、个股栏里的池条目…）：
   * 别人跑过的报告直接看，顺手把结果写回池子给下一个账户用。
   */
  const openBrowseOrAnalyze = useCallback(
    async (stockCode: string, stockName?: string) => {
      const queryText = (stockCode || '').trim();
      if (!queryText) return;
      if (await showPoolReportFor(queryText, stockName)) return;
      openConsoleForStock({ code: queryText, name: stockName, analyzing: true });
      useStockPoolStore.getState().markConsoleNav();
      handleSubmitAnalysis(queryText, stockName ?? '', 'manual');
    },
    [handleSubmitAnalysis, openConsoleForStock, showPoolReportFor],
  );

  const handleHistoryItemClick = useCallback((recordId: number) => {
    clearMarketReviewState();

    // 大盘复盘历史（MARKET）与个股一致：直接极速加载历史报告快照。
    // 如需重新复盘，使用顶部「大盘复盘」按钮或报告内的「重新复盘」按钮，避免误触发新任务。
    // 实时的行情数据将在 ReportOverview 中通过自动轮询获取更新
    const clicked = mergedStockBarItems.find((item) => item.id === recordId);
    if (clicked?.poolOnly) {
      // 池条目：本账户没有这条记录，`/history/{id}` 必然 404 → 走池读取（点开即看）
      setSidebarOpen(false);
      void openBrowseOrAnalyze(clicked.stockCode, clicked.stockName);
      return;
    }
    if (clicked?.stockCode) {
      // 点击瞬间就切控制台（乐观态）：不等报告 JSON 回来
      openConsoleForStock({
        code: clicked.stockCode,
        name: clicked.stockName,
        recordId,
      });
    }
    useStockPoolStore.getState().markConsoleNav();
    void selectHistoryItem(recordId);

    setSidebarOpen(false);
  }, [clearMarketReviewState, mergedStockBarItems, openBrowseOrAnalyze, openConsoleForStock, selectHistoryItem]);

  /** 在个股栏里找这只票（按代码等价或名称匹配；MARKET 大盘记录不算） */
  const findStockBarItem = useCallback(
    (stockCode: string, stockName?: string) => {
      const queryText = (stockCode || '').trim();
      if (!queryText) return undefined;
      const normalizedName = (stockName || '').trim().toLowerCase();
      const normalizedQuery = queryText.toLowerCase();
      return mergedStockBarItems.find((i) => {
        if (i.stockCode === 'MARKET') return false;
        if (areStockCodesEquivalent(i.stockCode, queryText)) return true;
        const itemName = (i.stockName || '').trim().toLowerCase();
        return itemName !== '' && (itemName === normalizedQuery || itemName === normalizedName);
      });
    },
    [mergedStockBarItems],
  );

  /** 命中个股栏：打开那只票的中控台（含已有报告）——两条入口共用这一段 */
  const openTrackedStockConsole = useCallback(
    (item: { stockCode: string; stockName?: string; id: number }) => {
      clearMarketReviewState();
      openConsoleForStock({ code: item.stockCode, name: item.stockName, recordId: item.id });
      useStockPoolStore.getState().markConsoleNav();
      void selectHistoryItem(item.id);
      setSidebarOpen(false);
    },
    [clearMarketReviewState, openConsoleForStock, selectHistoryItem],
  );

  /**
   * 首页统一选股入口（个股栏/公共池都未命中时才提交分析）：
   * - 已在个股栏 → 直接打开已有中控台，不重复分析
   * - 公共池已有报告 → 直接打开，不重复分析
   * - 两边都没有 → 提交深度分析；完成后服务端写回公共池
   *
   * 适用于"搜索/提交"这类**明确意图是产出报告**的入口。
   */
  const handleOpenOrAnalyzeStock = useCallback(
    async (
      stockCode: string,
      stockName?: string,
      selectionSource?: 'manual' | 'autocomplete' | 'import' | 'image',
    ) => {
      const queryText = (stockCode || '').trim();
      if (!queryText) return;
      const item = findStockBarItem(queryText, stockName);
      // 池条目（`id < 0`）不算"本账户有记录"：这是"我要我自己的报告"的入口，
      // 命中池也照样跑一次并写回池子（池里那份留给别的账户）
      if (item && !item.poolOnly) {
        openTrackedStockConsole(item);
        return;
      }
    // 跨用户公共池优先：其他用户已经生成过这份报告时直接打开，不再重复消耗模型。
    if (await showPoolReportFor(queryText, stockName)) return;
    // 公共池也确实没有 → 才提交深度分析；完成后由服务端自动写回公共池。
    // 同时立刻把控制台切到"正在分析 <该股>"，用户不用盯着空态等任务跑完。
      openConsoleForStock({ code: queryText, name: stockName, analyzing: true });
      useStockPoolStore.getState().markConsoleNav();
      handleSubmitAnalysis(queryText, stockName ?? '', selectionSource ?? 'manual');
    },
    [
      findStockBarItem,
      handleSubmitAnalysis,
      openConsoleForStock,
      openTrackedStockConsole,
      showPoolReportFor,
    ],
  );

  /**
   * 只浏览、不提交分析（2026-10-16 用户反馈新增）：
   * 点「四价强弱榜」这类**榜单**里的票时，行情/凯利/引擎信号本来就能实时取到，
   * 用户只是想看看 —— 顺手提交一个深度分析任务既慢又浪费（实测会看到"正在分析 启动中"）。
   * 命中个股栏照旧打开已有报告；未命中只切到浏览态，把"要不要生成报告"交给用户点「深度分析」。
   */
  const handleBrowseStock = useCallback(
    async (stockCode: string, stockName?: string) => {
      const queryText = (stockCode || '').trim();
      if (!queryText) return;
      const item = findStockBarItem(queryText, stockName);
      // 本账户有自己的记录（id 为正）→ 直接打开那份；池条目（id 为负）走下面"读池"那条路
      if (item && !item.poolOnly) {
        openTrackedStockConsole(item);
        return;
      }
      // 公共池优先：任何人跑过的报告都直接渲染（不提交任务、不显示"正在分析"）；
      // 池里真的没有才提交分析（并把结果写回池子，给下一个账户直接用）
      await openBrowseOrAnalyze(queryText, stockName);
    },
    [findStockBarItem, openBrowseOrAnalyze, openTrackedStockConsole],
  );

  /**
   * 「当前查看」置顶卡点击 → 一键回到中控台（用户 2026-12-26 定稿）。
   *
   * 与「重新点一次股票」的区别：这里不重新拉取报告、不重置选中态，
   * 只复用中控台滚动定位（markConsoleNav）；若当前停在大盘复盘页签，
   * 先切回默认页签，等页签渲染出中控台后再触发定位。
   */
  const handleReturnToConsole = useCallback(() => {
    setSidebarOpen(false);
    if (activeConsoleTab === 'review') {
      openConsoleTab(DEFAULT_CONSOLE_TAB);
      window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => {
          useStockPoolStore.getState().markConsoleNav();
        });
      });
      return;
    }
    useStockPoolStore.getState().markConsoleNav();
  }, [activeConsoleTab, openConsoleTab]);

  /** 「最近查看」标题行点击 → 打开该股中控台（复用只浏览不强制分析的入口） */
  const handleSelectRecentStock = useCallback((code: string, name?: string) => {
    setSidebarOpen(false);
    void handleBrowseStock(code, name);
  }, [handleBrowseStock]);

  /**
   * 其它页面（如模拟盘持仓）带代码跳进来时：
   * `openConsole` → 直接打开该股中控台（池优先、没有报告才提交分析）；
   * `autoAnalyze` → 保持旧语义，强制提交一次分析。
   */
  useEffect(() => {
    const state = location.state as StockAnalysisNavigationState | null;
    const stockCode = typeof state?.stockCode === 'string' ? state.stockCode.trim() : '';
    if (!stockCode) {
      return;
    }
    const stockName = typeof state?.stockName === 'string' ? state.stockName.trim() : '';
    setQuery(stockCode);
    navigate(location.pathname, { replace: true, state: null });
    if (state?.openConsole) {
      void openBrowseOrAnalyze(stockCode, stockName || undefined);
      return;
    }
    if (state?.autoAnalyze) {
      handleSubmitAnalysis(stockCode, stockName || undefined, 'import');
    }
  }, [
    handleSubmitAnalysis,
    location.pathname,
    location.state,
    navigate,
    openBrowseOrAnalyze,
    setQuery,
  ]);

  const isStockTracked = useCallback(
    (code: string) =>
      mergedStockBarItems.some(
        (i) => i.stockCode !== 'MARKET' && areStockCodesEquivalent(i.stockCode, code),
      ),
    [mergedStockBarItems],
  );

  /** 个股栏里"池里已有"的代码（去重后取前几只）——预热用，键是字符串所以列表抖动不会反复触发 */
  const poolReportPrefetchKey = useMemo(
    () =>
      Array.from(
        new Set(
          mergedStockBarItems
            .filter((item) => item.poolOnly && item.stockCode && item.stockCode !== 'MARKET')
            .map((item) => item.stockCode),
        ),
      )
        .slice(0, POOL_REPORT_PREFETCH_COUNT)
        .join(','),
    [mergedStockBarItems],
  );

  /**
   * 池报告预热：首屏稳定后按顺序把这几只的池报告取进缓存，
   * 于是**第一次**点它们也能直接上屏（不必等一次网络往返）。
   * **串行**取（上一份回来再取下一份）：一份 10~30KB，在慢链路上并发四份会把用户
   * 真正点开的那只挤在后面 —— 预热是为了更快，不能反过来拖慢点开。
   */
  useEffect(() => {
    if (!poolReportPrefetchKey) return;
    const codes = poolReportPrefetchKey.split(',').filter(Boolean);
    let cancelled = false;
    const run = async () => {
      await new Promise((resolve) => window.setTimeout(resolve, 1500));
      for (const code of codes) {
        if (cancelled) return;
        // loadPoolReport 命中缓存会立刻返回；没命中就等这一份取完再继续
        await useStockPoolStore.getState().loadPoolReport(code);
        await new Promise((resolve) => window.setTimeout(resolve, 200));
      }
    };
    void run();
    return () => {
      cancelled = true;
    };
  }, [poolReportPrefetchKey]);

  const [isTaskDrawerOpen, setIsTaskDrawerOpen] = useState(false);
  /** 大屏工作台展开态：中枢/天气、系统控制中心等模块收进大屏卡片，默认只露一行状态。 */
  const [workbenchOpen, setWorkbenchOpen] = useState(false);
  /** 最近一次全局刷新完成时间（毫秒）：工具栏常驻刷新按钮旁展示「更新 HH:mm」，跨刷新保留。 */
  const [lastRefreshedAt, setLastRefreshedAt] = useState<number | null>(() => {
    try {
      const raw = window.localStorage.getItem(GLOBAL_REFRESH_AT_STORAGE_KEY);
      const parsed = raw ? Number(raw) : NaN;
      return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
    } catch {
      return null;
    }
  });
  const [globalRefreshing, setGlobalRefreshing] = useState(false);
  const globalRefreshBusyRef = useRef(false);

  const handleSystemControlRefreshAll = useCallback(async () => {
    if (globalRefreshBusyRef.current) return;
    globalRefreshBusyRef.current = true;
    setGlobalRefreshing(true);
    try {
      setWeatherRefreshKey((k) => k + 1);
      await Promise.all([
        refreshMarketReviewHistory(true),
        refreshStockBar(),
        refreshActiveTasks(),
      ]);
      const now = Date.now();
      setLastRefreshedAt(now);
      try {
        window.localStorage.setItem(GLOBAL_REFRESH_AT_STORAGE_KEY, String(now));
      } catch {
        /* 本地存储不可用时仅不持久化，不影响刷新结果 */
      }
    } finally {
      globalRefreshBusyRef.current = false;
      setGlobalRefreshing(false);
    }
  }, [refreshMarketReviewHistory, refreshStockBar, refreshActiveTasks]);

  const marketWeatherRadarWidget = (
    <MarketWeatherWidget
      score={marketScore}
      trend={marketTrend}
      visibility={weatherVis}
      refreshKey={weatherRefreshKey}
    />
  );

  /** 系统控制中心：独立于天气模块渲染，天气收起时仍可操作。 */
  const systemControlWidget = (
    <SystemControlCenter
      activeTaskCount={activeTasks.length}
      onOpenTaskDrawer={() => setIsTaskDrawerOpen(true)}
      onRefreshAll={handleSystemControlRefreshAll}
      isRefreshing={globalRefreshing}
      onNavigateWorkflows={() => navigate('/workflows')}
      onOpenPreMarket={() => openConsoleTab('pre-market')}
      preMarketActive={activeConsoleTab === 'pre-market'}
      onOpenMarketReview={() => openConsoleTab('review')}
      marketReviewActive={activeConsoleTab === 'review'}
    />
  );

  /** 实时推理中枢：研判面板与天气雷达共用一张卡、一个标的输入、一条页签。 */
  const reasoningHubWidget = (
    <AgentDashboardInsights weatherSlot={marketWeatherRadarWidget} />
  );

  /**
   * 大屏工作台内容：把 TAB 条上方原先散落的两个模块（实时推理中枢 + 天气、系统控制中心）
   * 收进 AgentTradingScene 的折叠工作台，与大屏自带的 Agent 控制台、模块验收同屏可操作。
   * 天气仍沿用 useSmartVisibility 的显隐语义（auto 常显、pinned-closed 可由恢复条找回）。
   */
  const sceneWorkbenchWidget = (
    <>
      <ModuleCollapse name="weather" visible={weatherVis.visible}>
        <div className="mb-1">{reasoningHubWidget}</div>
      </ModuleCollapse>
      <div
        data-testid="home-system-control-strip"
        className="mb-1 flex w-full justify-end"
      >
        {systemControlWidget}
      </div>
    </>
  );

  return (
    <div
      data-testid="home-dashboard"
      className="flex h-full w-full flex-col overflow-hidden md:flex-row"
    >
      <div className="flex flex-col flex-1 min-h-0 overflow-hidden px-0 py-0 md:pl-2 md:pr-4 lg:pl-3 lg:pr-6 w-full max-w-none transition-all duration-300 ease-in-out">
        {setupStatus && !setupStatus.isComplete ? (
          <Suspense fallback={null}>
            <SetupWizard
              status={setupStatus}
              onClose={() => {
                sessionStorage.setItem('dsa_setup_wizard_dismissed', 'true');
                localStorage.setItem('dsa_setup_wizard_dismissed', 'true');
                setSetupStatus((previous) => (
                  previous ? { ...previous, isComplete: true } : null
                ));
              }}
            />
          </Suspense>
        ) : null}

        <HomeHeader
          query={query}
          onQueryChange={setQuery}
          onAnalyze={handleOpenOrAnalyzeStock}
          inputError={inputError ?? null}
          duplicateError={duplicateError ?? null}
          duplicateBannerVisible={duplicateBannerVisible}
          onDismissDuplicateBanner={dismissDuplicateBanner}
          isAnalyzing={isAnalyzing}
          isFullscreenOrMaximized={isFullscreenOrMaximized}
          onOpenSidebar={() => setSidebarOpen(true)}
          showStrategyMenu={analysisSkills.length > 0}
          strategyMenuOpen={strategyMenuOpen}
          onToggleStrategyMenu={() => setStrategyMenuOpen((open) => !open)}
          onStrategyButtonKeyDown={handleStrategyButtonKeyDown}
          onStrategyMenuKeyDown={handleStrategyMenuKeyDown}
          strategyButtonRef={strategyButtonRef}
          strategyMenuRef={strategyMenuRef}
          strategyItemRefs={strategyItemRefs}
          strategyOptions={strategyOptions}
          selectedStrategyId={selectedStrategyId}
          selectedStrategy={selectedStrategy}
          onSelectStrategy={selectStrategy}
          notificationsEnabled={pushEnabled}
          onToggleNotifications={handleToggleNotifications}
          isMarketReviewRunning={isMarketReviewRunning}
          onTriggerMarketReview={() => {
            // 用户主动复盘时明确切到 review tab：自动接管现在只在「首次就绪且无个股在看」时发生，
            // 不放这一下，已有个股报告在屏时点复盘会没有可见反馈。
            openConsoleTab('review');
            void handleTriggerMarketReview();
          }}
          activeTaskCount={activeTasks.length}
          onOpenTaskDrawer={() => setIsTaskDrawerOpen(true)}
          onSelectAlertLog={(log) => handleOpenOrAnalyzeStock(log.code)}
          setupNeedsAction={setupNeedsAction}
          setupMissingLabels={setupMissingLabels}
          onOpenSettings={() => navigate('/settings')}
          t={t}
        />

        <div className="flex-1 flex min-h-0 overflow-hidden">
          <HomeSidebarLayout
            mobileOpen={sidebarOpen}
            onCloseMobile={() => setSidebarOpen(false)}
            isFullscreenOrMaximized={isFullscreenOrMaximized}
          >
            <HomeSidebarContent
              activeTasks={activeTasks}
              authorizationEnabled={authorizationEnabled}
              deleteStockError={deleteStockError}
              handleCancelTask={handleCancelTask}
              handleDeleteStock={handleDeleteStock}
              handleHistoryItemClick={handleHistoryItemClick}
              handleImportPoolNewer={(code) => void handleImportPoolNewer(code)}
              handleReanalyzeStockBarItem={handleReanalyzeStockBarItem}
              handleSubmitAnalysis={handleSubmitAnalysis}
              isLoadingStockBar={isLoadingStockBar}
              isDeletingStock={isDeletingStock}
              items={mergedStockBarItems}
              onBrowseStock={handleBrowseStock}
              onReturnConsole={handleReturnToConsole}
              onSelectRecentStock={handleSelectRecentStock}
              onOpenTaskRunFlow={openTaskRunFlow}
              pendingConsoleTarget={pendingConsoleTarget}
              selectedReport={selectedReport}
              taskProgressByCode={taskProgressByCode}
            />
          </HomeSidebarLayout>

          <section
            ref={dashboardScrollRef}
            data-scroll-root="home-dashboard"
            data-testid="home-dashboard-scroll"
            className={`animate-fade-in flex-1 min-w-0 min-h-0 overflow-x-hidden overflow-y-auto overscroll-contain touch-pan-y transition-all duration-300 ease-in-out pb-0 ${
              isFullscreenOrMaximized
                ? CONSOLE_CONTENT_PAD_FULLSCREEN
                : CONSOLE_CONTENT_PAD
            }`}
            onScroll={(e) => {
              const currentScrollY = e.currentTarget.scrollTop;
              weatherVis.handleScroll(currentScrollY);
              t0Vis.handleScroll(currentScrollY);
              screeningVis.handleScroll(currentScrollY);
              preMarketVis.handleScroll(currentScrollY);
            }}
          >
            {/* 智能体盯盘大屏：固定在首页最上方，位于工具栏与全部功能模块之上。
                实时推理中枢（研判 + 天气）、系统控制中心、Agent 控制台与模块验收
                统一收进这张大屏卡片的折叠工作台，默认只露一行状态。 */}
            <AgentTradingScene
              className="animate-fade-in"
              operatorName={operatorName}
              operatorTier={operatorTier}
              operatorBinding={operatorBinding}
              workbench={sceneWorkbenchWidget}
              workbenchOpen={workbenchOpen}
              onToggleWorkbench={() => setWorkbenchOpen((open) => !open)}
            />

            {/* 功能模块区：并入主滚动流（连续页面），收起模块 CSS 折叠、保持挂载；
                滚动到子页面顶部时，固定隐藏模块自动展开。 */}
            <HomeConsoleToolbar
              weatherVis={weatherVis}
              preMarketVis={preMarketVis}
              screeningVis={screeningVis}
              t0Vis={t0Vis}
              tabBarTopRef={tabBarTopRef}
              tabBarStickyRef={tabBarStickyRef}
              restoreBarRef={restoreBarRef}
              consoleTabs={consoleTabs}
              activeConsoleTab={activeConsoleTab}
              onOpenConsoleTab={openConsoleTab}
              onPrefetchConsoleTab={handlePrefetchConsoleTab}
              onOpenTaskDrawer={() => setIsTaskDrawerOpen(true)}
              onBackToDefaultTab={() => openConsoleTab(DEFAULT_CONSOLE_TAB)}
              onRefreshAll={handleSystemControlRefreshAll}
              refreshing={globalRefreshing}
              lastRefreshedAt={lastRefreshedAt}
              hasCollapsedModule={hasCollapsedModule}
              onRestoreWeather={() => {
                weatherVis.backToAuto();
                setWorkbenchOpen(true);
              }}
              onRestorePreMarket={() => {
                preMarketVis.backToAuto();
                openConsoleTab('pre-market');
              }}
              onRestoreScreening={() => {
                screeningVis.backToAuto();
                openConsoleTab('screening');
              }}
              onRestoreT0={() => {
                t0Vis.backToAuto();
                openConsoleTab('t0');
              }}
              market={{
                score: typeof marketScore === 'number' ? marketScore : null,
                trend: marketTrend === 'up'
                  ? '偏多'
                  : marketTrend === 'down'
                    ? '偏空'
                    : marketTrend === 'flat'
                      ? '中性'
                      : null,
                history: marketHistoryScores,
              }}
              watchlist={overviewWatchlist}
              signals={dailySignals ?? { total: null, topPick: null }}
              onLoadSignals={loadDailySignals}
              onOpenTopPick={(pick) => handleBrowseStock(pick.code, pick.name ?? undefined)}
              signalsLoading={signalsLoading}
              tasks={activeTasks}
            />

              <ConsolePanelStack
                activeConsoleTab={activeConsoleTab}
                consoleStockCode={consoleStockCode}
                consoleStockName={consoleStockName}
                onSelectStock={handleBrowseStock}
                tabActivated={tabActivated}
                setConsoleModuleRef={setConsoleModuleRef}
                setT0Section={(node) => {
                  t0SectionRef.current = node;
                }}
                isStockTracked={isStockTracked}
                preMarketVis={preMarketVis}
                screeningVis={screeningVis}
                t0Vis={t0Vis}
                marketReviewContent={marketReviewReport || undefined}
                marketReviewPayload={marketReviewPayload}
                marketReviewLanguage={liveMarketReviewLanguage}
              />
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
                  title={uiText('auto.pages.220')}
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

            {error ? (
              <ApiErrorAlert
                error={error}
                className="mb-3"
                onDismiss={clearError}
              />
            ) : null}
            {/* 中控台的去留由当前 tab 决定，而不是「是否存在大盘复盘报告」：
                旧条件用 !marketReviewReport 兜所有个股分支，一旦拉过大盘复盘，
                个股报告就再也渲染不出来（用户反馈「打开个股总被大盘页面顶掉、无法切换」）。 */}
            {activeConsoleTab !== 'review' && pendingConsoleTarget && !selectedReport ? (
              /* 首次打开一只还没有报告的个股：直接给「浏览态」中控台 —— 行情 / 凯利 / 引擎信号
                 立刻可用，深度分析在后台跑，报告到达后自动换入（用户反馈：没分析过的个股
                 原先只能盯着「正在分析 32%」的占位卡，中控台等于打不开）。 */
              <div ref={consoleSectionRef} data-testid="console-section" className={CONSOLE_MAX_W}>
                <ConsoleBrowseWorkspace
                  stockCode={consoleStockCode}
                  stockName={pendingConsoleTarget.name || consoleStockName}
                  currentPrice={consoleStockPrice}
                  changePct={consoleStockChangePct}
                  analyzing={analyzingTarget}
                  progress={pendingTaskProgress}
                  message={pendingTask?.message ?? null}
                />
              </div>
            ) : activeConsoleTab !== 'review' && pendingConsoleTarget && analyzingTarget ? (
              /* 屏上已有一份别的报告、正在切到新标的：保留旧报告挂载、静默换入新报告——
                 用占位卡替掉长报告会让页面瞬间缩高（滚动被夹到页面底部），
                 这正是用户反馈的「打开个股加载好还在底部」（2026-10-16）。 */
              <div ref={consoleSectionRef} data-testid="console-section" className={CONSOLE_MAX_W}>
                <div className={`${CONSOLE_CARD} border-primary/25 p-3 md:p-4 backdrop-blur-sm`}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="relative flex h-2.5 w-2.5 shrink-0">
                      <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-primary/60" />
                      <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-primary" />
                    </span>
                    <span className="text-lg font-bold text-foreground">
                      {pendingConsoleTarget.name || consoleStockCode || uiText('auto.pages.221')}
                    </span>
                    {consoleStockCode ? (
                      <span className="font-mono text-sm text-secondary-text">{consoleStockCode}</span>
                    ) : null}
                    <span className="rounded-md bg-primary/15 px-2 py-0.5 text-xs font-bold text-primary ring-1 ring-primary/30">
                      {analyzingTarget ? uiText('auto.pages.222') : uiText('auto.pages.223')}
                    </span>
                  </div>

                  {analyzingTarget ? (
                    <>
                      <div className="mt-4 h-1.5 w-full overflow-hidden rounded-full bg-primary/15">
                        <div
                          className={`h-full rounded-full bg-gradient-to-r from-primary/80 to-primary ${
                            pendingTaskProgress > 0 ? 'transition-all duration-500' : 'animate-pulse'
                          }`}
                          style={{ width: `${pendingTaskProgress > 0 ? pendingTaskProgress : 30}%` }}
                        />
                      </div>
                      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-secondary-text">
                        <span>{uiText('auto.pages.224')} {pendingTaskProgress > 0 ? `${pendingTaskProgress}%` : uiText('auto.pages.225')}</span>
                        {pendingTask?.message ? <span className="truncate">{pendingTask.message}</span> : null}
                      </div>
                      <p className="mt-4 text-sm text-secondary-text">
                        {uiText('auto.pages.226')}
                      </p>
                    </>
                  ) : (
                  <div className="mt-3 space-y-2" data-testid="console-report-skeleton">
                      {[0, 1, 2].map((index) => (
                        <div
                          key={index}
                          className="h-3.5 rounded bg-foreground/[0.06] animate-pulse"
                          style={{ width: `${92 - index * 16}%` }}
                        />
                      ))}
                    </div>
                  )}
                </div>
              </div>
            ) : activeConsoleTab !== 'review' && isLoadingReport && !selectedReport ? (
              <div className="flex h-full flex-col items-center justify-center">
                <DashboardStateBlock title={t('home.loadingReport')} loading />
              </div>
            ) : activeConsoleTab !== 'review' && selectedReport ? (
              <Suspense fallback={<HomePanelSkeleton minHeight={320} />}>
                <SelectedReportWorkspace
                  selectedReport={selectedReport}
                  sectionRef={consoleSectionRef}
                  poolReport={poolReport}
                  watermark={consoleWatermark}
                  watermarkText={consoleWatermarkText}
                  consoleStockLabel={consoleStockLabel}
                  consoleStockName={consoleStockName}
                  consoleStockCode={consoleStockCode}
                  consoleStockPrice={consoleStockPrice}
                  consoleStockChangePct={consoleStockChangePct}
                  activeTabLabel={activeConsoleTabLabel}
                  isMarketReviewHistoryReport={isMarketReviewHistoryReport}
                  isAnalyzing={isAnalyzing}
                  isMarketReviewRunning={isMarketReviewRunning}
                  isHistoryTrendOpen={isHistoryTrendOpen}
                  isHistoryTrendUnavailable={isHistoryTrendUnavailable}
                  onReanalyze={handleReanalyze}
                  onAskFollowUp={handleAskFollowUp}
                  onRerunMarketReview={() => void handleTriggerMarketReview()}
                  onOpenMarkdown={openMarkdownDrawer}
                  onOpenHistoryTrend={openHistoryTrend}
                  onCloseHistoryTrend={closeHistoryTrend}
                  stockHistoryItems={stockHistoryItems}
                  stockHistoryTotal={stockHistoryTotal}
                  stockHistoryHasMore={stockHistoryHasMore}
                  isLoadingStockHistory={isLoadingStockHistory}
                  isLoadingMoreStockHistory={isLoadingMoreStockHistory}
                  stockHistoryError={stockHistoryError}
                  stockHistoryFilters={stockHistoryFilters}
                  onStockHistoryRangeChange={(range) => void setStockHistoryRange(range)}
                  onLoadMoreStockHistory={() => void loadMoreStockHistory()}
                  onSelectHistoryRecord={(recordId) => void selectHistoryItem(recordId)}
                  onRetryStockHistory={() => void openHistoryTrend()}
                  onOpenRunFlow={openHistoryRunFlow}
                  t={t}
                />
              </Suspense>
            ) : null}
          </section>
        </div>
      </div>


      {(markdownDrawerOpen || runFlowDrawer.open || isTaskDrawerOpen) ? (
        <Suspense fallback={null}>
          <HomeOverlays
            selectedReport={selectedReport}
            reportLanguage={reportLanguage}
            markdownDrawerOpen={markdownDrawerOpen}
            onCloseMarkdownDrawer={closeMarkdownDrawer}
            runFlowDrawer={runFlowDrawer}
            onCloseRunFlowDrawer={closeRunFlowDrawer}
            isTaskDrawerOpen={isTaskDrawerOpen}
            onCloseTaskDrawer={() => setIsTaskDrawerOpen(false)}
            tasks={activeTasks}
            onOpenTaskRunFlow={openTaskRunFlow}
            onCancelTask={handleCancelTask}
            onRefreshTasks={refreshActiveTasks}
            t={t}
          />
        </Suspense>
      ) : null}

    </div>
  );
};

export default HomePage;
