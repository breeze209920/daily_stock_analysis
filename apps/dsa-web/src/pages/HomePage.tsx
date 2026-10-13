import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { BarChart3, Check, SlidersHorizontal, X, BellRing, BellOff } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { getParsedApiError, type ParsedApiError } from '../api/error';
import api from '../api/index';
import { analysisApi } from '../api/analysis';
import { historyApi } from '../api/history';
import { agentApi, type SkillInfo } from '../api/agent';
import { systemConfigApi } from '../api/systemConfig';
import { ApiErrorAlert, Button, Drawer, EmptyState, InlineAlert, ErrorBoundary, ThemeToggle, Tooltip } from '../components/common';
import { UiLanguageToggle } from '../components/i18n/UiLanguageToggle';
import {
  AllGoodZhuangPanel,
  ConsoleTabBar,
  DashboardStateBlock,
  DesktopDownloadButton,
  FundManagementPanel,
  HomeOverviewCards,
  IndustryHeatmapPanel,
  LatestScreeningPanel,
  MarketWeatherRadar,
  MarketQuantPanel,
  PreMarketAnalysisPanel,
  SectorHeatmap,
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
import { isSignalsWaitActive, setSignalsWaitActive, summarizeDailyPicks, useRecommendationSignalStore } from '../stores/recommendationSignalStore';
import { useT0Store } from '../stores/t0Store';
import { useUIStore, CONSOLE_WATERMARK_REPEAT_COUNT } from '../stores/uiStore';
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

/** 中控台默认展示的模块：每次进入首页都显示「T+0监控」，不做持久化 */
const DEFAULT_CONSOLE_TAB = 't0';

/** 「今日信号」后台扫描的轮询间隔 */
const SIGNALS_SCAN_POLL_MS = 5000;
/** 「今日信号」后台扫描最长等待（超时则保持占位，不误导成「0 条信号」） */
const SIGNALS_SCAN_MAX_WAIT_MS = 8 * 60 * 1000;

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
 * 侧栏「分析任务」面板是否内联显示。
 *
 * 2026-10-11 置 false 并默认永久隐藏：该面板在有授权时**常驻**（AuthorizationCapsule
 * 显示「永久有效」即来自这里），占掉侧栏上半屏，挤压下方的个股栏。其全部内容——任务排队
 * 与授权入口（AuthorizationCapsule）——在「大盘天气 → 系统控制中心 → 任务面板」抽屉
 * （TaskDrawer 首项即授权胶囊）中完整保留，故这里不再重复占位。
 *
 * 采用开关而非删除以保留回滚能力；置 true 即可恢复侧栏内联展示。
 */
const SHOW_SIDEBAR_TASK_PANEL = false;

/** 吸顶 TAB 卡片条的高度（px）= ConsoleTabBar 的 p-1.5(12) + 按钮 h-8(32) + 上下边框(2)。
 * 页面下方的「快速恢复条」同样吸顶，用这个值下移，避免两条叠在一起互相遮挡。
 */
const CONSOLE_TAB_BAR_STICKY_HEIGHT = 46;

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
  // 【不要】再给天气加"随滚动折叠"：它在吸顶 TAB 条的**上方**，折叠会改变 TAB 条的
  // 静态偏移，从而把吸顶条从"未吸顶"直接顶到"吸顶"（或反向），看着就是 TAB 条上下跳。
  // 2026-10-08 真机复现：auto 模式 + 阈值 160 时，滚动锚定会把 scrollTop 的补偿值再喂回
  // 阈值判断，形成自激振荡 —— 实测 scrollTop 在 112↔177 之间来回、天气高度在 110↔176
  // 之间反复动画、永不停止（旧注释里"锚定方向一致所以不抖动"的判断是错的）。
  // 天气现在就像普通模块一样随页面滚出视口，TAB 条滚过它后自然吸顶，布局不会跳。
  const t0Vis = useSmartVisibility('dsa_t0_vis_mode');
  // 最新选股成果默认智能跟随滚动（不锁定，避免挡住下方内容）；用户可固定/隐藏
  const screeningVis = useSmartVisibility('dsa_screening_vis_mode', 'auto');
  // 开盘前市场研判：默认跟随智能显隐，位于天气模块正下方
  const preMarketVis = useSmartVisibility('dsa_pre_market_vis_mode', 'auto');
  // 资金管理模块（位于 T+0 实时监控矩阵下方）：默认跟随智能显隐
  const fundVis = useSmartVisibility('dsa_fund_management_vis_mode', 'auto');

  // ── 中控台 TAB：默认只显示「T+0监控」，切换 TAB 时替换显示 ──
  // 模块自身仍保留钉住开关（pinned-closed 可强制隐藏当前模块）。
  // 不做持久化：每次进入首页都回到默认模块，避免上次停留的模块让默认视图不确定。
  const [activeConsoleTab, setActiveConsoleTab] = useState<string>(DEFAULT_CONSOLE_TAB);

  // 大盘复盘产出（或切到历史复盘）后自动切到 review 视图：
  // review 区块受 activeConsoleTab 门控，不自动切换结果会被当前模块挡住看不见。
  // 该视图已不再占 TAB 条按钮（避免与「开盘前研判」内的大盘复盘卡重复），
  // 仍可通过顶部「指数速览」概览卡（moduleId="review"）打开。
  useEffect(() => {
    if (marketReviewReport || marketReviewPayload) {
      setActiveConsoleTab('review');
    }
  }, [marketReviewReport, marketReviewPayload]);

  // 中控台功能模块，顺序即卡片条顺序（「T+0监控」居首并作默认模块）
  const consoleTabs = useMemo(
    () => [
      { id: 't0', label: 'T+0监控' },
      { id: 'pre-market', label: '开盘前研判' },
      { id: 'industry', label: '行业势力图' },
      { id: 'screening', label: '选股成果' },
      { id: 't0-prediction', label: 'T+0预测' },
      { id: 'quant', label: '量化雷达' },
      { id: 'fund', label: '模拟-跟随交易' },
    ],
    [],
  );

  // 中控台锚点（TAB 条那一行）：切 TAB 后回到这里。
  // 与「按模块内部锚点定位」不同，这个位置在所有 TAB 下都一致（模块是替换显示的），
  // 所以不会出现滚到过期偏移的「错误切点」；锚在 TAB 条上还能让切完后仍看得见 TAB 条。
  const tabBarTopRef = useRef<HTMLDivElement | null>(null);

  // 各 TAB 的模块锚点。TAB 已改为「替换显示」而非「滚动定位」，所以这里不再用于滚动；
  // 保留锚点与下面的 setConsoleModuleRef（禁用而不是删除，便于需要时恢复定位能力）。
  // T+0 预测 / 量化雷达与监控矩阵同属一块，共用一个锚点。
  const consoleModuleRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const setConsoleModuleRef = useCallback(
    (id: string) => (node: HTMLDivElement | null) => {
      consoleModuleRefs.current[id] = node;
    },
    [],
  );

  /**
   * 切到某个功能模块：替换当前显示 + 解除该模块的固定隐藏 + 滚回 TAB 条那一行。
   *
   * 定位用的是「TAB 条」这个跨 TAB 稳定的位置，而不是各模块自己的锚点：
   * 模块是替换显示的，上方被收起的内容一换，模块内部锚点的偏移量就会过期，跳错位置。
   * 锚在 TAB 条上还能让切完后仍看得见 TAB 条与模块开头。
   */
  const openConsoleTab = (id: string) => {
    setActiveConsoleTab(id);
    if (id === 'pre-market' && preMarketVis.mode === 'pinned-closed' && !preMarketVis.visible) {
      preMarketVis.backToAuto();
    }
    if ((id === 't0' || id === 't0-prediction' || id === 'quant')
      && t0Vis.mode === 'pinned-closed' && !t0Vis.visible) {
      t0Vis.backToAuto();
    }
    if (id === 'screening' && screeningVis.mode === 'pinned-closed' && !screeningVis.visible) {
      screeningVis.backToAuto();
    }
    if (id === 'fund' && fundVis.mode === 'pinned-closed' && !fundVis.visible) {
      fundVis.backToAuto();
    }
    // 双 rAF：等换上去的模块渲染完再量高度，否则会按旧布局算偏移
    window.requestAnimationFrame(() =>
      window.requestAnimationFrame(() => {
        const scrollContainer = dashboardScrollRef.current;
        const anchor = tabBarTopRef.current;
        if (!scrollContainer || !anchor) return;
        const top = Math.max(
          0,
          anchor.getBoundingClientRect().top
            - scrollContainer.getBoundingClientRect().top
            + scrollContainer.scrollTop,
        );
        if (typeof scrollContainer.scrollTo === 'function') {
          scrollContainer.scrollTo({ top, behavior: 'smooth' });
        } else {
          scrollContainer.scrollTop = top;
        }
      }),
    );
  };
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

  /**
   * 右下角浮标 / 全局通知：**先切到「T+0监控」TAB，再滚动定位到 T+0 实时监控矩阵**。
   *
   * 监控矩阵受 TAB 门控（只有 activeConsoleTab === 't0' 才渲染），所以必须先切 TAB：
   * 旧实现直接按 t0SectionRef 定位，矩阵没渲染时 ref 为 null，函数静默 return，
   * 表现成「点了没反应 / 跳到错误位置」。
   */
  const jumpToT0Matrix = useCallback(() => {
    // 1) 先切 TAB（openConsoleTab 内部会同时解除该模块的固定隐藏）
    openConsoleTab('t0');
    // 2) 双 rAF：等切过来的矩阵渲染完、量到真实高度后再定位。
    //    与 openConsoleTab 自己那次「滚到 TAB 条」的双 rAF 落在同一帧、且本回调后注册，
    //    因此最终生效的是这里的矩阵定位。
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
      const scrollContainer = dashboardScrollRef.current;
      const target = t0SectionRef.current;
      if (!scrollContainer || !target) {
        return;
      }
      const top = target.getBoundingClientRect().top - scrollContainer.getBoundingClientRect().top + scrollContainer.scrollTop;
      if (typeof scrollContainer.scrollTo === 'function') {
        scrollContainer.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
      } else {
        scrollContainer.scrollTop = Math.max(0, top);
      }
    }));
  }, [openConsoleTab]);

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

  // 中控台「正在浏览」标识：个股名 + 代码（市场复盘不适用）。
  // 中控台内容很长，滚动后容易忘了当前看的是哪只票，所以顶部常驻一个标识 + 一层浅水印。
  const consoleStockName = (selectedReport?.meta.stockName || '').trim();
  const consoleStockCode = (selectedReport?.meta.stockCode || '').trim();
  const consoleStockLabel =
    isMarketReviewHistoryReport || (!consoleStockName && !consoleStockCode)
      ? ''
      : [consoleStockName, consoleStockCode].filter(Boolean).join(' ');

  // 水印外观来自「设置 → 系统 → 中控台水印」，改完即时生效（无需刷新）
  const consoleWatermark = useUIStore((state) => state.consoleWatermark);

  // 水印文字 = 可选自定义前缀 + 个股名，例如「正在浏览 华谊集团 600623」
  const consoleWatermarkText = useMemo(() => {
    const prefix = consoleWatermark.prefixEnabled ? consoleWatermark.prefix.trim() : '';
    return prefix ? `${prefix} ${consoleStockLabel}` : consoleStockLabel;
  }, [consoleStockLabel, consoleWatermark.prefix, consoleWatermark.prefixEnabled]);
  // 字号走 CSS 变量 + 断点类：窄屏按比例缩小，避免大字号水印糊住手机屏
  const consoleWatermarkStyle = useMemo(
    () =>
      ({
        opacity: consoleWatermark.opacity / 100,
        transform: `rotate(${consoleWatermark.rotate}deg) translate(${consoleWatermark.offsetX}%, ${consoleWatermark.offsetY}%)`,
        '--console-wm-size': `${consoleWatermark.size}px`,
      }) as React.CSSProperties,
    [consoleWatermark],
  );
  const consoleWatermarkCount = consoleWatermark.repeat ? CONSOLE_WATERMARK_REPEAT_COUNT : 1;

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
   * 势力图圆心「大盘」入口：直接看最近一次大盘复盘。
   *
   * 复用「点历史记录打开报告」这条既有链路（MARKET 记录会走大盘复盘的加载与渲染），
   * 没有历史复盘时退回控制台的复盘区块，至少不会停在无内容的页面。
   */
  const handleOpenMarketOverview = useCallback(() => {
    const latest = marketReviewHistoryItems?.[0];
    if (latest?.id) {
      handleHistoryItemClick(latest.id);
      return;
    }
    openConsoleTab('review');
  }, [marketReviewHistoryItems, handleHistoryItemClick, openConsoleTab]);

  /**
   * 首页统一选股入口：
   * - 已在个股栏 → 直接打开已有中控台，不重复分析
   * - 不在个股栏 → 提交深度分析，完成后自动进入中控台
   */
  const handleOpenOrAnalyzeStock = useCallback(
    (
      stockCode: string,
      stockName?: string,
      selectionSource?: 'manual' | 'autocomplete' | 'import' | 'image',
    ) => {
      const queryText = (stockCode || '').trim();
      if (!queryText) return;
      const normalizedName = (stockName || '').trim().toLowerCase();
      const normalizedQuery = queryText.toLowerCase();
      const item = mergedStockBarItems.find(
        (i) => {
          if (i.stockCode === 'MARKET') return false;
          if (areStockCodesEquivalent(i.stockCode, queryText)) return true;
          const itemName = (i.stockName || '').trim().toLowerCase();
          return itemName !== '' && (itemName === normalizedQuery || itemName === normalizedName);
        },
      );
      if (item) {
        clearMarketReviewState();
        useStockPoolStore.getState().markConsoleNav();
        void selectHistoryItem(item.id);
        setSidebarOpen(false);
        return;
      }
      useStockPoolStore.getState().markConsoleNav();
      handleSubmitAnalysis(queryText, stockName ?? '', selectionSource ?? 'manual');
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

  // 首页「自选持仓」卡：总数 + 今日已分析只数。
  // lastAnalysisTime 是 UTC ISO 串，必须转成本地日期再比较，否则跨零点的记录会被算错一天。
  const overviewWatchlist = useMemo(() => {
    const nonMarketItems = mergedStockBarItems.filter((item) => item.stockCode !== 'MARKET');
    const now = new Date();
    const analyzedToday = nonMarketItems.filter((item) => {
      if (!item.lastAnalysisTime) return false;
      const parsed = new Date(item.lastAnalysisTime);
      if (Number.isNaN(parsed.getTime())) return false;
      return (
        parsed.getFullYear() === now.getFullYear()
        && parsed.getMonth() === now.getMonth()
        && parsed.getDate() === now.getDate()
      );
    }).length;
    return { total: nonMarketItems.length, analyzedToday };
  }, [mergedStockBarItems]);

  // 首页「今日信号」卡：口径与「今日精选」模块一致（妖股 + 稳涨 + 红利三轨合计）。
  // 数据有两条来路，都写进同一份 store：
  //   1) 进首页读一次 /daily-picks 的当日缓存（只读端点，不触发重算）：刷新页面、
  //      从别的页面切回来都能直接显示当天结果，不需要再点一次取数；
  //   2) 用户点「点一下取数」触发全市场扫描，扫完自动落库（见 loadDailySignals）。
  // 刻意不在加载时请求旧版 /api/v1/recommendation/daily：它冷缓存时会同步跑 3-5 分钟的
  // generate_daily_recommendation（三路候选池 + 逐股预测），进首页就触发会拖慢这台
  // 只有 2 核的机器。
  const dailySignals = useRecommendationSignalStore((state) => state.dailySignals);
  const setDailySignals = useRecommendationSignalStore((state) => state.setDailySignals);
  const signalsLoading = useRecommendationSignalStore((state) => state.dailySignalsLoading);
  const setSignalsLoading = useRecommendationSignalStore((state) => state.setDailySignalsLoading);

  // 等待扫描完成期间是否继续轮询。用模块级标志而不是组件内的 ref：
  // 首页一旦卸载（切页 / 会话刷新 / chunk 重载），组件 ref 会被 cleanup 置为 false
  // 且不再复原，等了 4 分钟的扫描结果会被静默丢弃。
  useEffect(() => {
    setSignalsWaitActive(true);
    return () => {
      setSignalsWaitActive(false);
    };
  }, []);

  // 进首页先读一次当日精选缓存，让卡片自己带上当天结果（即「自动刷新」）。
  // 只读端点：实测空闲 10-250ms，扫描期间受 CPU 抢占会到数秒，但绝不同步重算。
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const res = await api.get('/api/v1/recommendation/daily-picks');
        if (cancelled) return;
        if (!(res.data?.scanned_at ?? '')) return; // 当天还没扫过：保持占位，等用户点取数
        const summary = summarizeDailyPicks(res.data);
        if (summary) setDailySignals(summary);
      } catch {
        /* 未登录或接口异常时保持占位，不影响首页其它内容 */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [setDailySignals]);

  /**
   * 用户主动点击「今日信号」卡时按需取数。
   *
   * 不能直接等 `/recommendation/daily`：冷缓存时它会同步跑 3-5 分钟的全市场重算，
   * 而网关 proxy_read_timeout 只有 30s（比前端的 90s 还短），放宽前端超时也没用。
   * 因此改为后端既有的非阻塞流程：
   *   1) 先读一次 /daily-picks 记下当前 scanned_at，作为「本轮是否落盘」的基线
   *   2) POST /refresh       → 后台线程启动全量扫描，立即返回（实测 10.4ms；已在扫描则返回 already_scanning）
   *   3) 轮询 /daily-picks   → 只读缓存，绝不同步重算；scanned_at 变化即代表新一轮已写完
   */
  const loadDailySignals = async () => {
    if (signalsLoading) return;
    setSignalsLoading(true);
    try {
      // 完成判定用「扫描落盘时间戳变化」，不能用「精选条数 > 0」：
      // 三轨可能同时为空（实测 2026-10-07 那轮 total_scanned=5327、total_passed=396，
      // 但 yaogu=0、steady=0、只有 dividend=4），按条数判定会一路轮询到超时才放弃。
      let baselineScannedAt = '';
      try {
        const before = await api.get('/api/v1/recommendation/daily-picks');
        baselineScannedAt = before.data?.scanned_at ?? '';
      } catch {
        /* 读基线失败不阻塞：下面照样会等到 scanned_at 与空基线不同 */
      }

      await api.post('/api/v1/recommendation/refresh');

      const deadline = Date.now() + SIGNALS_SCAN_MAX_WAIT_MS;
      let freshPayload: unknown = null;
      while (Date.now() < deadline) {
        if (!isSignalsWaitActive()) return; // 已离开首页：停止轮询
        try {
          const picks = await api.get('/api/v1/recommendation/daily-picks');
          const scannedAt: string = picks.data?.scanned_at ?? '';
          if (scannedAt && scannedAt !== baselineScannedAt) {
            freshPayload = picks.data;
            break;
          }
        } catch {
          /* 单次轮询失败（会话刷新竞态、网关抖动）不作废整轮等待，下一轮继续 */
        }
        await new Promise((resolve) => setTimeout(resolve, SIGNALS_SCAN_POLL_MS));
      }
      if (!freshPayload) return; // 超时：保持占位，不写成 0 条

      // 结果写全局 store：即使此刻已经切走页面也照写，用户切回来能直接看到，不白等一轮扫描
      const summary = summarizeDailyPicks(freshPayload);
      if (summary) setDailySignals(summary);
    } catch {
      /* 未登录、扫描失败或接口异常时保持占位，不影响首页其它内容 */
    } finally {
      setSignalsLoading(false);
    }
  };

  const sidebarContent = useMemo(
    () => (
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
        {deleteStockError && (
          <div className="px-2">
            <ApiErrorAlert error={deleteStockError} />
          </div>
        )}
        {SHOW_SIDEBAR_TASK_PANEL ? (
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
        ) : null}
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
            onSelectAlertLog={(log) => handleOpenOrAnalyzeStock(log.code)}
            onOpenStockConsole={(code) => handleOpenOrAnalyzeStock(code)}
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
      handleOpenOrAnalyzeStock,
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
                  onSubmit={handleOpenOrAnalyzeStock}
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
                onClick={() => handleOpenOrAnalyzeStock(query)}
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
              fundVis.handleScroll(currentScrollY);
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
              {/* 中控台锚点：零高度标记，切 TAB 后滚到 TAB 条这一行。
                  锚在这里而不是模块区顶部，是为了切完还能看见 TAB 条；
                  它在所有 TAB 下位置一致，所以不会像模块内部锚点那样滚到过期偏移。 */}
              <div ref={tabBarTopRef} data-testid="console-tabbar-top" aria-hidden="true" />
            </div>
            {/* 中控台 TAB 卡片条：**必须是主滚动区(home-dashboard-scroll)的直接子元素**。
                sticky 只能在自己的包含块（父元素内容盒）内粘住：此前 TAB 条与各 TAB 模块
                同处一个 div，切到内容很短的 TAB（如庄名单，整个 div 仅约 560px）时，一旦滚过
                就把 TAB 条推出包含块、看起来像"不吸顶 / 消失"——只有开盘前研判那种长模块才正常。
                -mt/pt 成对抵消，吸顶时上沿留 4px 呼吸区且不改变原有布局高度；
                底色用不透明背景 + 模糊，避免下方卡片从半透明 TAB 卡背后透出。
                **不变量**：TAB 条上方只允许"高度不随滚动变化"的内容（当前只有天气模块，
                且它已不再做滚动折叠）。任何在滚动过程中改变 TAB 条上方高度的逻辑，都会让
                吸顶条在"未吸顶 ⇄ 吸顶"之间跳变，并可能与浏览器滚动锚定互相喂回形成振荡。 */}
            <div
              className={`sticky top-0 z-40 -mt-1 pt-1 md:-mt-1.5 md:pt-1.5 mb-2 md:mb-3 bg-background/95 backdrop-blur-sm ${
                isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"
              }`}
            >
              <ConsoleTabBar
                tabs={consoleTabs}
                activeId={activeConsoleTab}
                onChange={openConsoleTab}
                trailing={<DesktopDownloadButton />}
              />
            </div>
            {/* TAB 条以下：首页核心概览卡 + 各 TAB 模块 */}
            <div className="shrink-0 pt-0">
              <div className={`mb-2 md:mb-3 ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                <HomeOverviewCards
                  market={{
                    score: typeof marketScore === 'number' ? marketScore : null,
                    trend:
                      marketTrend === 'up'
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
                  onOpenTopPick={(pick) => handleOpenOrAnalyzeStock(pick.code, pick.name ?? undefined)}
                  signalsLoading={signalsLoading}
                  tasks={{
                    running: activeTasks.length,
                    failed: activeTasks.filter((task) => task.status === 'failed').length,
                  }}
                  onOpenModule={openConsoleTab}
                />
              </div>
              {/* 板块方向：TAB 按钮已下线（与「开盘前研判」内的 A股板块方向研判重复）；
                  模块渲染块保留（禁用而非删除），便于需要时恢复 TAB 直达 */}
              {activeConsoleTab === 'sector' ? (
                <div
                  ref={setConsoleModuleRef('sector')}
                  className={`mb-2 md:mb-3 ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}
                >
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
              {/* 全行业分类热力图：中控台 TAB 直达模块（组件自带取数） */}
              {activeConsoleTab === 'industry' ? (
                <div
                  ref={setConsoleModuleRef('industry')}
                  className={`mb-2 md:mb-3 ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}
                >
                  <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">全行业热力图加载失败</div>}>
                    <IndustryHeatmapPanel onOpenMarket={handleOpenMarketOverview} />
                  </ErrorBoundary>
                </div>
              ) : null}
              {/* 全善庄名单：TAB 按钮已下线（与「开盘前研判」内的全善庄名单重复）；
                  模块渲染块保留（禁用而非删除），便于需要时恢复 TAB 直达 */}
              {activeConsoleTab === 'zhuang' ? (
                <div
                  ref={setConsoleModuleRef('zhuang')}
                  className={`mb-2 md:mb-3 ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}
                >
                  <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">全善庄名单加载失败</div>}>
                    <AllGoodZhuangPanel onSelectStock={handleOpenOrAnalyzeStock} />
                  </ErrorBoundary>
                </div>
              ) : null}
              <ModuleCollapse name="pre-market" visible={activeConsoleTab === 'pre-market' && preMarketVis.visible}>
                <div ref={setConsoleModuleRef('pre-market')} className={`mb-2 md:mb-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                  <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">开盘前市场研判加载失败</div>}>
                    <PreMarketAnalysisPanel
                      visibilityMode={preMarketVis.mode}
                      onToggleVisibility={preMarketVis.togglePin}
                      onSelectStock={handleOpenOrAnalyzeStock}
                    />
                  </ErrorBoundary>
                </div>
              </ModuleCollapse>
              {/* 最新选股成果：中控台 TAB「选股成果」 */}
              <ModuleCollapse name="screening" visible={activeConsoleTab === 'screening' && screeningVis.visible}>
                <div ref={setConsoleModuleRef('screening')} className={`mb-2 md:mb-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                  <LatestScreeningPanel
                    onSelectStock={handleOpenOrAnalyzeStock}
                    visible={activeConsoleTab === 'screening' && screeningVis.visible}
                    visibilityMode={screeningVis.mode}
                    onToggleVisibility={screeningVis.togglePin}
                  />
                </div>
              </ModuleCollapse>
              {/* T+0 实时监控矩阵：中控台 TAB「T+0监控」 */}
              <ModuleCollapse name="t0" visible={activeConsoleTab === 't0' && t0Vis.visible}>
                <div
                  ref={(node) => {
                    t0SectionRef.current = node;
                    consoleModuleRefs.current.t0 = node;
                  }}
                  className={`pb-2 md:pb-3 flex flex-col gap-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}
                >
                  <T0WatchlistPanel
                    onSelectStock={handleOpenOrAnalyzeStock}
                    isTracked={isStockTracked}
                    visible={activeConsoleTab === 't0' && t0Vis.visible}
                    visibilityMode={t0Vis.mode}
                    onToggleVisibility={t0Vis.togglePin}
                  />
                </div>
              </ModuleCollapse>
              {/* T+0 个股交易分析与预测 DOCK：中控台 TAB「T+0预测」 */}
              <ModuleCollapse name="t0-prediction" visible={activeConsoleTab === 't0-prediction'}>
                <div ref={setConsoleModuleRef('t0-prediction')} className={`mb-2 md:mb-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                  <T0TradingPredictionDock
                    onSelectStock={handleOpenOrAnalyzeStock}
                    visible={activeConsoleTab === 't0-prediction'}
                  />
                </div>
              </ModuleCollapse>
              {/* 全市场量化雷达：中控台 TAB「量化雷达」 */}
              <ModuleCollapse name="quant" visible={activeConsoleTab === 'quant'}>
                <div ref={setConsoleModuleRef('quant')} className={`mb-2 md:mb-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                  <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">全市场量化雷达加载失败</div>}>
                    <MarketQuantPanel onSelectStock={handleOpenOrAnalyzeStock} />
                  </ErrorBoundary>
                </div>
              </ModuleCollapse>
              {/* 资金管理模块：位于「T+0 实时监控矩阵」下方，独立模块（可独立显隐/折叠） */}
              <ModuleCollapse name="fund-management" visible={activeConsoleTab === 'fund' && fundVis.visible}>
                <div ref={setConsoleModuleRef('fund')} className={`mb-2 md:mb-3 transition-all duration-300 ease-in-out ${isFullscreenOrMaximized ? "px-2 md:px-3" : "px-0 md:px-1.5"}`}>
                  <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">资金管理模块加载失败</div>}>
                    <FundManagementPanel
                      onSelectStock={handleOpenOrAnalyzeStock}
                      visible={fundVis.visible}
                      visibilityMode={fundVis.mode}
                      onToggleVisibility={fundVis.togglePin}
                    />
                  </ErrorBoundary>
                </div>
              </ModuleCollapse>
            </div>
            {/* 快速恢复条（sticky 置顶）：个股栏被隐藏 / 模块被手动锁定收起时出现。
                原先两条各自渲染，同时命中会叠成两条占高度，这里合并为一条。
                吸顶位置下移到 TAB 条下方，否则两条同为 top-0 会互相遮挡。 */}
            {hasCollapsedModule || !stockBarVisible ? (
              <div
                style={{ top: CONSOLE_TAB_BAR_STICKY_HEIGHT }}
                className={`sticky z-30 mb-2 ${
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
                        onClick={() => {
                          preMarketVis.backToAuto();
                          openConsoleTab('pre-market');
                        }}
                        className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
                      >
                        🌐 开盘前研判 · 点击恢复
                      </button>
                    ) : null}
                    {screeningVis.mode === 'pinned-closed' && !screeningVis.visible ? (
                      <button
                        type="button"
                        onClick={() => {
                          screeningVis.backToAuto();
                          openConsoleTab('screening');
                        }}
                        className="flex items-center gap-1 rounded-md bg-surface/60 border border-border/50 px-1.5 py-0.5 hover:border-primary/40 hover:text-foreground transition-colors"
                      >
                        🎯 最新选股成果 · 点击恢复
                      </button>
                    ) : null}
                    {t0Vis.mode === 'pinned-closed' && !t0Vis.visible ? (
                      <button
                        type="button"
                        onClick={() => {
                          t0Vis.backToAuto();
                          openConsoleTab('t0');
                        }}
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

            {activeConsoleTab === 'review' && (marketReviewReport || marketReviewPayload) ? (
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
                className={`relative isolate ${isHistoryTrendOpen ? "space-y-4 pb-0 transition-all max-w-none" : "space-y-4 pb-0 transition-all max-w-[100rem]"}`}
              >
                {/* 正在浏览的个股浅水印：半透明浮层，盖在中控台内容之上（isolate + z-40），
                    铺满整块中控台（可关为只显示一处）；
                    不可交互、不可选中、不进无障碍树；桌面端与窄屏/移动端都显示。
                    父级 isolate 把层级锁在中控台内部，不会盖住顶部导航/侧边栏/弹窗。
                    开关 / 大小 / 不透明度 / 旋转 / 左右上下位置 在「设置 → 系统 → 中控台水印」调整 */}
                {consoleStockLabel && consoleWatermark.enabled ? (
                  <div
                    aria-hidden="true"
                    data-testid="console-stock-watermark"
                    data-repeat={consoleWatermark.repeat ? 'true' : 'false'}
                    className={`pointer-events-none absolute inset-0 z-40 flex select-none flex-col items-center overflow-hidden ${
                      consoleWatermark.repeat ? 'justify-between py-10 sm:py-16' : 'justify-center'
                    }`}
                  >
                    {Array.from({ length: consoleWatermarkCount }).map((_, index) => (
                      <span
                        key={index}
                        data-testid="console-stock-watermark-item"
                        className="whitespace-nowrap font-black leading-none tracking-tighter text-foreground text-[length:calc(var(--console-wm-size)*0.45)] sm:text-[length:calc(var(--console-wm-size)*0.7)] lg:text-[length:var(--console-wm-size)]"
                        style={consoleWatermarkStyle}
                      >
                        {consoleWatermarkText}
                      </span>
                    ))}
                  </div>
                ) : null}
                <div className="flex flex-wrap items-center justify-start sm:justify-end gap-2">
                  {/* 正在浏览：顶部常驻标识（个股名 + 代码），与右侧操作按钮同一行 */}
                  {consoleStockLabel ? (
                    <Tooltip content={`正在浏览：${consoleStockLabel}`} className="mr-auto min-w-0 max-w-full">
                      <span
                        data-testid="console-current-stock"
                        className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-border/60 bg-background/70 px-2.5 py-1 text-[11px] leading-none text-muted-text backdrop-blur-sm"
                      >
                      <span className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-primary/70" aria-hidden="true" />
                      <span className="shrink-0">正在浏览</span>
                      {consoleStockName ? (
                        <span className="truncate text-[12px] font-semibold text-foreground">{consoleStockName}</span>
                      ) : null}
                      {consoleStockCode ? (
                          <span className="shrink-0 font-mono text-[11px] text-secondary-text">{consoleStockCode}</span>
                        ) : null}
                      </span>
                    </Tooltip>
                  ) : null}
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
        onSelectStock={handleOpenOrAnalyzeStock}
        onJumpToMatrix={jumpToT0Matrix}
      />

    </div>
  );
};

export default HomePage;
