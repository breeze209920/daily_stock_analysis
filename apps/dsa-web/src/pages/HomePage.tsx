import type React from 'react';
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { BarChart3, BellOff, BellRing, Check, FileText, MessageSquare, RefreshCw, SlidersHorizontal, X } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { getParsedApiError, type ParsedApiError } from '../api/error';
import api from '../api/index';
import { analysisApi } from '../api/analysis';
import { historyApi } from '../api/history';
import { agentApi, type SkillInfo } from '../api/agent';
import { poolAnalysisApi } from '../api/poolAnalysis';
import { systemConfigApi } from '../api/systemConfig';
import { ApiErrorAlert, Button, Drawer, EmptyState, InlineAlert, ErrorBoundary, ThemeToggle, Tooltip } from '../components/common';
import { ReportMetaChips } from '../components/report/ReportMetaChips';
import {
  ConsoleTabBar,
  DashboardStateBlock,
  DesktopDownloadButton,
  HomeOverviewCards,
  IntradayWatchPanel,
  MarketWeatherRadar,
  FourPriceRankPanel,
  T0QuickNavDock,
} from '../components/dashboard';

/**
 * 首屏瘦身（2026-10-17）：重面板一律按需加载。
 *
 * 这些面板只在切到对应 TAB 时才渲染，但静态 import 会把它们的代码（以及
 * recharts / lightweight-charts / 预测图表等大依赖）全部塞进首屏 chunk。
 * 改成 lazy 后，首屏只下当前 TAB 需要的代码。
 */
/* eslint-disable @typescript-eslint/no-explicit-any -- 懒加载包装器需要接受任意面板 props */
type AnyLazyComponent = React.ComponentType<any>;

function lazyWithFallback(loader: () => Promise<{ default: AnyLazyComponent }>) {
  const Lazy = lazy(loader);
  return function LazyPanel(props: any) {
    return (
      <Suspense
        fallback={(
          <div className="py-10 text-center text-xs text-muted-text">模块加载中…</div>
        )}
      >
        <Lazy {...props} />
      </Suspense>
    );
  };
}

const AllGoodZhuangPanel = lazyWithFallback(() =>
  import('../components/dashboard/AllGoodZhuangPanel').then((m) => ({ default: m.AllGoodZhuangPanel })));
const FundManagementPanel = lazyWithFallback(() =>
  import('../components/dashboard/FundManagementPanel').then((m) => ({ default: m.FundManagementPanel })));
const MarketForceMapPanel = lazyWithFallback(() =>
  import('../components/dashboard/MarketForceMapPanelTemplate').then((m) => ({ default: m.MarketForceMapPanel })));
const LatestScreeningPanel = lazyWithFallback(() =>
  import('../components/dashboard/LatestScreeningPanel').then((m) => ({ default: m.LatestScreeningPanel })));
const MarketQuantPanel = lazyWithFallback(() =>
  import('../components/dashboard/MarketQuantPanel').then((m) => ({ default: m.MarketQuantPanel })));
const PreMarketAnalysisPanel = lazyWithFallback(() =>
  import('../components/dashboard/PreMarketAnalysisPanel').then((m) => ({ default: m.PreMarketAnalysisPanel })));
const SectorHeatmap = lazyWithFallback(() =>
  import('../components/dashboard/SectorHeatmap').then((m) => ({ default: m.SectorHeatmap })));
const SystemControlCenter = lazyWithFallback(() =>
  import('../components/dashboard/SystemControlCenter').then((m) => ({ default: m.SystemControlCenter })));
const T0WatchlistPanel = lazyWithFallback(() =>
  import('../components/dashboard/T0WatchlistPanel').then((m) => ({ default: m.T0WatchlistPanel })));
const T0TradingPredictionDock = lazyWithFallback(() =>
  import('../components/dashboard/T0TradingPredictionDock').then((m) => ({ default: m.T0TradingPredictionDock })));
const StockHistoryTrendDrawer = lazyWithFallback(() =>
  import('../components/history/StockHistoryTrendDrawer').then((m) => ({ default: m.StockHistoryTrendDrawer })));
const ReportMarkdownDrawer = lazyWithFallback(() =>
  import('../components/report/ReportMarkdownDrawer').then((m) => ({ default: m.ReportMarkdownDrawer })));
const MarketReviewReportView = lazyWithFallback(() =>
  import('../components/report/MarketReviewReportView').then((m) => ({ default: m.MarketReviewReportView })));
const ReportSummary = lazyWithFallback(() =>
  import('../components/report/ReportSummary').then((m) => ({ default: m.ReportSummary })));

import { SetupWizard } from '../components/layout/SetupWizard';
import { StockAutocomplete } from '../components/StockAutocomplete';
import { StockBar } from '../components/history';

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
import type { MarketReviewPayload, StockBarItem, StockHistoryRange, TaskInfo } from '../types/analysis';
import type { RunFlowSnapshotSource } from '../types/runFlow';

type MarketReviewNotice = {
  variant: 'success' | 'warning' | 'danger';
  title: string;
  message: string;
} | null;

/**
 * 中控台默认展示的模块：每次进入首页都显示「四价强弱榜」，不做持久化。
 * 2026-10-16：默认模块由「T+0监控」改为「四价强弱榜」——一进首页先看"下一交易日选股"榜；
 * T+0 监控矩阵仍在 TAB 条上，一键可达。
 */
