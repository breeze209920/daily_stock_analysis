import { useCallback, useEffect, useRef, useState } from 'react';
import { useStockPoolStore, type ConsoleTarget } from '../../stores/stockPoolStore';
import type { AnalysisReport, MarketReviewPayload } from '../../types/analysis';
import type { useSmartVisibility } from '../../hooks/useSmartVisibility';

type VisibilityState = ReturnType<typeof useSmartVisibility>;

type HomeConsoleNavigationOptions = {
  dashboardScrollRef: React.RefObject<HTMLElement | null>;
  selectedReport: AnalysisReport | null;
  consoleTarget: ConsoleTarget | null;
  isLoadingReport: boolean;
  marketReviewReport: string | null;
  marketReviewPayload: MarketReviewPayload | null;
  weatherVis: VisibilityState;
  preMarketVis: VisibilityState;
  screeningVis: VisibilityState;
  t0Vis: VisibilityState;
};

export const DEFAULT_CONSOLE_TAB = 'four-price-rank';

/**
 * 中控台页签：
 * - T+0 盯盘（原「T+0监控」+「T+0预测」合并）
 * - 分钟预测（分钟级动态预测 + 开盘后预测偏差校验面板）
 * - 多股盯盘（原 TAB 条右侧常驻入口，改为页签内嵌面板）
 * - 四价强弱榜 / 跟随交易 / 行业势力图 / 选股成果 / 量化雷达
 * 「跟随交易」也已内嵌为页签，不再跳转 /sim 大模块页面。
 */
const CONSOLE_TABS: Array<{ id: string; label: string; shortLabel: string }> = [
  { id: 't0', label: 'T+0盯盘', shortLabel: '⏱T+0' },
  { id: 'intraday', label: '分钟预测', shortLabel: '📈分钟' },
  { id: 'multi-monitor', label: '多股盯盘', shortLabel: '👁盯盘' },
  { id: 'four-price-rank', label: '四价强弱榜', shortLabel: '📊强弱' },
  { id: 'trading-monitor', label: '交易监控', shortLabel: '⚡监控' },
  { id: 'follow', label: '跟随交易', shortLabel: '🔁跟随' },
  { id: 'industry', label: '行业势力图', shortLabel: '🏭行业' },
  { id: 'screening', label: '选股成果', shortLabel: '🎯选股' },
  { id: 'quant', label: '量化雷达', shortLabel: '📡雷达' },
];

/**
 * Owns console-tab selection, first-activation gating, and scroll alignment.
 *
 * Keeping these imperative concerns outside HomePage prevents every dashboard
 * rerender from recreating navigation state and timer logic.
 */
export function useHomeConsoleNavigation({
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
}: HomeConsoleNavigationOptions) {
  const [activeConsoleTab, setActiveConsoleTab] = useState<string>(DEFAULT_CONSOLE_TAB);
  const [openedConsoleTabs, setOpenedConsoleTabs] = useState<string[]>([DEFAULT_CONSOLE_TAB]);
  const tabBarTopRef = useRef<HTMLDivElement | null>(null);
  const tabBarStickyRef = useRef<HTMLDivElement | null>(null);
  const restoreBarRef = useRef<HTMLDivElement | null>(null);
  const consoleSectionRef = useRef<HTMLDivElement | null>(null);
  const t0SectionRef = useRef<HTMLDivElement | null>(null);
  const consoleModuleRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const consoleAlignSessionRef = useRef<{ stop: () => void } | null>(null);
  const consoleAlignArmedRef = useRef(false);
  const consoleAlignPreparingRef = useRef(false);

  const consoleNavSeq = useStockPoolStore((state) => state.consoleNavSeq);
  const consumeConsoleNav = useStockPoolStore((state) => state.consumeConsoleNav);
  const t0NavSeq = useStockPoolStore((state) => state.t0NavSeq);
  const consumeT0Nav = useStockPoolStore((state) => state.consumeT0Nav);

  const tabActivated = useCallback(
    (id: string) => openedConsoleTabs.includes(id),
    [openedConsoleTabs],
  );

  const setConsoleModuleRef = useCallback(
    (id: string) => (node: HTMLDivElement | null) => {
      consoleModuleRefs.current[id] = node;
    },
    [],
  );

  // 大盘复盘只在「首次就绪且用户还没在看具体标的」时接管中控台。
  // 原写法只要 marketReviewReport / marketReviewPayload 存在就强制切到 review，
  // 而这两个状态每次轮询刷新都可能换引用，于是用户刚打开的个股中控台会被大盘页反复顶掉。
  const hasMarketReview = Boolean(marketReviewReport || marketReviewPayload);
  // 初值为 false：首次挂载时就已有复盘报告同样算「刚到达」，否则冷启动看不到复盘。
  const previousHasMarketReviewRef = useRef(false);
  useEffect(() => {
    const justArrived = hasMarketReview && !previousHasMarketReviewRef.current;
    previousHasMarketReviewRef.current = hasMarketReview;
    if (!justArrived) return;
    if (consoleTarget || selectedReport) return;
    setActiveConsoleTab('review');
  }, [consoleTarget, hasMarketReview, selectedReport]);

  // 打开个股 / 选中历史报告时，中控台必须能看到它：停在 review tab 就切回默认 tab。
  // （review tab 下所有个股/报告分支都不渲染，这正是「无法切换」的来源。）
  useEffect(() => {
    if (!consoleTarget && !selectedReport) return;
    setActiveConsoleTab((current) => (current === 'review' ? DEFAULT_CONSOLE_TAB : current));
  }, [consoleTarget, selectedReport]);

  const scrollDashboardTo = useCallback((top: number, behavior: ScrollBehavior) => {
    const scrollContainer = dashboardScrollRef.current;
    if (!scrollContainer) return;
    if (typeof scrollContainer.scrollTo === 'function') {
      scrollContainer.scrollTo({ top: Math.max(0, top), behavior });
      return;
    }
    scrollContainer.scrollTop = Math.max(0, top);
  }, []);

  const openConsoleTab = useCallback((rawId: string) => {
    // 兼容旧入口：原「T+0预测」页签已并入「T+0盯盘」。
    const id = rawId === 't0-prediction' ? 't0' : rawId;

    setActiveConsoleTab(id);
    setOpenedConsoleTabs((previous) => (
      previous.includes(id) ? previous : [...previous, id]
    ));

    if (id === 'pre-market' && preMarketVis.mode === 'pinned-closed' && !preMarketVis.visible) {
      preMarketVis.backToAuto();
    }
    if (
      (id === 't0' || id === 'quant')
      && t0Vis.mode === 'pinned-closed'
      && !t0Vis.visible
    ) {
      t0Vis.backToAuto();
    }
    if (id === 'screening' && screeningVis.mode === 'pinned-closed' && !screeningVis.visible) {
      screeningVis.backToAuto();
    }

    // Wait for the replacement tab to finish layout before measuring its anchor.
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
      const scrollContainer = dashboardScrollRef.current;
      const anchor = tabBarTopRef.current;
      if (!scrollContainer || !anchor) return;
      const top = (
        anchor.getBoundingClientRect().top
        - scrollContainer.getBoundingClientRect().top
        + scrollContainer.scrollTop
      );
      scrollDashboardTo(top, 'smooth');
    }));
  }, [
    preMarketVis.backToAuto,
    preMarketVis.mode,
    preMarketVis.visible,
    screeningVis.backToAuto,
    screeningVis.mode,
    screeningVis.visible,
    scrollDashboardTo,
    t0Vis.backToAuto,
    t0Vis.mode,
    t0Vis.visible,
  ]);

  const jumpToT0Matrix = useCallback(() => {
    openConsoleTab('t0');
    window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
      const scrollContainer = dashboardScrollRef.current;
      const target = t0SectionRef.current;
      if (!scrollContainer || !target) return;
      const top = (
        target.getBoundingClientRect().top
        - scrollContainer.getBoundingClientRect().top
        + scrollContainer.scrollTop
      );
      scrollDashboardTo(top, 'smooth');
    }));
  }, [openConsoleTab, scrollDashboardTo]);

  useEffect(() => {
    if (t0NavSeq <= 0) return;
    jumpToT0Matrix();
    consumeT0Nav();
  }, [consumeT0Nav, jumpToT0Matrix, t0NavSeq]);

  useEffect(() => {
    const isNewNav = consoleNavSeq > 0;
    if (isNewNav) consoleAlignArmedRef.current = true;
    const stillPreparing = !!consoleTarget || isLoadingReport;
    const justLanded = consoleAlignPreparingRef.current && !stillPreparing;
    consoleAlignPreparingRef.current = stillPreparing;
    if (!consoleAlignArmedRef.current) return;
    if (!selectedReport && !consoleTarget) return;
    if (selectedReport?.meta.reportType === 'market_review' && !consoleTarget) return;

    const scrollContainer = dashboardScrollRef.current;
    if (!scrollContainer) return;

    // The nav sequence resets inside this effect. Reuse the active session for
    // that internal rerender instead of restarting smooth scrolling.
    if (consoleAlignSessionRef.current && !isNewNav && !justLanded) return;
    consoleAlignSessionRef.current?.stop();

    const stickyStackHeight = () => (
      (tabBarStickyRef.current?.offsetHeight ?? 0)
      + (restoreBarRef.current?.offsetHeight ?? 0)
      + 8
    );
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

    const ALIGN_WINDOW_MS = 3000;
    const PREPARING_MAX_MS = 20_000;
    const ALIGN_INTERVAL_MS = 120;
    const DRIFT_TOLERANCE_PX = 24;
    const SMOOTH_SETTLE_MS = 450;
    const USER_INPUT_EVENTS = ['wheel', 'touchstart', 'keydown'] as const;
    const startedAt = performance.now();
    let stopped = false;
    let rafId = 0;
    let intervalId: number | null = null;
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
      if (consoleAlignSessionRef.current?.stop === stop) {
        consoleAlignSessionRef.current = null;
      }
    };

    consoleAlignSessionRef.current = { stop };
    for (const eventName of USER_INPUT_EVENTS) {
      window.addEventListener(eventName, stop, { passive: true });
    }

    rafId = window.requestAnimationFrame(() => {
      const first = desiredTop();
      if (first !== null) {
        if (typeof scrollContainer.scrollTo === 'function') {
          scrollContainer.scrollTo({ top: first, behavior: 'smooth' });
        } else {
          scrollContainer.scrollTop = first;
        }
      }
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
        if (typeof scrollContainer.scrollTo === 'function') {
          scrollContainer.scrollTo({ top, behavior: 'auto' });
        } else {
          scrollContainer.scrollTop = top;
        }
      }, ALIGN_INTERVAL_MS);
    });
  }, [
    consoleNavSeq,
    consoleTarget,
    consumeConsoleNav,
    isLoadingReport,
    selectedReport,
  ]);

  useEffect(() => () => {
    consoleAlignSessionRef.current?.stop();
    consoleAlignSessionRef.current = null;
  }, []);

  const hasCollapsedModule = (
    (weatherVis.mode === 'pinned-closed' && !weatherVis.visible)
    || (t0Vis.mode === 'pinned-closed' && !t0Vis.visible)
    || (screeningVis.mode === 'pinned-closed' && !screeningVis.visible)
    || (preMarketVis.mode === 'pinned-closed' && !preMarketVis.visible)
  );

  return {
    activeConsoleTab,
    consoleTabs: CONSOLE_TABS,
    dashboardScrollRef,
    tabBarTopRef,
    tabBarStickyRef,
    restoreBarRef,
    consoleSectionRef,
    t0SectionRef,
    openConsoleTab,
    jumpToT0Matrix,
    tabActivated,
    setConsoleModuleRef,
    hasCollapsedModule,
  };
}