const DEFAULT_CONSOLE_TAB = 'four-price-rank';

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
 * 首屏稳定后按顺序预热多少只"池里已有"的个股报告（2026-10-17）。
 * 触摸端没有 hover，这一步是它们点开就能直接上屏的唯一机会；取小值是因为
 * 这台服务器到客户端的链路很慢（约 200ms RTT / 几十 KB/s），多取一只都在抢带宽。
 */
const POOL_REPORT_PREFETCH_COUNT = 4;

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
 * 「快速恢复条」与 TAB 条同处吸顶栈（见下方渲染处注释），偏移量要含 TAB 条外层 sticky 盒的
 * 上内边距（base 4px / md 6px），否则会压住 TAB 条。
 */
// Sticky offset for the quick-restore bar = tab bar 46px + the tab bar wrapper's own
// top padding (pt-1 = 4px, md:pt-1.5 = 6px) => 50px / 52px. A bare 46px let the
// restore bar cover the tab bar by 6px once both were stuck.
const CONSOLE_TAB_BAR_STICKY_TOP = 'top-[50px] md:top-[52px]';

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

/**
 * 模块折叠容器：隐藏时 CSS 折叠（grid-rows 0fr）而非卸载，
 * 保持面板挂载避免重复拉取数据，并用过渡动画实现无缝展开/收起。
 */
function ModuleCollapse({ name, visible, children }: { name: string; visible: boolean; children: React.ReactNode }) {
  // 首屏瘦身：隐藏的模块**不挂载** children，否则里面的 lazy 面板会在首屏全部下载。
  // 一旦显示过就保持挂载（保留滚动/表单状态，也保住收起动画）。
  const [mounted, setMounted] = useState(visible);
  useEffect(() => {
    if (visible && !mounted) setMounted(true);
  }, [visible, mounted]);
  return (
    <div
      data-testid={`module-collapse-${name}`}
      data-visible={visible ? 'true' : 'false'}
      aria-hidden={!visible}
      className={`grid transition-[grid-template-rows,opacity] duration-300 ease-in-out ${
        visible ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0'
      }`}
    >
      <div className="min-h-0 overflow-hidden">{mounted ? children : null}</div>
    </div>
  );
}

/** 中控台标题区的紧凑动作按钮：图标 28px，说明走 Tooltip，可访问名仍是完整文案。 */
function ConsoleIconAction({
  label,
  children,
  onClick,
  disabled = false,
  active = false,
  loading = false,
}: {
  label: string;
  children: React.ReactNode;
  onClick: () => void;
  disabled?: boolean;
  active?: boolean;
  loading?: boolean;
}) {
  return (
    <Tooltip content={label}>
      <button
        type="button"
        aria-label={label}
        disabled={disabled}
        onClick={onClick}
        className={`flex h-7 w-7 items-center justify-center rounded-md transition-colors ${
          active
            ? 'bg-primary/15 text-primary'
            : 'text-muted-text hover:bg-hover hover:text-foreground'
        } disabled:cursor-not-allowed disabled:opacity-40`}
      >
        {loading ? (
          <span
            className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent"
            aria-hidden="true"
          />
        ) : children}
      </button>
    </Tooltip>
  );
}

/** 「公共池报告更新于 X 前」的轻量文案（只用于提示，不做精确时间显示） */
const formatPoolAge = (iso?: string | null): string => {
  if (!iso) return '刚刚';
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return '刚刚';
  const minutes = Math.max(0, Math.round((Date.now() - at) / 60000));
  if (minutes < 1) return '刚刚';
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.round(hours / 24)} 天前`;
};

const HomePage: React.FC = () => {
  const { notificationsEnabled, setNotificationsEnabled } = useUIStore();
  /** 屏上报告来自公共池时的元信息（"更新于 X 前 / 正在后台刷新"轻提示用） */
  const poolReport = useStockPoolStore((state) => state.poolReport);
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
  // 资金管理模块（位于 T+0 实时监控矩阵下方）：默认跟随智能显隐
  const fundVis = useSmartVisibility('dsa_fund_management_vis_mode', 'auto');

  // ── 中控台 TAB：默认只显示「四价强弱榜」，切换 TAB 时替换显示 ──
  // 模块自身仍保留钉住开关（pinned-closed 可强制隐藏当前模块）。
  // 不做持久化：每次进入首页都回到默认模块，避免上次停留的模块让默认视图不确定。
  const [activeConsoleTab, setActiveConsoleTab] = useState<string>(DEFAULT_CONSOLE_TAB);

  /**
   * 已激活过的中控台 TAB（首屏只挂载默认 TAB 的面板）。
   *
   * 背景（2026-10-16 全系统冒烟实测）：模块区为了"切换不重拉"一直被整体挂载，
   * 于是打开首页就并发触发 /market-quant/overview（8.4s）、/market-review/latest（8.4s）、
   * /short-term-review/limit-up-ladder（13s）、/api/v1/intraday/watch 等重接口，
   * 首屏被拖到 13~48s（热态仅 2.5s）。
   * 现在改为：**面板首次被切到才挂载**，之后保持挂载（仍然"切回来不重拉"）。
   * 注意 ModuleCollapse 外壳照常渲染 —— TAB 门控、吸顶与既有断言都不受影响。
   */
  const [openedConsoleTabs, setOpenedConsoleTabs] = useState<string[]>([DEFAULT_CONSOLE_TAB]);
  const tabActivated = (id: string) => openedConsoleTabs.includes(id);

  /**
   * 首屏画完之后再预热其余 TAB 的面板（延迟挂载 + 延迟预热）：
   * 首屏不再和 /market-quant/overview（8.4s）、/market-review/latest（8.4s）抢带宽与线程，
   * 但也不至于让用户切到「量化雷达」时才从零开始等（实测懒挂载后首次进入要 18s）。
   * 挂载后保持，切来切去不会重复取数。
   */
  useEffect(() => {
    const WARM_AFTER_MS = 6000;
    const timer = window.setTimeout(() => {
      setOpenedConsoleTabs((prev) =>
        prev.length >= 7
          ? prev
          : Array.from(new Set([...prev, 't0', 'pre-market', 'screening', 't0-prediction', 'quant', 'fund', 'intraday'])),
      );
    }, WARM_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, []);

  // 大盘复盘产出（或切到历史复盘）后自动切到 review 视图：
  // review 区块受 activeConsoleTab 门控，不自动切换结果会被当前模块挡住看不见。
  // 该视图已不再占 TAB 条按钮（避免与「开盘前研判」内的大盘复盘卡重复），
  // 仍可通过顶部「指数速览」概览卡（moduleId="review"）打开。
  useEffect(() => {
    if (marketReviewReport || marketReviewPayload) {
      setActiveConsoleTab('review');
    }
  }, [marketReviewReport, marketReviewPayload]);

  // 中控台功能模块，顺序即卡片条顺序（「T+0监控」居首；默认模块见 DEFAULT_CONSOLE_TAB）
  // 2026-10-16：「开盘前研判」已从 TAB 条移到天气卡「系统控制中心」的操作组里
  //（渲染成「运行配置」左边那一格，见 SystemControlCenter 的 onOpenPreMarket）
  // 2026-10-16：「分钟预测」TAB 按钮下线（用户反馈用途不明）；模块渲染块保留（禁用而非删除）
  const consoleTabs = useMemo(
    () => [
      { id: 't0', label: 'T+0监控' },
      { id: 'four-price-rank', label: '四价强弱榜' },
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
    // 首次切到这个 TAB：放行它的面板挂载（见 openedConsoleTabs 的注释）
    setOpenedConsoleTabs((prev) => (prev.includes(id) ? prev : [...prev, id]));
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
  // 吸顶栈高度（TAB 条 + 恢复条）——进入中控台时要让开它们，否则控制台页眉会被吸顶条压住
  const tabBarStickyRef = useRef<HTMLDivElement | null>(null);
  const restoreBarRef = useRef<HTMLDivElement | null>(null);
  /** 进入中控台后的持续对齐会话（导航后 3 秒窗口内纠偏；下一次导航或卸载时结束） */
  const consoleAlignSessionRef = useRef<{ stop: () => void } | null>(null);
  /**
   * 本轮导航是否仍在「报告 / 分析未到齐」的准备期。
   *
   * 准备期内容会继续长高（乐观卡 → 真正的报告），而报告落地比 3 秒晚是常事：
   * 2026-10-16 线上反馈「打开个股，加载好还在底部不吸顶」就是这种情形——窗口早过了、
   * 报告才落地，浏览器的滚动锚定又把视口拽在页面底部。所以准备期不按时间停手，
   * 报告到齐后再给一个完整的收尾窗口。
   */
  const consoleAlignArmedRef = useRef(false);
  /** 上一轮效应里是否还在「准备期」（报告/分析未到齐），用于识别"报告刚落地" */
  const consoleAlignPreparingRef = useRef(false);
  // T+0 实时监控矩阵锚点：供右下角快速定位浮标使用
  const t0SectionRef = useRef<HTMLDivElement | null>(null);
  const t0NavSeq = useStockPoolStore((state) => state.t0NavSeq);
  const consumeT0Nav = useStockPoolStore((state) => state.consumeT0Nav);
  const t0Watchlist = useT0Store((state) => state.t0Watchlist);
  useEffect(() => {
    // 乐观态也算：点开的瞬间（报告还没到 / 分析任务还在跑）也要能把控制台滚进视野
    const isNewNav = consoleNavSeq > 0;
    if (isNewNav) consoleAlignArmedRef.current = true;
    // 报告还在路上（乐观态 / 加载态）时继续对齐：内容随后会长高，此时停手就等于停在错的位置
    const stillPreparing = !!consoleTarget || isLoadingReport;
    // 准备期结束（报告/分析到齐）值得重开一次完整窗口；这个状态要逐次记账
    const justLanded = consoleAlignPreparingRef.current && !stillPreparing;
    consoleAlignPreparingRef.current = stillPreparing;
    // 只有"用户/程序发起过导航"才允许对齐：后台自动加载报告（没有 consoleTarget、没导航过）
    // 一律不动视口，否则用户正在别处浏览时会被莫名其妙地拽走。
    if (!consoleAlignArmedRef.current) return;
    if (!selectedReport && !consoleTarget) {
      return;
    }
    if (selectedReport?.meta.reportType === 'market_review' && !consoleTarget) {
      return;
    }
    const scrollContainer = dashboardScrollRef.current;
    if (!scrollContainer) {
      return;
    }

    /**
     * 同一轮导航里本效应会再跑一次：rAF 里的 `consumeConsoleNav()` 把 `consoleNavSeq`
     * 归零（它就是依赖项之一）。那种重跑**不是**新导航，若在这里重开会话，等于每轮导航都
     * 自己把自己重启一遍——平滑滚动重来一次、450ms 沉降窗口重新计时，用户滚一下的「停手」
     * 也会被随后的重启抹掉（又被拽一次）。所以：会话还在、又不是新导航/刚落地，就沿用。
     */
    if (consoleAlignSessionRef.current && !isNewNav && !justLanded) return;

    // 新的导航请求（或报告刚落地）：结束上一轮对齐会话（同一时间只保留一个）
    consoleAlignSessionRef.current?.stop();

    // 让开吸顶栈：控制台页眉落在「TAB 条（+ 恢复条）」下方，而不是被它们压在底下
    const stickyStackHeight = () =>
      (tabBarStickyRef.current?.offsetHeight ?? 0)
      + (restoreBarRef.current?.offsetHeight ?? 0)
      + 8;
    const desiredTop = () => {
      const target = consoleSectionRef.current;
      if (!target) return null;
      return Math.max(
        0,
        target.getBoundingClientRect().top
          - scrollContainer.getBoundingClientRect().top
          + scrollContainer.scrollTop
          - stickyStackHeight(),
      );
    };
    const scrollToTop = (top: number, behavior: ScrollBehavior) => {
      if (typeof scrollContainer.scrollTo === 'function') {
        scrollContainer.scrollTo({ top, behavior });
      } else {
        scrollContainer.scrollTop = top;
      }
    };

    /**
     * 进入中控台后的**持续对齐窗口**。
     *
     * 只在导航瞬间滚一次是不够的：模拟盘 / 量化雷达 / T+0 矩阵这些模块的大表格是
     * **异步长高的**，滚完它才把内容铺开，于是控制台被挤到下面去（用户反馈"点了个股，
     * 中控台跑到下面了"）。这里在 3 秒窗口内每隔 120ms 核对一次落点，偏了就纠偏；
     * 用户一滚/一按就立刻停手（绝不和用户抢滚动）。
     *
     * 例外：报告/分析还在路上时**不按 3 秒停手**——乐观卡换成真正的报告会让内容再长一截，
     * 报告比窗口晚到就正好停在"控制台在下面"的位置（见 PREPARING_MAX_MS）。
     */
    const ALIGN_WINDOW_MS = 3000;
    // 准备期（报告/分析未到齐）的上限：不按 3 秒停手，但也不能因为状态卡住而永久占用定时器
    const PREPARING_MAX_MS = 20_000;
    const ALIGN_INTERVAL_MS = 120;
    const DRIFT_TOLERANCE_PX = 24;
    const SMOOTH_SETTLE_MS = 450; // 平滑滚动在飞的时候别插自动纠偏，否则会跳
    // 用户一动（滚轮 / 触摸 / 按键）就停手：对齐是我们的建议，不是和用户抢滚动位置
    const USER_INPUT_EVENTS = ['wheel', 'touchstart', 'keydown'] as const;
    const startedAt = performance.now();
    let stopped = false;
    let rafId = 0;
    let intervalId: number | null = null;
    // 对齐期间关掉浏览器的滚动锚定：内容被替换（乐观卡 → 报告）时锚定会把视口拽回底部，
    // 正好抵消我们刚算好的落点（用户看到的就是"加载好还在底部"）。会话结束即还原。
    const previousOverflowAnchor = scrollContainer.style.overflowAnchor;
    scrollContainer.style.overflowAnchor = 'none';

    const stop = () => {
      if (stopped) return;
      stopped = true;
      window.cancelAnimationFrame(rafId);
      if (intervalId !== null) window.clearInterval(intervalId);
      for (const eventName of USER_INPUT_EVENTS) window.removeEventListener(eventName, stop);
      scrollContainer.style.overflowAnchor = previousOverflowAnchor;
      consoleAlignArmedRef.current = false;
      if (consoleAlignSessionRef.current?.stop === stop) consoleAlignSessionRef.current = null;
    };
    consoleAlignSessionRef.current = { stop };
    for (const eventName of USER_INPUT_EVENTS) {
      window.addEventListener(eventName, stop, { passive: true });
    }

    rafId = window.requestAnimationFrame(() => {
      const first = desiredTop();
      if (first !== null) scrollToTop(first, 'smooth');
      consumeConsoleNav();

      intervalId = window.setInterval(() => {
        if (stopped) return;
        const elapsed = performance.now() - startedAt;
        if (elapsed > (stillPreparing ? PREPARING_MAX_MS : ALIGN_WINDOW_MS)) {
          stop();
          return;
        }
        if (elapsed < SMOOTH_SETTLE_MS) return;
        const top = desiredTop();
        if (top === null) return;
        if (Math.abs(scrollContainer.scrollTop - top) <= DRIFT_TOLERANCE_PX) return;
        scrollToTop(top, 'auto');
      }, ALIGN_INTERVAL_MS);
    });

    // 刻意**不在 cleanup 里 stop()**：consumeConsoleNav() 会把 consoleNavSeq 归零，
    // 本效应随即重跑一次（属于同一次导航），若在这里收尾就会把刚开的对齐窗口掐掉。
    // 会话由「下一次导航请求」或「组件卸载」结束（见下面的卸载收尾效应）。
  }, [consoleNavSeq, selectedReport, consoleTarget, isLoadingReport, consumeConsoleNav]);

  /** 卸载时收尾对齐会话，避免离开首页后还留着定时器/监听 */
  useEffect(() => () => {
    consoleAlignSessionRef.current?.stop();
    consoleAlignSessionRef.current = null;
  }, []);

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

  /**
   * 正在跑分析的票 → 进度（0~100），喂给个股栏卡片。
   *
   * 用户点「重跑」提交后，卡面直接长出一条「分析中 N%」，不用去控制台任务面板里找
   * （2026-10-17 用户诉求 ①）。
   */
  const taskProgressByCode = useMemo(() => {
    const map = new Map<string, number>();
    activeTasks.forEach((task) => {
      const code = (task.stockCode || '').trim();
      if (!code) return;
      if (task.status !== 'pending' && task.status !== 'processing') return;
      const progress = typeof task.progress === 'number' ? task.progress : 0;
      map.set(code, Math.max(map.get(code) ?? 0, progress));
    });
    return map;
  }, [activeTasks]);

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
            void handleSubmitAnalysis(queryText, stockName ?? '', 'manual');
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
   * 首页统一选股入口（**未命中个股栏时会自动提交分析**）：
   * - 已在个股栏 → 直接打开已有中控台，不重复分析
   * - 不在个股栏 → 提交深度分析，完成后自动进入中控台
   *
   * 适用于"搜索/提交"这类**明确意图是产出报告**的入口。
   */
  const handleOpenOrAnalyzeStock = useCallback(
    (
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
      // 个股栏里没有 → 提交深度分析（这是"我要报告"的入口：主动搜索、点「分析」、点「重新分析」）；
      // 同时立刻把控制台切到"正在分析 <该股>"，用户不用盯着空态等任务跑完。
      // 注意：「点到一只票就想看看」的面板入口走 handleBrowseStock（池优先，不提交任务）。
      openConsoleForStock({ code: queryText, name: stockName, analyzing: true });
      useStockPoolStore.getState().markConsoleNav();
      handleSubmitAnalysis(queryText, stockName ?? '', selectionSource ?? 'manual');
    },
    [findStockBarItem, handleSubmitAnalysis, openConsoleForStock, openTrackedStockConsole],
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
          {/* pendingRecordId/pendingStockCode = 乐观态：点下去那一刻就把「当前查看」
              落到这张卡上（标记 + 吸顶），不等报告回来——加载窗口里左边也有反应。 */}
          <StockBar
            items={mergedStockBarItems}
            isLoading={isLoadingStockBar}
            selectedStockCode={selectedReport?.meta.stockCode}
            selectedRecordId={selectedReport?.meta.id}
            pendingRecordId={pendingConsoleTarget?.recordId}
            pendingStockCode={pendingConsoleTarget?.code}
            onItemClick={handleHistoryItemClick}
            onDeleteStock={handleDeleteStock}
            onReanalyzeStock={handleReanalyzeStockBarItem}
            onAddStock={(code, name, source) => handleSubmitAnalysis(code, name ?? '', source ?? 'manual')}
            onSelectAlertLog={(log) => handleOpenOrAnalyzeStock(log.code)}
            onOpenStockConsole={(code) => handleBrowseStock(code)}
            onImportPoolNewer={(code) => void handleImportPoolNewer(code)}
            taskProgressByCode={taskProgressByCode}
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
      pendingConsoleTarget?.recordId,
      pendingConsoleTarget?.code,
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
          onOpenPreMarket={() => openConsoleTab('pre-market')}
          preMarketActive={activeConsoleTab === 'pre-market'}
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
    activeConsoleTab,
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
              {/* 「桌面端」下载入口（2026-10-16 从 TAB 条右端移到顶栏动作区）：
                  TAB 条只承担"切换模块"，下载与「推送通知 / 大盘复盘 / 分析」同属页面级动作。 */}
              <DesktopDownloadButton className="h-10 border-subtle bg-surface/60 px-3" />
              {/* 运行中任务胶囊（2026-10-18 从「天气预测 → 系统控制中心」上移到页眉）：
                  页面级状态与页面级动作同区，天气卡不再为自己的状态单开一行。 */}
              {activeTasks.length > 0 ? (
                <button
                  type="button"
                  onClick={() => setIsTaskDrawerOpen(true)}
                  aria-label="点击查看运行中任务"
                  title={`${activeTasks.length} 个任务运行中，点击查看`}
                  className="flex h-10 shrink-0 items-center gap-1.5 rounded-xl border border-cyan/30 bg-cyan/15 px-3 text-[11px] font-bold text-cyan transition-all hover:bg-cyan/25"
                >
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-cyan" aria-hidden="true" />
                  <span className="whitespace-nowrap">{activeTasks.length} 任务运行</span>
                </button>
              ) : null}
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
            className={`flex-1 min-w-0 min-h-0 overflow-x-hidden overflow-y-auto overscroll-contain touch-pan-y transition-all duration-300 ease-in-out pb-0 ${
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
              fundVis.handleScroll(currentScrollY);
            }}
          >
            {/* 功能模块区：并入主滚动流（连续页面），收起模块 CSS 折叠、保持挂载；
                滚动到子页面顶部时，固定隐藏模块自动展开。 */}
            <div className="shrink-0 pt-0">
              <ModuleCollapse name="weather" visible={weatherVis.visible}>
                <div className="mb-2 transition-all duration-300 ease-in-out">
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
                **不变量**：TAB 条上方只允许"高度不随滚动变化"的内容（当前是天气模块
                且它已不做滚动折叠）。任何在滚动过程中改变 TAB 条上方高度的逻辑，都会让
                吸顶条在"未吸顶 ⇄ 吸顶"之间跳变，并可能与浏览器滚动锚定互相喂回形成振荡。 */}
            <div
              ref={tabBarStickyRef}
              className="sticky top-0 z-40 -mt-1 pt-1 md:-mt-1.5 md:pt-1.5 mb-2 bg-background/95 backdrop-blur-sm"
            >
              <ConsoleTabBar
                tabs={consoleTabs}
                activeId={activeConsoleTab}
                onChange={openConsoleTab}
              />
            </div>
            {/* 快速恢复条（sticky 置顶）：个股栏被隐藏 / 模块被手动锁定收起时出现。
                原先两条各自渲染，同时命中会叠成两条占高度，这里合并为一条。
                吸顶位置下移到 TAB 条下方，否则两条同为 top-0 会互相遮挡。

                **位置**：它必须是主滚动区里靠前的内容（TAB 条之后、模块内容之前）。
                早先它渲染在整段内容的最后，于是只有滚到页面底部才看得到——而它的作用恰恰是
                "模块被收起时给一个回收入口"，用户滚到中控台深处时反而找不到它。
                现在它跟着 TAB 条一起吸顶：只要它在视口内就会钉在 TAB 条下方，滚到哪都点得到。 */}
            {hasCollapsedModule || !stockBarVisible ? (
              <div
                ref={restoreBarRef}
                className={`sticky ${CONSOLE_TAB_BAR_STICKY_TOP} z-30 mb-2 ${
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

            {/* TAB 条以下：首页核心概览卡 + 各 TAB 模块 */}
            <div className="shrink-0 pt-0">
              <div className="mb-2">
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
                  onOpenTopPick={(pick) => handleBrowseStock(pick.code, pick.name ?? undefined)}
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
                  className="mb-2"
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
              {/* 行业势力图：独立模块嵌入，避免随首页 bundle 改动而回退 */}
              {activeConsoleTab === 'industry' ? (
                <div
                  ref={setConsoleModuleRef('industry')}
                  className="mb-2"
                >
                  <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">行业势力图加载失败</div>}>
                    <MarketForceMapPanel
                      selectedStockCode={selectedReport?.meta.reportType === 'market_review' ? undefined : selectedReport?.meta.stockCode}
                      selectedStockName={selectedReport?.meta.stockName}
                    />
                  </ErrorBoundary>
                </div>
              ) : null}
              {/* 全善庄名单：TAB 按钮已下线（与「开盘前研判」内的全善庄名单重复）；
                  模块渲染块保留（禁用而非删除），便于需要时恢复 TAB 直达 */}
              {activeConsoleTab === 'zhuang' ? (
                <div
                  ref={setConsoleModuleRef('zhuang')}
                  className="mb-2"
                >
                  <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">全善庄名单加载失败</div>}>
                    <AllGoodZhuangPanel onSelectStock={handleBrowseStock} />
                  </ErrorBoundary>
                </div>
              ) : null}
              {/* 「四价强弱榜」（2026-10-16）：从生产台账挑出四价预期涨幅/跌幅前 5；
                  两档都收但逐行标档位（面板档实测 close MAPE 4.9%、包住率 38%）。 */}
              <ModuleCollapse name="four-price-rank" visible={activeConsoleTab === 'four-price-rank'}>
                <div className="mb-2 transition-all duration-300 ease-in-out">
                    <FourPriceRankPanel onSelectStock={handleBrowseStock} />
                </div>
              </ModuleCollapse>
              <ModuleCollapse name="pre-market" visible={activeConsoleTab === 'pre-market' && preMarketVis.visible}>
                {tabActivated('pre-market') ? (
                <div ref={setConsoleModuleRef('pre-market')} className="mb-2 transition-all duration-300 ease-in-out">
                  <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">开盘前市场研判加载失败</div>}>
                    <PreMarketAnalysisPanel
                      visibilityMode={preMarketVis.mode}
                      onToggleVisibility={preMarketVis.togglePin}
                      onSelectStock={handleBrowseStock}
                    />
                  </ErrorBoundary>
                </div>
                ) : null}
              </ModuleCollapse>
              {/* 最新选股成果：中控台 TAB「选股成果」 */}
              <ModuleCollapse name="screening" visible={activeConsoleTab === 'screening' && screeningVis.visible}>
                {tabActivated('screening') ? (
                <div ref={setConsoleModuleRef('screening')} className="mb-2 transition-all duration-300 ease-in-out">
                  <LatestScreeningPanel
                    onSelectStock={handleBrowseStock}
                    visible={activeConsoleTab === 'screening' && screeningVis.visible}
                    visibilityMode={screeningVis.mode}
                    onToggleVisibility={screeningVis.togglePin}
                  />
                </div>
                ) : null}
              </ModuleCollapse>
              {/* T+0 实时监控矩阵：中控台 TAB「T+0监控」 */}
              <ModuleCollapse name="t0" visible={activeConsoleTab === 't0' && t0Vis.visible}>
                {tabActivated('t0') ? (
                <div
                  ref={(node) => {
                    t0SectionRef.current = node;
                    consoleModuleRefs.current.t0 = node;
                  }}
                  className="mb-2 flex flex-col gap-3 transition-all duration-300 ease-in-out"
                >
                  <T0WatchlistPanel
                    onSelectStock={handleBrowseStock}
                    isTracked={isStockTracked}
                    visible={activeConsoleTab === 't0' && t0Vis.visible}
                    visibilityMode={t0Vis.mode}
                    onToggleVisibility={t0Vis.togglePin}
                  />
                </div>
                ) : null}
              </ModuleCollapse>
              {/* T+0 个股交易分析与预测 DOCK：中控台 TAB「T+0预测」 */}
              <ModuleCollapse name="t0-prediction" visible={activeConsoleTab === 't0-prediction'}>
                {tabActivated('t0-prediction') ? (
                <div ref={setConsoleModuleRef('t0-prediction')} className="mb-2 transition-all duration-300 ease-in-out">
                  <T0TradingPredictionDock
                    onSelectStock={handleBrowseStock}
                    visible={activeConsoleTab === 't0-prediction'}
                  />
                </div>
                ) : null}
              </ModuleCollapse>
              {/* 全市场量化雷达：中控台 TAB「量化雷达」 */}
              {/* 分钟级动态预测：TAB 按钮已下线（2026-10-16，用户反馈用途不明）；
                  模块渲染块保留（禁用而非删除），需要时把 TAB 加回 consoleTabs 即可 */}
              <ModuleCollapse name="intraday" visible={activeConsoleTab === 'intraday'}>
                {tabActivated('intraday') ? (
                <div ref={setConsoleModuleRef('intraday')} className="mb-2 transition-all duration-300 ease-in-out">
                  <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">分钟级动态预测加载失败</div>}>
                    <IntradayWatchPanel
                      onSelectStock={handleBrowseStock}
                      visible={activeConsoleTab === 'intraday'}
                    />
                  </ErrorBoundary>
                </div>
                ) : null}
              </ModuleCollapse>
              <ModuleCollapse name="quant" visible={activeConsoleTab === 'quant'}>
                {tabActivated('quant') ? (
                <div ref={setConsoleModuleRef('quant')} className="mb-2 transition-all duration-300 ease-in-out">
                  <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">全市场量化雷达加载失败</div>}>
                    <MarketQuantPanel onSelectStock={handleBrowseStock} />
                  </ErrorBoundary>
                </div>
                ) : null}
              </ModuleCollapse>
              {/* 资金管理模块：位于「T+0 实时监控矩阵」下方，独立模块（可独立显隐/折叠） */}
              <ModuleCollapse name="fund-management" visible={activeConsoleTab === 'fund' && fundVis.visible}>
                {tabActivated('fund') ? (
                <div ref={setConsoleModuleRef('fund')} className="mb-2 transition-all duration-300 ease-in-out">
                  <ErrorBoundary fallback={<div className="p-4 text-center text-sm text-danger">资金管理模块加载失败</div>}>
                    <FundManagementPanel
                      onSelectStock={handleBrowseStock}
                      visible={fundVis.visible}
                      visibilityMode={fundVis.mode as 'auto' | 'pinned'}
                      onToggleVisibility={fundVis.togglePin}
                    />
                  </ErrorBoundary>
                </div>
                ) : null}
              </ModuleCollapse>
            </div>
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
            {!marketReviewReport && pendingConsoleTarget && (!selectedReport || analyzingTarget) ? (
              /* 乐观态（**只在屏幕上还没有任何报告时**用占位卡）：点了就立刻切到这只股票，
                 报告未到 / 分析未完成都不再"没反应"。
                 已经有一份报告在屏上时走下面那条：保持旧报告挂载、静默换入新报告——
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
                      {pendingConsoleTarget.name || consoleStockCode || '当前个股'}
                    </span>
                    {consoleStockCode ? (
                      <span className="font-mono text-sm text-secondary-text">{consoleStockCode}</span>
                    ) : null}
                    <span className="rounded-md bg-primary/15 px-2 py-0.5 text-xs font-bold text-primary ring-1 ring-primary/30">
                      {analyzingTarget ? '正在分析' : '正在打开报告'}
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
                        <span>进度 {pendingTaskProgress > 0 ? `${pendingTaskProgress}%` : '启动中'}</span>
                        {pendingTask?.message ? <span className="truncate">{pendingTask.message}</span> : null}
                      </div>
                      <p className="mt-4 text-sm text-secondary-text">
                        分析任务已提交，报告完成后会自动在这里打开；期间可以先用下方功能查看这只票的行情与凯利/引擎信号。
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
            ) : !marketReviewReport && isLoadingReport && !selectedReport ? (
              <div className="flex h-full flex-col items-center justify-center">
                <DashboardStateBlock title={t('home.loadingReport')} loading />
              </div>
            ) : !marketReviewReport && selectedReport ? (
              <div
                ref={consoleSectionRef}
                data-testid="console-section"
                className={`relative isolate ${CONSOLE_MAX_W} ${
                  isHistoryTrendOpen
                    ? 'max-w-none space-y-3 pb-0 transition-all'
                    : 'space-y-2 pb-0 transition-all'
                }`}
              >
                {poolReport ? (
                  <div
                    data-testid="console-pool-hint"
                    className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-amber-500/25 bg-amber-500/[0.06] px-2.5 py-1 text-[10px] text-muted-text"
                  >
                    <span className="font-semibold text-amber-400">公共池</span>
                    <span>报告更新于 {formatPoolAge(poolReport.generatedAt)}</span>
                    {poolReport.stale ? (
                      <span className="text-amber-400">· 正在后台刷新，完成后自动替换成新报告</span>
                    ) : (
                      <span>· 点报告里的「重新分析」可在本账户更新</span>
                    )}
                  </div>
                ) : null}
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
                {/* 中控台标题区（2026-10-17 重构）：左侧只留"正在浏览 + 名称 + 代码"，
                    右侧动作收进一组 28px 图标按钮（悬停有说明），不再用四个文字按钮占两行。 */}
                <div className="flex min-w-0 items-center gap-2">
                  {/* 名称/代码不再 flex-1 撑满：四个动作图标紧跟代码，而不是被推到最右端 */}
                  <div className="flex min-w-0 items-baseline gap-1.5">
                    {consoleStockLabel ? (
                      <Tooltip content={`正在浏览：${consoleStockLabel}`} className="min-w-0">
                        <span
                          data-testid="console-current-stock"
                          className="flex min-w-0 items-baseline gap-1.5"
                        >
                          <span className="shrink-0 text-[10px] font-medium text-muted-text">正在浏览</span>
                          {consoleStockName ? (
                            <span className="truncate text-sm font-bold leading-none text-foreground">
                              {consoleStockName}
                            </span>
                          ) : null}
                          {consoleStockCode ? (
                            <span className="shrink-0 font-mono text-[11px] leading-none text-secondary-text">
                              {consoleStockCode}
                            </span>
                          ) : null}
                        </span>
                      </Tooltip>
                    ) : null}
                    {pendingConsoleTarget ? (
                      <span
                        data-testid="console-loading-hint"
                        className="inline-flex shrink-0 items-center gap-1 rounded-full bg-primary/10 px-1.5 py-px text-[10px] font-medium text-primary"
                      >
                        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary" aria-hidden="true" />
                        {analyzingTarget ? '分析中' : '加载中'}
                      </span>
                    ) : null}
                  </div>
                  <div className="flex shrink-0 items-center gap-0.5 rounded-lg border border-border/50 bg-elevated/50 p-0.5">
                    {!isMarketReviewHistoryReport ? (
                      <>
                        <ConsoleIconAction
                          label={t('home.reanalyze')}
                          disabled={isAnalyzing || selectedReport.meta.id === undefined}
                          onClick={handleReanalyze}
                        >
                          <RefreshCw className="h-3.5 w-3.5" />
                        </ConsoleIconAction>
                        <ConsoleIconAction
                          label={t('home.askAi')}
                          disabled={selectedReport.meta.id === undefined}
                          onClick={handleAskFollowUp}
                        >
                          <MessageSquare className="h-3.5 w-3.5" />
                        </ConsoleIconAction>
                      </>
                    ) : (
                      <ConsoleIconAction
                        label={t('home.rerunMarketReview')}
                        disabled={isMarketReviewRunning}
                        loading={isMarketReviewRunning}
                        onClick={() => void handleTriggerMarketReview()}
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                      </ConsoleIconAction>
                    )}
                    <ConsoleIconAction
                      label={t('home.historyTrend')}
                      disabled={selectedReport.meta.id === undefined || isHistoryTrendUnavailable}
                      active={isHistoryTrendOpen}
                      onClick={() => {
                        if (isHistoryTrendOpen) {
                          closeHistoryTrend();
                          return;
                        }
                        void openHistoryTrend();
                      }}
                    >
                      <BarChart3 className="h-3.5 w-3.5" />
                    </ConsoleIconAction>
                    <ConsoleIconAction
                      label={t('home.fullReport')}
                      disabled={selectedReport.meta.id === undefined}
                      onClick={openMarkdownDrawer}
                    >
                      <FileText className="h-3.5 w-3.5" />
                    </ConsoleIconAction>
                  </div>
                  {/* 报告元信息 chips：市场阶段 / 分类 / 竞价 / 入监控 / 多维度问股 / 时间。
                      2026-10-18 从报告概览标题区上提到页眉，紧跟四个动作按钮（同一行）。 */}
                  <ReportMetaChips
                    meta={selectedReport?.meta}
                    className="min-w-0 flex-1"
                  />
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
                    onRangeChange={(range: StockHistoryRange) => void setStockHistoryRange(range)}
                    onLoadMore={() => void loadMoreStockHistory()}
                    onSelectRecord={(recordId: number) => void selectHistoryItem(recordId)}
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
        onSelectStock={handleBrowseStock}
        onJumpToMatrix={jumpToT0Matrix}
      />

    </div>
  );
};

export default HomePage;
