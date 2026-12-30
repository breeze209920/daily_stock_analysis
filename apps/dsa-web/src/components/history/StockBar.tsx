import type React from 'react';
import { useState, useCallback, useRef, useEffect, useMemo } from 'react';
import { AnchoredPortal, ScrollArea, Tooltip } from '../common';
import { DashboardStateBlock } from '../dashboard';
import { StockBarItemComponent } from './StockBarItem';
import type { StockBarItem as StockBarItemType } from '../../types/analysis';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { useRealtimeQuotesBatch, useStockBarTechnicalData } from '../../hooks';
import { useHoldingsOverview } from '../../hooks/useHoldingsOverview';
import { lockedStocksApi, type LockedStock } from '../../api/lockedStocks';
import { notification } from '../common';
import { calcCES } from '../../utils/compositeSignal';
import type { CESVerdict } from '../../utils/compositeSignal';
import { areStockCodesEquivalent, buildStockCodeIndex, lookupStockCode, normalizeStockCode, stockCodeKey } from '../../utils/stockCode';
import { prefetchQuotes } from '../../utils/quotePrefetch';
import { useT0Store } from '../../stores/t0Store';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import { useAlertLogStore } from '../../stores/alertLogStore';
import { TransactionLedgerModal } from '../lockedStocks/TransactionLedgerModal';
import { StockLockActionModal } from '../lockedStocks/StockLockActionModal';
import { getStockPriceAlerts, removePriceAlert } from '../../hooks/usePriceAlert';
import { sendNotification } from '../../utils/notificationUtils';
import useSWR from 'swr';
import { LayoutGroup, motion } from 'framer-motion';
import { RefreshCw, LayoutGrid, Filter, Briefcase, TrendingUp, Activity, TrendingDown, Clock, Newspaper, Sparkles, Zap, UsersRound, ArrowUpDown, ChevronRight, ChevronDown, Check, X } from 'lucide-react';
import { valueAssessmentApi, type ValueAssessment } from '../../api/valueAssessment';
import { jiayiScoreApi, type JiayiPrediction, type JiayiScoreItem } from '../../api/jiayiScore';
import { stocksApi, type EngineSignalItem } from '../../api/stocks';
import {
  stockForecastApi,
  type TrendForecastItem,
  type DividendOpportunityItem,
} from '../../api/stockForecast';
import { StockAutocomplete } from '../StockAutocomplete';
import { buildPredictionQuote, isUsablePrediction } from '../../utils/predictionBasis';
import { lowToClosePct } from '../../utils/predictionOhlc';
import { resolveStopLoss, resolveT0Opportunity } from '../../utils/stockBarSignals';
import { loadAlertPrefs } from '../../utils/alertPrefs';
import { newsLinkApi, type NewsLinkStock } from '../../api/newsLink';
import { NewsSignalList } from './NewsSignalList';
import { screeningApi, type ScreeningTaskStatus } from '../../api/screening';
import { stockCategoryApi } from '../../api/stockCategory';
import type { StockCategoryItem, StockCategoryTag } from '../../types/stockCategory';
import { StockCategoryFilter, StockCategoryManager } from '../category';
import { industryHeatmapApi } from '../../api/industryHeatmap';
import { buildCategoryInsights } from '../../utils/categoryMomentum';
import apiClient from '../../api';
import { youziApi, type YouziOverviewItem } from '../../api/youzi';
import { formatDateTimeIntl, getTodayInShanghai } from '../../utils/format';

/** 评估更新时间：ISO → 北京时间 HH:mm（显式 Asia/Shanghai，避免浏览器时区偏差） */
const formatAssessmentTime = (iso?: string | null) => {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return formatDateTimeIntl(d.toISOString(), {
    locale: 'zh-CN',
    fields: { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false },
    empty: '',
  });
};

/** 三档价值分段样式：各自独立背景色，直观区分；卡片上不再单独贴评级标签 */
const TIER_SEGMENT_META = {
  high: {
    label: '高价值',
    hint: '值得入手',
    className: 'rounded-xl border border-emerald-500/25 bg-emerald-500/5',
    dot: 'bg-emerald-400',
    text: 'text-emerald-400',
  },
  medium: {
    label: '中等价值',
    hint: '不建议入手',
    className: 'rounded-xl border border-amber-500/15 bg-amber-500/[0.03]',
    dot: 'bg-amber-400/60',
    text: 'text-amber-400/80',
  },
  low: {
    label: '低价值',
    hint: '完全远离',
    className: 'rounded-xl border border-red-500/15 bg-red-500/[0.03]',
    dot: 'bg-red-400/60',
    text: 'text-red-400/80',
  },
} as const;

/** 个股栏选项卡：持仓与价值档位各自独立，避免「持仓排在前位」被误读为「真实高价值」 */
export type StockBarTab = 'all' | 'today' | 'holdings' | 'people' | 'high' | 'medium' | 'low' | 'pending' | 'news' | 'custom_screen';

const STOCK_BAR_TABS: { key: StockBarTab; label: string; dot: string; Icon: React.ElementType }[] = [
  { key: 'all', label: '全部', dot: 'bg-primary', Icon: LayoutGrid },
  { key: 'custom_screen', label: '指定筛选', dot: 'bg-purple-400', Icon: Filter },
  { key: 'today', label: '今日推荐', dot: 'bg-amber-400', Icon: Sparkles },
  { key: 'holdings', label: '💼 持仓', dot: 'bg-amber-400', Icon: Briefcase },
  { key: 'people', label: '大佬动向', dot: 'bg-violet-400', Icon: UsersRound },
  { key: 'high', label: '高价值', dot: 'bg-emerald-400', Icon: TrendingUp },
  { key: 'medium', label: '中等价值', dot: 'bg-amber-400/60', Icon: Activity },
  { key: 'low', label: '低价值', dot: 'bg-red-400/60', Icon: TrendingDown },
  { key: 'pending', label: '待评估', dot: 'bg-muted-text/50', Icon: Clock },
  { key: 'news', label: '资讯信号', dot: 'bg-sky-400', Icon: Newspaper },
];

/** 个股栏排序模式：LC（预LC）/ 价值 / 引擎 / 预测涨幅 / 最近分析 / 代码 */
type StockBarSortMode = 'lc' | 'value' | 'engine' | 'pct' | 'recent' | 'code';

const STOCK_BAR_SORTS: { key: StockBarSortMode; label: string; title: string; badge?: string }[] = [
  { key: 'lc', label: '预LC', title: '按预测 OHLC 的预LC（预测最低→预测收盘）涨幅降序；无预测四价的卡片沉底' },
  { key: 'pct', label: '预测涨幅', title: '预测未来3天上涨趋势与涨幅降序（展示预测数据与依据）' },
  { key: 'engine', label: '引擎', title: '按智能引擎多周期综合评分降序（≥62 看多 / ≤38 看空）' },
  { key: 'value', label: '价值', title: '按时效价值分与红利权益优先排序' },
  { key: 'recent', label: '最近', title: '按最近分析/报告生成时间降序（同一时间按股票代码升序，顺序稳定不抖动）' },
  { key: 'code', label: '代码', title: '按股票代码升序' },
];

/**
 * 排序下拉：常驻可见，默认「预LC」。
 *
 * 抽成独立组件是为了把它挂进分类筛选的次级动作行（与「管理分类体系与规则」
 * 同一行），不再单独占一行；菜单展开/收起状态仍由宿主持有。
 */
const StockBarSortMenu: React.FC<{
  menuRef: React.Ref<HTMLDivElement>;
  open: boolean;
  onToggle: () => void;
  sortMode: StockBarSortMode;
  onSelect: (mode: StockBarSortMode) => void;
}> = ({ menuRef, open, onToggle, sortMode, onSelect }) => {
  const activeSortOption = STOCK_BAR_SORTS.find((item) => item.key === sortMode) ?? STOCK_BAR_SORTS[0];
  const anchorRef = useRef<HTMLButtonElement | null>(null);
  return (
    <div ref={menuRef} role="group" aria-label={uiText('auto.components.1466')} className="relative flex items-center">
      <button
        ref={anchorRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={onToggle}
        className="flex items-center gap-1 rounded-md border border-border/45 bg-surface/60 px-2 py-1 text-caption font-semibold text-secondary-text transition-colors hover:border-primary/40 hover:text-primary"
      >
        <ArrowUpDown className="h-3 w-3" />
        <span>{uiText('auto.components.1465')}</span>
        <span className="text-primary">{activeSortOption.label}</span>
        <ChevronDown className={`h-3 w-3 transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {/* portal 到 body：避免被祖先卡片的 overflow:hidden 裁剪 */}
      <AnchoredPortal
        open={open}
        anchorRef={anchorRef}
        align="right"
        offset={4}
        className="z-dropdown w-44 overflow-hidden rounded-lg border border-border/60 bg-background/95 p-1 shadow-xl backdrop-blur-md"
      >
        <div role="menu" aria-label={uiText('auto.components.1466')}>
          {STOCK_BAR_SORTS.map((sm) => {
            const active = sortMode === sm.key;
            return (
              <button
                key={sm.key}
                type="button"
                role="menuitemradio"
                aria-checked={active}
                aria-label={sm.key === 'engine' ? uiText('auto.components.2551') : sm.title}
                onClick={() => onSelect(sm.key)}
                className={`flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-caption font-medium transition-colors ${
                  active ? 'bg-primary/15 text-primary' : 'text-secondary-text hover:bg-surface/60 hover:text-foreground'
                }`}
              >
                <span className="min-w-0 truncate">{sm.label}</span>
                {active ? <Check className="h-3 w-3 shrink-0" /> : null}
              </button>
            );
          })}
        </div>
      </AnchoredPortal>
    </div>
  );
};

/**
 * 排名用 LC：严格取预测 OHLC 的预LC =（预测收盘 - 预测最低）/ 预测最低。
 * 没有预测四价（或最低/收盘缺失）的卡片返回 null，排序时沉底。
 * 注意：按用户口径，排名不参与实时 LC 兜底——实时 LC 只用于卡片展示。
 */
function computeForecastLcPct(prediction: JiayiPrediction | null | undefined): number | null {
  // 必须与卡片展示同源：StockBarItem 用 lowToClosePct 渲染预LC，这里若另写一套，
  // 脏数据（NaN / Infinity / 非正 / 超上限 / 收 < 低）会出现「卡片显示 -- 却参与排名」
  // 或「显示 +5% 却按另一个值排序」。lowToClosePct 已内置这些校验，失败即返回 null 沉底。
  return lowToClosePct(prediction?.low, prediction?.close);
}

/**
 * 排序的统一兜底比较：股票代码升序，代码相同再按记录 id。
 *
 * 存在的意义是「确定性」：此前各排序模式在主指标相等时回落到实时涨幅，
 * 行情每几秒刷新 → 卡片反复互换位置，表现为列表抖动。这里改用本地记录里的
 * 稳定字段，同一次数据下无论刷新多少次，顺序都不变。
 */
function compareStockCodeAsc(a: StockBarItemType, b: StockBarItemType): number {
  const ac = (a.stockCode || '').toUpperCase();
  const bc = (b.stockCode || '').toUpperCase();
  if (ac !== bc) return ac < bc ? -1 : 1;
  return a.id - b.id;
}

const FALLBACK_TAB_ORDER: StockBarTab[] = ['today', 'high', 'medium', 'low', 'pending', 'holdings', 'people', 'all'];

import { StockBarLiveFilters } from './StockBarLiveFilters';
import { StockBarEmptyGuide } from './StockBarEmptyGuide';
import { uiText } from '../../i18n/translate';

interface StockBarProps {
  items: StockBarItemType[];
  isLoading: boolean;
  selectedStockCode?: string;
  selectedRecordId?: number;
  /**
   * 乐观态：刚点开、报告还没回来时的那只票（来自 store 的 consoleTarget）。
   *
   * 有它才能做到「点下去左边立刻有反应」——报告还在路上时，顶部固定卡就已经换成这只票、
   * 列表里那张也带上「当前查看」标记；否则加载窗口里左边毫无动静，用户看到的是
   * 「点了没动、加载完才跳一下」（2026-10-16 线上反馈）。
   */
  pendingRecordId?: number;
  pendingStockCode?: string;
  onItemClick: (recordId: number) => void;
  onDeleteStock?: (stockCode: string) => Promise<void> | void;
  onReanalyzeStock?: (stockCode: string, stockName: string) => void;
  /** 添加股票：提交深度分析任务，完成后自动进入个股栏 */
  onAddStock?: (stockCode: string, stockName?: string, source?: 'manual' | 'autocomplete') => void;
  /** 点击预警浮窗个股：直达该股控制台详情（未分析则先触发深度分析） */
  onOpenStockConsole?: (code: string) => void;
  /**
   * 「当前查看」置顶卡被点击：把中控台滚回视野，不重新拉取报告。
   * 不传时退回原来的 onItemClick（兼容旧用法/测试）。
   */
  onReturnConsole?: () => void;
  /** 点击「最近查看」里的紧凑标题行：打开该股中控台 */
  onSelectRecentStock?: (code: string, name?: string) => void;
  /** 「池↻更新」：一键把池里那份落成本账户历史（2026-10-17 用户诉求 ①） */
  onImportPoolNewer?: (code: string) => void;
  /** 正在跑分析的票 → 进度（0~100）：卡面上直接给进度（2026-10-17 用户诉求 ①） */
  taskProgressByCode?: Map<string, number>;
  isDeleting?: boolean;
  className?: string;
}

/**
 * 个股栏组件：以股票维度展示历史分析记录，每只股票只显示一条。
 * 大盘复盘不再进个股栏（只保留主页页眉入口），`MARKET` 条目会在这里被剔除。
 */
export const StockBar: React.FC<StockBarProps> = ({
  items: rawItems,
  isLoading,
  selectedStockCode,
  selectedRecordId,
  pendingRecordId,
  pendingStockCode,
  onItemClick,
  onDeleteStock,
  onReanalyzeStock,
  onAddStock,
  onOpenStockConsole,
  onReturnConsole,
  onSelectRecentStock,
  onImportPoolNewer,
  taskProgressByCode,
  isDeleting = false,
  className = '',
}) => {
  const { t } = useUiLanguage();
  const isMarketReview = useCallback((code: string) => code === 'MARKET', []);
  /**
   * 大盘复盘不再进个股栏（只保留主页页眉入口）。
   *
   * 只在渲染层剔除卡片不够：当前查看的大盘条目仍会以吸顶卡出现，
   * 待评估等分组也可能把它带进来。这里从数据源直接过滤，保证侧栏只剩个股。
   */
  const items = useMemo(
    () => rawItems.filter((item) => !isMarketReview(item.stockCode || '')),
    [rawItems, isMarketReview],
  );
  const [lockedDetails, setLockedDetails] = useState<Map<string, LockedStock>>(new Map());
  // 持仓台账的代码同样可能以不同写法录入；查找统一走规范码索引。
  const lockedByCode = useMemo(
    () => buildStockCodeIndex(Array.from(lockedDetails.values()).map((s) => [s.code, s] as [string, LockedStock])),
    [lockedDetails],
  );

  /**
   * 「持仓」tab 与右侧「我的持仓 / 四价强弱榜」对齐（2026-12-16）：
   * 两边必须读同一份持仓快照。旧实现只看 lockedStocks（标记买入），
   * 通过「新增持仓」记入 portfolio 账户的真实持仓在个股栏恒为空。
   *
   * 这里接入四个盯盘面板共用的 useHoldingsOverview：
   * - byCode = portfolio 真实持仓 ∪ lockedStocks ∪ 模拟持仓（同源 SWR 快照）；
   * - 用于「持仓」tab 的展示与止损口径（total 徽标 + 卡片列表 + 止损预警）；
   *   止损成本优先取快照 avgCost、lockedStocks 兜底；
   *   卡片「标记买入」徽标语义仍走 lockedByCode，不变。
   */
  const holdingsOverview = useHoldingsOverview();
  const holdingByCode = holdingsOverview.byCode;
  const [ledgerTarget, setLedgerTarget] = useState<LockedStock | null>(null);
  const [lockModalTarget, setLockModalTarget] = useState<{ code: string; name: string } | null>(null);
  // 今日风控预警日志写入全局 store（stores/alertLogStore），展示已迁至主页页眉
  // 的 HeaderAlertTicker；这里只保留写入，供「资金管理」等模块共写同一份日志。
  const [alertPrefs] = useState(() => loadAlertPrefs());
  // 置顶状态落在全局 store（localStorage 持久化），刷新页面后置顶不丢失。
  // store 写入的是 normalizeStockCode 后的规范码，比较时同样归一化——
  // 否则池里以 `SH600519` / `00700.HK` 形式录入的票会「点了置顶但不显示已置顶」。
  const pinnedStockCodes = useStockPoolStore((s) => s.pinnedStocks);
  const storeTogglePinStock = useStockPoolStore((s) => s.togglePinStock);
  const pinnedStocks = useMemo(
    () => new Set(pinnedStockCodes.map((code) => normalizeStockCode(code).toUpperCase())),
    [pinnedStockCodes],
  );
  const isPinnedStock = useCallback(
    (code: string) => !!code && pinnedStocks.has(normalizeStockCode(code).toUpperCase()),
    [pinnedStocks],
  );
  // 记录上一轮价格，用于目标价上穿/下穿判定
  const prevPriceRef = useRef<Record<string, number>>({});

  const addAlertLog = useAlertLogStore((s) => s.addLog);

  useEffect(() => {
    // 获取当前已锁定的股票列表及其详细信息，用以匹配买入价格
    lockedStocksApi.getLockedStocks('active').then((res) => {
      if (res.success && res.data) {
        const m = new Map<string, LockedStock>();
        res.data.forEach((s) => m.set(s.code, s));
        setLockedDetails(m);
        // 持仓股自动启用 T+0 做T盯盘（幂等）
        const ensureT0 = useT0Store.getState().ensureT0;
        res.data.forEach((s) => { if (s.code) ensureT0(s.code); });
      }
    }).catch(() => {});
  }, []);

  // ── 股票分类体系与标签状态 ──
  const [categories, setCategories] = useState<StockCategoryItem[]>([]);
  const [categoryTags, setCategoryTags] = useState<Record<string, StockCategoryTag>>({});
  const [selectedCategory, setSelectedCategory] = useState<string>('all');
  const [isCategoryManagerOpen, setIsCategoryManagerOpen] = useState(false);

  const fetchCategoryData = useCallback(async () => {
    try {
      const cats = await stockCategoryApi.getCategories(true);
      if (Array.isArray(cats)) {
        setCategories(cats);
      } else {
        setCategories([]);
      }
    } catch {
      setCategories([]);
    }
  }, []);

  useEffect(() => {
    fetchCategoryData();
  }, [fetchCategoryData]);

  // ── 分类实时势力：与「行业热力图」同源（60 秒轮询，失败静默回退静态标签）──
  const { data: categoryHeatmap } = useSWR(
    'industry-heatmap-category-momentum',
    async () => (await industryHeatmapApi.get(3)).data ?? null,
    { refreshInterval: 60_000, revalidateOnFocus: false, errorRetryCount: 1 },
  );
  const categoryInsights = useMemo(
    () => buildCategoryInsights(categories, categoryHeatmap?.industries ?? []),
    [categories, categoryHeatmap],
  );
  const marketAvgChangePct = categoryHeatmap?.stats?.avgChangePct ?? null;

  // 当个股栏的代码集合变化时，拉取并补齐类别标签。
  // 依赖「代码集合」而不是 items 引用：store 合并 / 池刷新 / 排序都会产生新数组，
  // 但代码集合没变时没必要整批重取。
  const categoryCodesKey = useMemo(
    () => items.map((it) => it.stockCode).filter((c) => c && c !== 'MARKET').join(','),
    [items],
  );
  useEffect(() => {
    const codes = categoryCodesKey ? categoryCodesKey.split(',') : [];
    if (!codes.length) return;

    stockCategoryApi.getBatchTags(codes)
      .then((tags) => {
        setCategoryTags((prev) => ({ ...prev, ...tags }));
      })
      .catch(() => {});
  }, [categoryCodesKey]);


    // ── 今日推荐：最新完成的筛选任务精选池（60 秒轮询，失败静默） ──
  const { data: todayScreening } = useSWR<ScreeningTaskStatus>(
    '/api/v1/screening/tasks/latest',
    screeningApi.getLatestTask,
    {
      refreshInterval: 60_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 30_000,
    },
  );
  
  // ── 指定筛选：从问财获取最新的结果 ──
  const { data: customScreenData, mutate: mutateCustomScreen, isValidating: isScreening } = useSWR<{ stocks: any[]; query?: string }>(
    '/api/v1/screening/custom_screen',
    async (url) => {
      const res = await apiClient.get<{ stocks: any[]; query?: string }>(url, { silent: true });
      return res.data;
    },
    { refreshInterval: 60_000 }
  );
  
  
  const handleAnalyzeAll = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (customScreenStocks.length === 0) return;
    try {
      const codes = customScreenStocks.map(s => s.code);
      // 后端限制单词批量最大 50 只
      if (codes.length > 50) {
        notification.warning({
          message: '超出门槛',
          description: `单次最多支持一键分析 50 只股票，当前共 ${codes.length} 只。建议缩紧筛选条件后重试。`,
          placement: 'topRight',
          duration: 4,
        });
        return;
      }
      
      await apiClient.post('/api/v1/analysis/analyze', {
        stock_codes: codes,
        async_mode: true,
        report_type: 'detailed',
        force_refresh: false,
      });

      notification.success({
        message: '分析任务已提交',
        description: `已成功向后台提交 ${codes.length} 只股票的智能分析任务！您可以在仪表盘查看进度。`,
        placement: 'topRight',
        duration: 4,
      });
    } catch (err: any) {
      console.error(err);
      notification.error({
        message: '提交失败',
        description: err.message || '提交失败，请检查网络或日志。',
        placement: 'topRight',
        duration: 4,
      });
    }
  };

  const handleRefreshCustomScreen = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (isScreening) return;
    try {
      await apiClient.post('/api/v1/screening/custom_screen?force=true', {
        query: customQuery,
      });
      await mutateCustomScreen();
    } catch (err) {
      console.error(err);
    }
  };

  useEffect(() => {
    if (customScreenData?.query) {
      setCustomQuery(customScreenData.query);
    }
  }, [customScreenData]);

  const customScreenStocks = useMemo(() => {
    return customScreenData?.stocks || [];
  }, [customScreenData]);

  const todayRecommendStocks = useMemo(() => {
    if (!todayScreening || todayScreening.status !== 'completed') return [];
    return Array.isArray(todayScreening.final_stocks) ? todayScreening.final_stocks : [];
  }, [todayScreening]);
  const todayRecommendTime = useMemo(() => {
    if (!todayScreening?.completed_at && !todayScreening?.created_at) return '';
    const value = todayScreening.completed_at || todayScreening.created_at || '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${date.getMonth() + 1}月${date.getDate()}日 ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }, [todayScreening]);

  // 「今日推荐」取的是最近一次完成的筛选任务，可能不是今天生成的。
  // 用北京时间日期做显式对比，避免标题写「今日」但内容是旧结果。
  const todayRecommendDateKey = useMemo(() => {
    const value = todayScreening?.completed_at || todayScreening?.created_at;
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(date);
  }, [todayScreening]);
  const isStaleTodayRecommend =
    todayRecommendDateKey !== '' && todayRecommendDateKey !== getTodayInShanghai();

  const realTimeCodes = useMemo(() =>
    Array.from(new Set([
      ...items.map((item) => item.stockCode),
      ...todayRecommendStocks.map((stock) => stock.code),
      ...customScreenStocks.map((stock) => stock.code),
    ]))
      .filter((code) => code && !isMarketReview(code))
      // 排序后再进 key：点开一只票会把它挪到个股栏最前，顺序变了不代表数据变了
      // （否则每点一次都要重拉 engine-signals / quotes / 评估三件套，2026-10-17）
      .sort(),
    [items, todayRecommendStocks, customScreenStocks, isMarketReview],
  );
  const { quotes: rawQuotes, isLoading: isQuotesLoading } = useRealtimeQuotesBatch(realTimeCodes);
  // 行情 Map 由后端 / WS 的原始代码作键，个股栏里的代码可能写成 `00700.HK` 等变体；
  // 统一建一份规范码索引，避免「同一只票换个写法就查不到行情」。
  const quotesByCode = useMemo(() => buildStockCodeIndex(rawQuotes.entries()), [rawQuotes]);

  // ── 技术数据（MA5策略 + 筹码分布）批量拉取，5分钟刷新，解决「无技术数据」/「筹码数据暂缺」 ──
  const barOnlyCodes = useMemo(
    () => items.map((i) => i.stockCode).filter((c) => c && !isMarketReview(c)),
    [items, isMarketReview],
  );
  const { strategyByCode, chipByCode, indicatorsByCode } = useStockBarTechnicalData(barOnlyCodes);

  // 点击锁定：先读锁定数据区分已锁定/未锁定（弹窗内部完成），未锁定填真实买入价与股数，已锁定走补仓/清仓
  const handleLockStock = useCallback((code: string, name: string) => {
    setLockModalTarget({ code, name });
  }, []);

  // ── K线引擎评分列（本系统日线多周期信号，10 分钟随后端缓存刷新） ──
  const { data: engineSignalsData } = useSWR(
    realTimeCodes.length > 0 ? ['stockbar-engine-signals', realTimeCodes.join(',')] : null,
    () => stocksApi.getEngineSignals(realTimeCodes),
    {
      refreshInterval: 10 * 60 * 1000,
      keepPreviousData: true,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      dedupingInterval: 60_000,
    },
  );
  const engineSignalsByCode = useMemo(
    () => buildStockCodeIndex(
      (engineSignalsData?.items ?? []).map((item) => [item.stock_code, item] as [string, EngineSignalItem]),
    ),
    [engineSignalsData],
  );

  // 记录上一次的判定结果，避免重复通知
  const prevVerdictRef = useRef<Record<string, CESVerdict>>({});
  // 记录已通知过的警报信息，防止在 WebSocket 频繁推送下重复弹窗 (key: code_alertType, value: timestamp)
  const notifiedAlertsRef = useRef<Record<string, number>>({});

  useEffect(() => {
    const now = Date.now();
    const NOTIFICATION_COOLDOWN = 10 * 60 * 1000; // 10 分钟冷却期，避免频繁轰炸

    const checkCooldownAndNotify = (key: string, type: 'entry' | 'profit' | 'loss' | 'crash' | 'surge' | 'plunge' | 'target', messageText: string, notifyFn: () => void) => {
      const lastNotified = notifiedAlertsRef.current[key] || 0;
      if (now - lastNotified > NOTIFICATION_COOLDOWN) {
        notifiedAlertsRef.current[key] = now;
        notifyFn();
        const code = key.split('_')[0];
        const stockItem = items.find((item) => item.stockCode === code);
        const name = stockItem ? (stockItem.stockName || code) : code;
        addAlertLog(code, name, type, messageText);
      }
    };

    // 0. 大盘指数专属大跌风控警报
    // 大盘复盘条目已从个股栏 items 中过滤掉（只保留主页页眉入口），
    // 因此不能放在下面的 items.forEach 里——否则这段判断永远是死代码。
    // 独立从行情 Map 读取 MARKET 快照：只要上游提供了大盘行情即触发。
    const marketQuote = lookupStockCode(quotesByCode, 'MARKET');
    if (marketQuote && marketQuote.price !== undefined && marketQuote.price > 0
      && marketQuote.changePct !== undefined && marketQuote.changePct <= -2.0) {
      checkCooldownAndNotify(`MARKET_crash_warn`, 'crash', `大盘大跌 ${marketQuote.changePct}%，系统风险上升`, () => {
        notification.warning({
          message: `🚨 大盘系统性暴跌警报`,
          alert: true,
          description: (
            <div className="space-y-1 mt-1 text-sm">
              <div className="font-bold text-foreground">{uiText('auto.components.1428')}</div>
              <div className="text-xs text-red-400 font-bold mt-1">
                {uiText('auto.components.1429')} {marketQuote.changePct}{uiText('auto.components.1430')}
              </div>
            </div>
          ),
          duration: 15,
          placement: 'topRight',
          className: 'backdrop-blur-md bg-background/85 border border-red-500/40 shadow-lg',
        });
      });
    }

    items.forEach((item) => {
      const code = item.stockCode;
      if (!code) return;

      const quote = lookupStockCode(quotesByCode, code);
      if (!quote || quote.price === undefined || quote.price <= 0) return;

      const lockedStock = lookupStockCode(lockedByCode, code);

      // 1. 计算个股的多维度 CES 信号（注入 MA5 策略 + 筹码分布，消除「无技术数据」/「筹码数据暂缺」）
      const ces = item.action ? calcCES({
        action: item.action,
        engineAction: lookupStockCode(engineSignalsByCode, code)?.action ?? undefined,
        reportTime: item.lastAnalysisTime ?? undefined,
        strategy: strategyByCode.get(code) ?? null,
        indicators: indicatorsByCode.get(code) ?? undefined,
        currentPrice: quote.price,
        changePct: quote.changePct,
        volumeRatio: quote.volumeRatio,
        chip: chipByCode.get(code),
        high: quote.high,
        low: quote.low,
        open: quote.open,
      }) : null;

      const currentVerdict = ces?.verdict ?? null;
      const prevVerdict = prevVerdictRef.current[code];

      // 2. 经典入场机会提醒（仅在有分析结论时触发）
      if (ces && currentVerdict === 'prime_entry' && prevVerdict !== 'prime_entry') {
        prevVerdictRef.current[code] = currentVerdict;
        checkCooldownAndNotify(`${code}_entry`, 'entry', `赶紧可入场: ${ces.signals.map(s => s.label).join(', ')}`, () => {
          notification.success({
            message: `🚀 发现个股最佳击球点，赶紧可入场`,
            alert: true,
            groupKey: 'entry',
            groupLabel: '🚀 入场机会',
            groupTitle: `${item.stockName} (${code})`,
            groupDetail: `${ces.signals.map((s) => s.label).join(' | ')} · ${quote.price}元${quote.changePct ? ` ${quote.changePct > 0 ? '+' : ''}${quote.changePct}%` : ''}`,
            description: (
              <div className="space-y-1 mt-1 text-sm">
                <div className="font-bold text-foreground">{item.stockName} ({code})</div>
                <div className="text-secondary-text">{uiText('auto.components.1431')}<span className="text-red-400 font-bold">{ces.signals.map(s => s.label).join(' | ')}</span></div>
                <div className="text-xs text-muted-text mt-1.5">{uiText('auto.components.1432')}{quote.price} {uiText('auto.components.1433')}{quote.changePct ? `${quote.changePct > 0 ? '+' : ''}${quote.changePct}%` : '—'}</div>
                <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{item.stockName}{uiText('auto.components.1403')}</div>
              </div>
            ),
            duration: 15,
            placement: 'topRight',
            className: 'backdrop-blur-md bg-background/80 border border-primary/20 shadow-lg cursor-pointer',
            onClick: () => onOpenStockConsole?.(code),
          });
        });
      }

      // 3. 持仓股止盈止损多维度提醒
      if (lockedStock && lockedStock.buy_price > 0) {
        const buyPrice = lockedStock.buy_price;
        const profitPct = ((quote.price - buyPrice) / buyPrice) * 100;

        // 止盈触发 (+8% 触发一级提醒，+15% 触发强力提醒)
        if (profitPct >= 15.0) {
          checkCooldownAndNotify(`${code}_profit_15`, 'profit', `浮盈已达 +${profitPct.toFixed(2)}%，赶紧可离场`, () => {
            notification.info({
              message: `💰 持仓股 [强力止盈] 赶紧可离场`,
              alert: true,
              groupKey: 'exit',
              groupLabel: '🚪 离场提醒',
              groupTitle: `${item.stockName} (${code})`,
              groupDetail: `止盈 +${profitPct.toFixed(2)}% · 现价 ${quote.price}元`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-foreground">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">{uiText('auto.components.1432')}<span className="text-red-400 font-bold">{quote.price}</span> {uiText('auto.components.1434')}{buyPrice} {uiText('auto.components.263')}</div>
                  <div className="text-xs text-red-400 font-bold mt-1">{uiText('auto.components.1435')}{profitPct.toFixed(2)}{uiText('auto.components.1436')}</div>
                  <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{item.stockName}{uiText('auto.components.1403')}</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-red-500/30 shadow-lg cursor-pointer',
              onClick: () => onOpenStockConsole?.(code),
            });
          });
        } else if (profitPct >= 8.0) {
          checkCooldownAndNotify(`${code}_profit_8`, 'profit', `浮盈已达 +${profitPct.toFixed(2)}%，触及第一止盈线，赶紧可离场`, () => {
            notification.info({
              message: `💰 持仓股 [触及止盈线] 赶紧可离场`,
              alert: true,
              groupKey: 'exit',
              groupLabel: '🚪 离场提醒',
              groupTitle: `${item.stockName} (${code})`,
              groupDetail: `止盈 +${profitPct.toFixed(2)}% · 现价 ${quote.price}元`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-foreground">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">{uiText('auto.components.1432')}<span className="text-red-400 font-medium">{quote.price}</span> {uiText('auto.components.1434')}{buyPrice} {uiText('auto.components.263')}</div>
                  <div className="text-xs text-red-400 font-semibold mt-1">{uiText('auto.components.1437')}{profitPct.toFixed(2)}{uiText('auto.components.1438')}</div>
                  <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{item.stockName}{uiText('auto.components.1403')}</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/80 border border-red-500/20 shadow-lg cursor-pointer',
              onClick: () => onOpenStockConsole?.(code),
            });
          });
        }

        // 止损触发 (-5% 触发一级止损预警，-8% 触发强制止损风控)
        if (profitPct <= -8.0) {
          checkCooldownAndNotify(`${code}_loss_8`, 'loss', `浮亏达 ${profitPct.toFixed(2)}%，触及铁律，赶紧可离场`, () => {
            notification.error({
              message: `⚠️ 持仓股 [铁律止损] 赶紧可离场`,
              alert: true,
              groupKey: 'exit',
              groupLabel: '🚪 离场提醒',
              groupTitle: `${item.stockName} (${code})`,
              groupDetail: `止损 ${profitPct.toFixed(2)}% · 现价 ${quote.price}元`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-foreground">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">{uiText('auto.components.1432')}<span className="text-emerald-400 font-bold">{quote.price}</span> {uiText('auto.components.1434')}{buyPrice} {uiText('auto.components.263')}</div>
                  <div className="text-xs text-emerald-400 font-bold mt-1">{uiText('auto.components.1439')} {profitPct.toFixed(2)}{uiText('auto.components.1440')}</div>
                  <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{item.stockName}{uiText('auto.components.1403')}</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-emerald-500/40 shadow-lg cursor-pointer',
              onClick: () => onOpenStockConsole?.(code),
            });
          });
        } else if (profitPct <= alertPrefs.stopLossPct) {
          checkCooldownAndNotify(`${code}_loss_5`, 'loss', `浮亏达到 ${profitPct.toFixed(2)}%，触及预警，赶紧可离场`, () => {
            notification.error({
              message: `⚠️ 持仓股 [触及止损预警] 控制风险`,
              alert: true,
              groupKey: 'exit',
              groupLabel: '🚪 离场提醒',
              groupTitle: `${item.stockName} (${code})`,
              groupDetail: `止损预警 ${profitPct.toFixed(2)}% · 止损位 ${(buyPrice * 0.92).toFixed(2)}元`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-foreground">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">{uiText('auto.components.1432')}<span className="text-emerald-400 font-semibold">{quote.price}</span> {uiText('auto.components.1434')}{buyPrice} {uiText('auto.components.1441')}{(buyPrice * 0.92).toFixed(2)} {uiText('auto.components.263')}</div>
                  <div className="text-xs text-emerald-400 font-medium mt-1">{uiText('auto.components.1442')} {profitPct.toFixed(2)}{uiText('auto.components.1443')}</div>
                  <div className="text-xs text-muted-text mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1444')}</div>
                  <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{item.stockName}{uiText('auto.components.1403')}</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/80 border border-emerald-500/20 shadow-lg cursor-pointer',
              onClick: () => onOpenStockConsole?.(code),
            });
          });
        }
      }

      // 3.5 持仓股放量异动预警（放量急拉/急杀，仅针对已标记买入的持仓）
      if (lockedStock) {
        const volRatio = quote.volumeRatio ?? 0;
        const chgPct = quote.changePct ?? 0;
        if (volRatio >= 3 && chgPct >= 3.0) {
          checkCooldownAndNotify(`${code}_surge`, 'surge', `持仓放量急拉 ${chgPct.toFixed(2)}%（量比 ${volRatio.toFixed(1)}），注意高抛做T或止盈`, () => {
            notification.warning({
              message: `📈 持仓股 [放量急拉] 做T窗口`,
              alert: true,
              groupKey: 'exit',
              groupLabel: '🚪 离场提醒',
              groupTitle: `${item.stockName} (${code})`,
              groupDetail: `放量急拉 +${chgPct.toFixed(2)}% · 量比${volRatio.toFixed(1)}`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-foreground">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">{uiText('auto.components.1432')}<span className="text-red-400 font-bold">{quote.price}</span> {uiText('auto.components.1445')}{chgPct.toFixed(2)}{uiText('auto.components.1446')} {volRatio.toFixed(1)}</div>
                  <div className="text-xs text-red-400 font-bold mt-1">{uiText('auto.components.1447')}</div>
                  <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{item.stockName}{uiText('auto.components.1403')}</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-amber-500/30 shadow-lg cursor-pointer',
              onClick: () => onOpenStockConsole?.(code),
            });
          });
        } else if (volRatio >= 3 && chgPct <= -3.0) {
          checkCooldownAndNotify(`${code}_plunge`, 'plunge', `持仓放量急杀 ${chgPct.toFixed(2)}%（量比 ${volRatio.toFixed(1)}），谨防破位，控制风险`, () => {
            notification.warning({
              message: `📉 持仓股 [放量急杀] 风险预警`,
              alert: true,
              groupKey: 'exit',
              groupLabel: '🚪 离场提醒',
              groupTitle: `${item.stockName} (${code})`,
              groupDetail: `放量急杀 ${chgPct.toFixed(2)}% · 量比${volRatio.toFixed(1)}`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-foreground">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">{uiText('auto.components.1432')}<span className="text-emerald-400 font-bold">{quote.price}</span> {uiText('auto.components.1448')} {chgPct.toFixed(2)}{uiText('auto.components.1446')} {volRatio.toFixed(1)}</div>
                  <div className="text-xs text-emerald-400 font-bold mt-1">{uiText('auto.components.1449')}</div>
                  <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{item.stockName}{uiText('auto.components.1403')}</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-emerald-500/30 shadow-lg cursor-pointer',
              onClick: () => onOpenStockConsole?.(code),
            });
          });
        }
      }

      // 4. 盘中闪崩预警 (日内跌幅过深变化， changePct <= -6.0%)
      if (quote.changePct !== undefined && quote.changePct <= -6.0) {
        checkCooldownAndNotify(`${code}_crash_warn`, 'crash', `日内大跌跌幅已达 ${quote.changePct}%，谨防闪崩破位，赶紧可离场`, () => {
          notification.warning({
            message: `⚡ 盘中闪崩异常警报，赶紧可离场`,
            alert: true,
            groupKey: 'exit',
            groupLabel: '🚪 离场提醒',
            groupTitle: `${item.stockName} (${code})`,
            groupDetail: `闪崩 ${quote.changePct}% · 快速破位风险`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-foreground">{item.stockName} ({code})</div>
                  <div className="text-xs text-emerald-400 font-bold mt-1">{uiText('auto.components.1450')} {quote.changePct}{uiText('auto.components.1451')}</div>
                  <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{item.stockName}{uiText('auto.components.1403')}</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/80 border border-warning/30 shadow-lg cursor-pointer',
              onClick: () => onOpenStockConsole?.(code),
            });
        });
      }
      
      // 4.5 目标价提醒（上穿/下穿，单次触发后自动移除）
      const targetAlerts = getStockPriceAlerts(code);
      if (targetAlerts.length > 0) {
        const prevPrice = prevPriceRef.current[code];
        if (prevPrice != null && prevPrice > 0) {
          for (const ta of targetAlerts) {
            const crossed =
              ta.direction === 'above'
                ? prevPrice < ta.targetPrice && quote.price >= ta.targetPrice
                : prevPrice > ta.targetPrice && quote.price <= ta.targetPrice;
            if (!crossed) continue;
            const dirStr = ta.direction === 'above' ? '上穿' : '下穿';
            removePriceAlert(ta.id);
            addAlertLog(code, item.stockName || code, 'target', `价格 ${quote.price.toFixed(2)} 已${dirStr}目标价 ${ta.targetPrice.toFixed(2)}`);
            notification.info({
              message: `🎯 目标价提醒：${item.stockName || code}`,
              alert: true,
              groupKey: 'target',
              groupLabel: '🎯 目标价提醒',
              groupTitle: `${item.stockName || code} (${code})`,
              groupDetail: `${dirStr}目标价 ${ta.targetPrice.toFixed(2)}元 · 现价 ${quote.price.toFixed(2)}元`,
              description: (
                <div className="space-y-1 mt-1 text-sm">
                  <div className="font-bold text-foreground">{item.stockName} ({code})</div>
                  <div className="text-secondary-text">{uiText('auto.components.1432')}<span className="text-red-400 font-bold">{quote.price.toFixed(2)}</span> {uiText('auto.components.1452')}{dirStr}{uiText('auto.components.1287')} <span className="font-mono font-bold">{ta.targetPrice.toFixed(2)}</span> {uiText('auto.components.263')}</div>
                  {ta.note ? <div className="text-xs text-muted-text">{uiText('auto.components.1453')}{ta.note}</div> : null}
                  <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{item.stockName}{uiText('auto.components.1403')}</div>
                </div>
              ),
              duration: 15,
              placement: 'topRight',
              className: 'backdrop-blur-md bg-background/85 border border-primary/30 shadow-lg cursor-pointer',
              onClick: () => onOpenStockConsole?.(code),
            });
            sendNotification(`🎯 目标价提醒 ${item.stockName || code}`, `现价 ${quote.price.toFixed(2)} 已${dirStr}目标价 ${ta.targetPrice.toFixed(2)}${ta.note ? `（${ta.note}）` : ''}`);
          }
        }
      }
      // 每轮行情都要刷新上一轮价格基准：只在「已有提醒」时更新会让新增提醒
      // 拿不到历史基准价，首次扫描直接把现价当「已穿越」误触发。
      prevPriceRef.current[code] = quote.price;

      // 更新 verdict 快照
      if (currentVerdict !== null) {
        prevVerdictRef.current[code] = currentVerdict;
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- onOpenStockConsole 为父级内联箭头函数，身份随父级渲染变化，监听会导致提醒扫描频繁重跑
  }, [quotesByCode, items, isMarketReview, lockedByCode, addAlertLog, alertPrefs.stopLossPct, engineSignalsByCode]);

  // 排序模式：预LC（默认）/ 预测涨幅 / 引擎评分 / 价值 / 最近分析 / 代码
  const [sortMode, setSortMode] = useState<StockBarSortMode>('lc');
  const [sortMenuOpen, setSortMenuOpen] = useState(false);
  const sortMenuRef = useRef<HTMLDivElement | null>(null);

  // 排序下拉：点击外部或 Esc 关闭，避免菜单常驻遮挡列表
  useEffect(() => {
    if (!sortMenuOpen) return undefined;
    const handlePointerDown = (event: MouseEvent) => {
      if (!sortMenuRef.current?.contains(event.target as Node)) setSortMenuOpen(false);
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setSortMenuOpen(false);
    };
    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [sortMenuOpen]);

  // 排序下拉随后挂进分类筛选的次级动作行（与「管理分类体系与规则」同一行），
  // 分类数据缺失时仍单独右对齐展示，不丢功能。
  const sortMenuNode = (
    <StockBarSortMenu
      menuRef={sortMenuRef}
      open={sortMenuOpen}
      onToggle={() => setSortMenuOpen((open) => !open)}
      sortMode={sortMode}
      onSelect={(mode) => {
        setSortMode(mode);
        setSortMenuOpen(false);
      }}
    />
  );

  // ── 个股价值时效评估数据源（先于排序，供价值视角排序使用） ──────
  // 只用个股栏代码（items.stockCode）作为 key，不混入推荐/扫描股，避免 SWR key 不稳定
  const allBarStockCodes = useMemo(
    // 排序 + 去重：顺序变化（点开的票被顶到最前）不应该让三个批量接口整批重取
    () => Array.from(new Set(items.map((i) => i.stockCode).filter((c) => c && !isMarketReview(c)))).sort(),
    [items, isMarketReview],
  );
  // 分批取数（视觉不变）：首屏只给前 12 只补评估/趋势/分红，
  // 其余每隔 2.5s 追加一批，把一次 50 只的并发拆成多批，显著降低首屏峰值。
  const [enrichLimit, setEnrichLimit] = useState(12);
  const barStockCodes = useMemo(
    () => allBarStockCodes.slice(0, enrichLimit),
    [allBarStockCodes, enrichLimit],
  );
  useEffect(() => {
    if (allBarStockCodes.length <= barStockCodes.length) return undefined;
    const timer = window.setTimeout(() => setEnrichLimit((n) => n + 12), 2500);
    return () => window.clearTimeout(timer);
  }, [allBarStockCodes.length, barStockCodes.length]);
  const assessmentCodesKey = barStockCodes.join(',');

  // 1. 时效价值评估
  const { data: assessmentData, mutate: mutateAssessments, isValidating: isAssessing } = useSWR(
    assessmentCodesKey ? `/api/v1/stocks/value-assessments?codes=${assessmentCodesKey}` : null,
    () => valueAssessmentApi.getValueAssessments(barStockCodes),
    {
      refreshInterval: 30_000,   // 30s 轮询，盘中保持评估数据新鲜
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 10_000,
    },
  );

  // 2. 未来 3 天上涨趋势与期望涨幅预测
  const { data: forecastData, mutate: mutateForecasts } = useSWR(
    assessmentCodesKey ? `/api/v1/stocks/trend-forecasts?codes=${assessmentCodesKey}` : null,
    () => stockForecastApi.getTrendForecasts(barStockCodes),
    {
      refreshInterval: 60_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 15_000,
    },
  );

  const forecastsByCode = useMemo(
    () => buildStockCodeIndex(
      (forecastData?.items || [])
        .filter((fc) => fc.stock_code)
        .map((fc) => [fc.stock_code, fc] as [string, TrendForecastItem]),
    ),
    [forecastData],
  );

  // 2.1 下一交易日固定预测四价：与「T+0 实时监控矩阵」「四价强弱榜」同源（评分快照只读）
  // 注意：这里的取数范围必须是「全部个股栏代码」而不是分批的 barStockCodes——
  // LC 默认排序要求每张卡都有预测四价，若只取前 12 只再慢慢追加，未覆盖的卡片
  // 会因缺预测被误判为 null 而沉底，导致「全部」页签的 LC 排名看起来是乱的。
  const allBarCodesKey = useMemo(() => allBarStockCodes.join(','), [allBarStockCodes]);
  const { data: fourPriceData } = useSWR(
    allBarCodesKey ? ['stock-bar-four-price', allBarCodesKey] : null,
    async () => {
      // 代码多时按 200 一组并发取，避免超长 URL；结果合并成一份 items 供 LC 排名使用
      const chunks: string[][] = [];
      for (let i = 0; i < allBarStockCodes.length; i += 200) {
        chunks.push(allBarStockCodes.slice(i, i + 200));
      }
      const results = await Promise.all(chunks.map((codes) => jiayiScoreApi.getStocks(codes)));
      return {
        items: Object.assign({}, ...results.map((r) => r.items)) as Record<string, JiayiScoreItem>,
        missing: results.flatMap((r) => r.missing),
        meta: results[0]?.meta ?? null,
      };
    },
    {
      refreshInterval: 10 * 60_000,
      keepPreviousData: true,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );

  const predictionsByCode = useMemo(() => {
    const entries: Array<[string, JiayiPrediction]> = [];
    Object.entries(fourPriceData?.items ?? {}).forEach(([key, value]) => {
      if (value?.prediction) entries.push([key, value.prediction]);
    });
    return buildStockCodeIndex(entries);
  }, [fourPriceData]);

  // ── 预测 OHLC 高低点（LH）分级预警 ──────────────────────────────────────
  // L = 预测最低价（下沿支撑），H = 预测最高价（上沿压力）。
  // 现价距 H/L ≤ 1.0% 记「接近」，≤ 0.3%（与后端 next_day_live_monitor 的
  // band_warn_pct 同口径）记「即将到达」；同一只票同一侧同一档 10 分钟内只提醒一次，
  // 避免 WebSocket 高频推送刷屏。
  //
  // 判定与卡片展示同源（predictionsByCode 即「下一交易日固定预测四价」）；
  // 预测目标日与行情所属交易日不一致时不做对照，避免拿隔日预测对今天的价格误报。
  useEffect(() => {
    const now = Date.now();
    const COOLDOWN = 10 * 60 * 1000;
    const LH_NEAR_PCT = 1.0;
    const LH_IMMINENT_PCT = 0.3;

    const sameTradingDay = (targetDate?: string | null, tradeDate?: string | null) => {
      // 缺任一日期不阻断：部分行情源不返回交易日，阻断会让预警整批失效
      if (!targetDate || !tradeDate) return true;
      return targetDate.slice(0, 10) === tradeDate.slice(0, 10);
    };

    const fire = (
      item: StockBarItemType,
      code: string,
      side: 'high' | 'low',
      level: 'near' | 'imminent',
      price: number,
      target: number,
      distancePct: number,
    ) => {
      const key = `${code}_lh_${side}_${level}`;
      if (now - (notifiedAlertsRef.current[key] || 0) <= COOLDOWN) return;
      notifiedAlertsRef.current[key] = now;

      const name = item.stockName || code;
      const sideLabel = side === 'high' ? '预测最高 H' : '预测最低 L';
      const levelLabel = level === 'near' ? '接近' : '即将到达';
      const sideHint = side === 'high' ? '上沿压力临近，注意冲高回落' : '下沿支撑临近，注意破位风险';
      const logMessage = `现价 ${price.toFixed(2)} ${levelLabel}${sideLabel} ${target.toFixed(2)}（差 ${distancePct.toFixed(2)}%），${sideHint}`;

      addAlertLog(code, name, level === 'near' ? 'lh_near' : 'lh_imminent', logMessage);

      const notify = level === 'near' ? notification.warning : notification.error;
      notify({
        message: `📐 ${name} [${levelLabel}LH${side === 'high' ? '上沿' : '下沿'}] ${sideHint}`,
        alert: true,
        groupKey: 'lh',
        groupLabel: '📐 预测四价 LH 预警',
        groupTitle: `${name} (${code})`,
        groupDetail: `现价 ${price.toFixed(2)} · ${sideLabel} ${target.toFixed(2)} · 距 ${distancePct.toFixed(2)}%`,
        description: (
          <div className="space-y-1 mt-1 text-sm">
            <div className="font-bold text-foreground">{name} ({code})</div>
            <div className="text-secondary-text">
              {uiText('auto.components.1432')}
              <span className={side === 'high' ? 'text-danger font-bold' : 'text-success font-bold'}>{price.toFixed(2)}</span>
              {' · '}{sideLabel} <span className="font-mono font-bold">{target.toFixed(2)}</span>
            </div>
            <div className={side === 'high' ? 'text-xs text-danger font-semibold mt-1' : 'text-xs text-success font-semibold mt-1'}>
              {levelLabel}LH{side === 'high' ? uiText('auto.components.2694') : uiText('auto.components.2695')} {uiText('auto.components.2696')} {distancePct.toFixed(2)}%，{sideHint}
            </div>
            <div className="text-labelToken text-primary mt-1 border-t border-border/30 pt-1">{uiText('auto.components.1402')}{name}{uiText('auto.components.1403')}</div>
          </div>
        ),
        duration: 15,
        placement: 'topRight',
        className: side === 'high'
          ? 'backdrop-blur-md bg-background/85 border border-amber-500/35 shadow-lg cursor-pointer'
          : 'backdrop-blur-md bg-background/85 border border-emerald-500/35 shadow-lg cursor-pointer',
        onClick: () => onOpenStockConsole?.(code),
      });
    };

    items.forEach((item) => {
      const code = item.stockCode;
      if (!code || isMarketReview(code)) return;

      const quote = lookupStockCode(quotesByCode, code);
      const price = quote?.price;
      const prediction = lookupStockCode(predictionsByCode, code);
      if (price == null || price <= 0 || !isUsablePrediction(prediction)) return;
      if (!sameTradingDay(prediction.targetDate, quote?.tradeDate)) return;

      const high = prediction.high as number;
      const low = prediction.low as number;
      if (high <= low) return;

      // 只有现价仍在 H 下方才谈「接近 / 即将到达」；已突破 H 不降级误报，交回原有突破提示
      const toHighPct = ((high - price) / high) * 100;
      if (toHighPct > 0) {
        if (toHighPct <= LH_IMMINENT_PCT) fire(item, code, 'high', 'imminent', price, high, toHighPct);
        else if (toHighPct <= LH_NEAR_PCT) fire(item, code, 'high', 'near', price, high, toHighPct);
      }

      // 同理，只有现价仍在 L 上方才谈「接近 / 即将到达」；已跌破 L 不降级误报
      const toLowPct = ((price - low) / low) * 100;
      if (toLowPct > 0) {
        if (toLowPct <= LH_IMMINENT_PCT) fire(item, code, 'low', 'imminent', price, low, toLowPct);
        else if (toLowPct <= LH_NEAR_PCT) fire(item, code, 'low', 'near', price, low, toLowPct);
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- onOpenStockConsole 为父级内联箭头函数，身份随父级渲染变化，纳入依赖会让预警扫描频繁重跑
  }, [items, quotesByCode, predictionsByCode, isMarketReview, addAlertLog]);

  // 3. 分红红利机会与权益获取条件
  const { data: dividendData, mutate: mutateDividends } = useSWR(
    assessmentCodesKey ? `/api/v1/stocks/dividend-opportunities?codes=${assessmentCodesKey}` : null,
    () => stockForecastApi.getDividendOpportunities(barStockCodes),
    {
      refreshInterval: 600_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 30_000,
    },
  );

  const dividendsByCode = useMemo(
    () => buildStockCodeIndex(
      (dividendData?.items || [])
        .filter((div) => div.stock_code)
        .map((div) => [div.stock_code, div] as [string, DividendOpportunityItem]),
    ),
    [dividendData],
  );

  const [refreshingAssessments, setRefreshingAssessments] = useState(false);
  const [assessProgress, setAssessProgress] = useState<{ done: number; total: number; stage?: string } | null>(null);

  // ── 一键启动智能个股评估（引擎提效与提质） ──────────────
  const handleRefreshAssessments = useCallback(async () => {
    if (refreshingAssessments) return;
    setRefreshingAssessments(true);
    setAssessProgress({ done: 0, total: Math.max(allBarStockCodes.length, 1), stage: '启动中' });
    try {
      // 启动统一高效评估流水线 + 价值评估刷新（手动触发要覆盖全量，不受分批取数限制）
      await Promise.allSettled([
        stockForecastApi.startEngineEvaluation(allBarStockCodes, true),
        valueAssessmentApi.refreshValueAssessments(allBarStockCodes, true),
      ]);

      const pollProgress = async (failureCount = 0): Promise<void> => {
        try {
          const [evalStatus, valProg] = await Promise.all([
            stockForecastApi.getEngineEvaluationStatus(),
            valueAssessmentApi.getAssessmentProgress(),
          ]);

          const isRunning = evalStatus.is_running || valProg.is_running;
          const done = evalStatus.progress.done ?? valProg.progress?.done ?? 0;
          const total = evalStatus.progress.total ?? valProg.progress?.total ?? Math.max(allBarStockCodes.length, 1);

          if (isRunning) {
            setAssessProgress({ done, total, stage: '评估计算中' });
            window.setTimeout(() => { void pollProgress(); }, 1200);
          } else {
            setAssessProgress(null);
            setRefreshingAssessments(false);
            const [latestAssess, latestForecast, latestDiv] = await Promise.all([
              mutateAssessments(),
              mutateForecasts(),
              mutateDividends(),
            ]);

            const totalCount = latestAssess?.items?.length ?? allBarStockCodes.length;
            const highValueCount = (latestAssess?.items || []).filter((i) => i.rating === 'high').length;
            const bullishCount = (latestForecast?.items || []).filter((f) => f.predicted_change_pct_3d > 0 && f.up_probability >= 58.0).length;
            const divCount = (latestDiv?.items || []).filter((d) => d.has_dividend_opportunity).length;

            notification.success({
              message: '⚡ 智能个股评估完成',
              description: `已完成 ${totalCount} 只股票深度测评：高价值 ${highValueCount} 只 · 3日看涨 ${bullishCount} 只 · 享红利 ${divCount} 只。`,
              placement: 'bottomRight',
              duration: 4.5,
            });
          }
        } catch {
          // 连续失败不再无限重试：否则状态接口长期不可用时，按钮永远 disabled、
          // 进度条一直转，用户既等不到结果也无法再次触发。
          if (failureCount >= 4) {
            setAssessProgress(null);
            setRefreshingAssessments(false);
            notification.error({
              message: '评估状态查询失败',
              description: '已停止等待。后台任务可能仍在运行，请稍后刷新页面查看评估结果。',
              placement: 'bottomRight',
              duration: 4,
            });
            return;
          }
          window.setTimeout(() => { void pollProgress(failureCount + 1); }, 2000);
        }
      };

      window.setTimeout(() => { void pollProgress(); }, 1000);
    } catch {
      setAssessProgress(null);
      setRefreshingAssessments(false);
      notification.error({
        message: '评估触发失败',
        description: '请检查网络或后端服务是否正常运行。',
        placement: 'bottomRight',
        duration: 3,
      });
    }
  }, [allBarStockCodes, mutateAssessments, mutateForecasts, mutateDividends, refreshingAssessments]);

  const assessmentsByCode = useMemo(
    () => buildStockCodeIndex(
      (assessmentData?.items || [])
        .filter((assessment) => assessment.code)
        .map((assessment) => [assessment.code, assessment] as [string, ValueAssessment]),
    ),
    [assessmentData],
  );

  // 游资席位、牛散与私募：复用全善庄缓存总览，按当前个股栏代码建立快速索引。
  const { data: youziOverview } = useSWR(
    assessmentCodesKey ? ['stockbar-youzi-holdings', assessmentCodesKey] : null,
    () => youziApi.overview(false),
    {
      refreshInterval: 10 * 60_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 60_000,
    },
  );
  const youziByCode = useMemo(
    () => buildStockCodeIndex(
      (youziOverview?.success ? youziOverview.items?.all || [] : [])
        .filter((signal) => signal.code)
        .map((signal) => [signal.code, signal] as [string, YouziOverviewItem]),
    ),
    [youziOverview],
  );
  const youziBarItems = useMemo(() => {
    const allowed = new Set(barStockCodes.map(stockCodeKey));
    return Array.from(youziByCode.values())
      .filter((signal) => allowed.has(stockCodeKey(signal.code)))
      .filter((signal) => signal.youziCount > 0 || signal.holdings.length > 0)
      .sort((a, b) => {
        const participantDelta = (b.youziCount + b.holdings.length) - (a.youziCount + a.holdings.length);
        return participantDelta || b.score - a.score;
      });
  }, [barStockCodes, youziByCode]);
  const youziItemByCode = useMemo(
    () => buildStockCodeIndex(items.map((item) => [item.stockCode, item] as [string, StockBarItemType])),
    [items],
  );

  // ── 全球资讯 → 个股影响信号（资讯面 × 外围姿态融合，10 分钟轮询） ────
  const {
    data: newsLinkData,
    mutate: mutateNewsLinks,
    isValidating: isNewsLoading,
  } = useSWR(
    '/api/v1/news-link/stocks',
    () => newsLinkApi.getLinkedStocks({ lookback_hours: 24, min_abs_impact: 5, limit: 30 }),
    {
      refreshInterval: 600_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 120_000,
    },
  );
  const newsStocks = useMemo<NewsLinkStock[]>(() => newsLinkData?.data?.stocks ?? [], [newsLinkData]);
  const newsMeta = newsLinkData?.data?.meta;


  const handlePin = useCallback((code: string) => {
    storeTogglePinStock(code);
  }, [storeTogglePinStock]);

  const sortedItems = useMemo(() => {
    return [...items].sort((a, b) => {
      const isAMarket = isMarketReview(a.stockCode);
      const isBMarket = isMarketReview(b.stockCode);
      // 大盘置顶
      if (isAMarket && !isBMarket) return -1;
      if (!isAMarket && isBMarket) return 1;
      if (isAMarket && isBMarket) return 0;

      // 自定义置顶
      const isAPinned = isPinnedStock(a.stockCode);
      const isBPinned = isPinnedStock(b.stockCode);
      if (isAPinned && !isBPinned) return -1;
      if (!isAPinned && isBPinned) return 1;

      // 0. LC 视角（默认）：严格按预测四价的预LC 降序，无预测的卡片一律沉底
      if (sortMode === 'lc') {
        const aLc = computeForecastLcPct(lookupStockCode(predictionsByCode, a.stockCode));
        const bLc = computeForecastLcPct(lookupStockCode(predictionsByCode, b.stockCode));
        if (aLc !== null && bLc === null) return -1;
        if (aLc === null && bLc !== null) return 1;
        if (aLc !== null && bLc !== null && aLc !== bLc) return bLc - aLc;
      }
      // 1. 引擎评分视角：引擎综合评分高者在前（≥62看多/≤38看空）
      else if (sortMode === 'engine') {
        const aEngine = lookupStockCode(engineSignalsByCode, a.stockCode)?.score ?? -1;
        const bEngine = lookupStockCode(engineSignalsByCode, b.stockCode)?.score ?? -1;
        if (aEngine !== bEngine) return bEngine - aEngine;
      }
      // 2. 预测涨幅视角：未来 3 天预测期望涨幅降序，再按上涨胜率
      //    刻意不再用当日实时涨幅兜底：行情刷新会让并列/无预测的卡片反复换位（抖动源）
      else if (sortMode === 'pct') {
        const aForecast = lookupStockCode(forecastsByCode, a.stockCode);
        const bForecast = lookupStockCode(forecastsByCode, b.stockCode);
        const aPred = aForecast?.available ? aForecast.predicted_change_pct_3d : -999;
        const bPred = bForecast?.available ? bForecast.predicted_change_pct_3d : -999;
        if (aPred !== bPred) return bPred - aPred;

        const aProb = aForecast?.available ? aForecast.up_probability : 0;
        const bProb = bForecast?.available ? bForecast.up_probability : 0;
        if (aProb !== bProb) return bProb - aProb;
      }
      // 3. 最近分析视角：按最近一次分析/报告生成时间倒序（不是浏览器本地浏览台账）
      else if (sortMode === 'recent') {
        const aTime = a.lastAnalysisTime ? Date.parse(a.lastAnalysisTime) : 0;
        const bTime = b.lastAnalysisTime ? Date.parse(b.lastAnalysisTime) : 0;
        if (aTime !== bTime) return bTime - aTime;
      }
      // 4. 代码视角：按代码升序
      else if (sortMode === 'code') {
        // 由下方统一代码兜底即可
      }
      // 5. 价值视角：时效价值分高者在前 + 红利机会标的适当优先
      else {
        const aScore = lookupStockCode(assessmentsByCode, a.stockCode)?.score ?? -1;
        const bScore = lookupStockCode(assessmentsByCode, b.stockCode)?.score ?? -1;
        const aDivBonus = lookupStockCode(dividendsByCode, a.stockCode)?.has_dividend_opportunity ? 6 : 0;
        const bDivBonus = lookupStockCode(dividendsByCode, b.stockCode)?.has_dividend_opportunity ? 6 : 0;
        const aTotal = aScore + aDivBonus;
        const bTotal = bScore + bDivBonus;
        if (aTotal !== bTotal) return bTotal - aTotal;
      }

      // 统一兜底：股票代码升序（确定性 tiebreak）。
      // 这里刻意不再用实时涨幅兜底——行情每几秒刷新一次，等值/缺失数据的卡片会被
      // 反复重排，是此前列表「跳来跳去」的根因。
      return compareStockCodeAsc(a, b);
    });
  }, [items, isMarketReview, assessmentsByCode, engineSignalsByCode, forecastsByCode, predictionsByCode, dividendsByCode, sortMode, isPinnedStock]);

  // ── 分类筛选与计数 ──
  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    items.forEach((item) => {
      if (isMarketReview(item.stockCode)) return;
      const cat = categoryTags[item.stockCode]?.category_code;
      if (cat) {
        counts[cat] = (counts[cat] || 0) + 1;
      }
    });
    return counts;
  }, [items, categoryTags, isMarketReview]);

  const categoryFilteredItems = useMemo(() => {
    if (selectedCategory === 'all') return sortedItems;
    return sortedItems.filter((item) => {
      if (isMarketReview(item.stockCode)) return true;
      const cat = categoryTags[item.stockCode]?.category_code;
      return cat === selectedCategory;
    });
  }, [sortedItems, selectedCategory, categoryTags, isMarketReview]);

  // ── 价值评估分组：按评级分组（高/中/低），未评估归入待评估分组 ──
  const tierSegments = useMemo(() => {
    const groups: Record<'high' | 'medium' | 'low', StockBarItemType[]> = { high: [], medium: [], low: [] };
    const pending: StockBarItemType[] = [];
    categoryFilteredItems.forEach((item) => {
      if (isMarketReview(item.stockCode)) return;
      const rating = lookupStockCode(assessmentsByCode, item.stockCode)?.rating;
      if (rating === 'high' || rating === 'medium' || rating === 'low') {
        groups[rating].push(item);
      } else {
        pending.push(item);
      }
    });
    return { groups, pending };
  }, [categoryFilteredItems, assessmentsByCode, isMarketReview]);

  // ── 选项卡：默认进入首个非空档位；显式点击后精确停留在所点档位 ──
  const [customQuery, setCustomQuery] = useState('市盈率(pe)大于0小于等于20,近1年的销售毛利率大于20%,近1年的每股现金流量净额大于0元,近1年的资产负债率小于等于70%,股息率(股票获利率)大于4%');
  const [activeTab, setActiveTab] = useState<StockBarTab>('all');
  const [tabChosen, setTabChosen] = useState(false);
  // 新增：预测盯盘快捷信号过滤器
  const [activeSignal, setActiveSignal] = useState<'buy' | 't0' | 'stop' | null>(null);

  const handleSelectCategory = useCallback((code: string) => {
    setSelectedCategory(code);
    setActiveTab('all');
    setTabChosen(true);
    setActiveSignal(null);
  }, []);

  // ── 添加股票：搜索并提交深度分析，完成后自动进入个股栏 ──────────
  const [addOpen, setAddOpen] = useState(false);
  const [addQuery, setAddQuery] = useState('');

  const handleAddStock = useCallback((code: string, name?: string, source?: 'manual' | 'autocomplete') => {
    const normalized = (code || '').trim().toUpperCase();
    if (!normalized) return;
    // 统一走权威等价比较：此前 replace(/[.SHZSZ]/g) 只删 . S H Z，
    // 920493.BJ → 920493BJ 与 920493 不相等，北交所会被判成「不在个股栏」重复提交
    const already = items.some((item) => item.stockCode && areStockCodesEquivalent(item.stockCode, normalized));
    if (already) {
      notification.info({
        message: '已在个股栏',
        description: `${name || normalized} 已在个股栏中，可直接点击查看。`,
        placement: 'topRight',
        duration: 3,
      });
    } else {
      onAddStock?.(normalized, name || undefined, source ?? 'manual');
      notification.success({
        message: '已提交深度分析',
        description: `${name || normalized} 分析完成后将自动进入个股栏并开始实时盯盘。`,
        placement: 'topRight',
        duration: 4,
      });
    }
    setAddQuery('');
    setAddOpen(false);
  }, [items, onAddStock]);

  // ── 预测盯盘摘要：买入时机 + 做T机会 + 触及止损 ─────────────────────────
  // 统一按下一交易日预测四价判定（与卡片展示的预测 OHLC 同源）；个股没有可用
  // 预测四价时回落到实时行情，避免盘前/盘后口径分叉或统计凭空清零。
  //
  // 每只票只判定一次（Map<记录 id, 结果>），各页签分组只做聚合。
  // 此前「全部 / 高 / 中 / 低 / 待评估 / 持仓 / 大佬」七个分组各自遍历并重算 CES，
  // 行情每次刷新都要把同一只票算多遍，是全栏最大的 CPU 热点。
  type WatchSignalFlags = { buy: boolean; t0: boolean; stop: boolean };
  const watchSignalsById = useMemo(() => {
    const map = new Map<number, WatchSignalFlags>();
    items.forEach((item) => {
      if (isMarketReview(item.stockCode)) return;
      const code = item.stockCode;
      const quote = lookupStockCode(quotesByCode, code);
      const prediction = lookupStockCode(predictionsByCode, code);
      const predictionQuote = buildPredictionQuote(quote, prediction);
      const signalQuote = predictionQuote ?? quote;
      if (!signalQuote || signalQuote.price == null || signalQuote.price <= 0) return;

      // 1. 买入时机（预测四价 + 技术数据 + 筹码分布）
      let buy = false;
      if (item.action) {
        const ces = calcCES({
          action: item.action,
          engineAction: lookupStockCode(engineSignalsByCode, code)?.action ?? undefined,
          reportTime: item.lastAnalysisTime ?? undefined,
          strategy: strategyByCode.get(code) ?? null,
          indicators: indicatorsByCode.get(code) ?? undefined,
          currentPrice: signalQuote.price,
          changePct: signalQuote.changePct,
          volumeRatio: signalQuote.volumeRatio,
          chip: chipByCode.get(code),
          high: signalQuote.high,
          low: signalQuote.low,
          open: signalQuote.open,
        });
        buy = !!ces && (ces.verdict === 'prime_entry' || ces.verdict === 'entry_ok');
      }

      // 2. 做T机会：与卡面「做T信号」同源（同一判定函数 + 同一展示门禁）
      const t0 = resolveT0Opportunity({ quote, prediction }).active;

      // 3. 触及止损：与卡面「止损位」同源（同一阈值 + 同一参考价口径）
      // 成本口径与「我的持仓」一致：优先统一快照持仓成本，lockedStocks 兜底。
      const held = lookupStockCode(holdingByCode, code);
      const locked = lookupStockCode(lockedByCode, code);
      const cost = held && held.avgCost > 0 ? held.avgCost : (locked?.buy_price ?? 0);
      const stop = cost > 0
        && resolveStopLoss({
          buyPrice: cost,
          quote,
          prediction,
          stopLossPct: alertPrefs.stopLossPct,
        }).triggered;

      map.set(item.id, { buy, t0, stop });
    });
    return map;
  }, [items, quotesByCode, predictionsByCode, isMarketReview, holdingByCode, lockedByCode, alertPrefs.stopLossPct, strategyByCode, chipByCode, indicatorsByCode, engineSignalsByCode]);

  const summarizeWatchSignals = useCallback((groupItems: StockBarItemType[]) => {
    const buyItems: StockBarItemType[] = [];
    const t0Items: StockBarItemType[] = [];
    const stopItems: StockBarItemType[] = [];
    groupItems.forEach((item) => {
      const flags = watchSignalsById.get(item.id);
      if (!flags) return;
      if (flags.buy) buyItems.push(item);
      if (flags.t0) t0Items.push(item);
      if (flags.stop) stopItems.push(item);
    });
    return {
      buyItems,
      t0Items,
      stopItems,
      buyWindows: buyItems.length,
      t0Signals: t0Items.length,
      stopWarnings: stopItems.length,
    };
  }, [watchSignalsById]);





  const lockedInfoOf = useCallback((code: string) => {
    const s = lookupStockCode(lockedByCode, code);
    const q = lookupStockCode(quotesByCode, code);
    if (!s || !s.buy_price || !q || q.price == null || q.price <= 0) return null;
    return {
      buyPrice: s.buy_price,
      volume: s.volume || 0,
      profitPct: ((q.price - s.buy_price) / s.buy_price) * 100,
      industry: s.industry,
    };
  }, [lockedByCode, quotesByCode]);

  const handleManageStock = useCallback((code: string) => {
    const ls = lookupStockCode(lockedByCode, code);
    if (ls) setLedgerTarget(ls);
  }, [lockedByCode]);

  /**
   * 「当前查看」在**列表里的那条记录**（乐观态优先）。
   *
   * 做成单一判定源：顶部固定卡（pinned slot）与列表里的箭头标记都用它，
   * 免得两处各写一份 `selectedRecordId === item.id || selectedStockCode === code`，
   * 乐观态一进场就一边标了、另一边没标。
   */
  const viewedBarItem = useMemo(() => {
    const pendingCode = (pendingStockCode || '').trim();
    const hasPending = pendingRecordId != null || pendingCode !== '';
    const code = (hasPending ? pendingCode : (selectedStockCode || '')).trim();
    const recordId = hasPending ? pendingRecordId : selectedRecordId;
    if (!code && recordId == null) return null;
    return (
      items.find(
        (it) =>
          (recordId != null && recordId === it.id)
          || (code !== '' && !!it.stockCode && areStockCodesEquivalent(it.stockCode, code)),
      ) ?? null
    );
  }, [items, selectedStockCode, selectedRecordId, pendingRecordId, pendingStockCode]);

  /**
   * 「当前查看 + 最近查看」队列（来自 store，最多 5 只，最新在前）。
   *
   * 2026-12-26 定稿：置顶区不再只是"一次性吸顶"——
   * - 第 1 只（正在看的）永远用完整卡片，点它直接回中控台（不重新拉报告）；
   * - 第 2~5 只收成一行标题 + 关闭按钮，点标题可再次打开该股；
   * - 超过 5 只由 store 自动挤掉最旧的一条；点 X 只移出队列，不影响中控台内容。
   */
  const consoleHistory = useStockPoolStore((s) => s.consoleHistory);
  const recordConsoleHistory = useStockPoolStore((s) => s.recordConsoleHistory);
  const removeConsoleHistory = useStockPoolStore((s) => s.removeConsoleHistory);
  const dismissedConsoleCode = useStockPoolStore((s) => s.dismissedConsoleCode);
  const dismissConsoleHistory = useStockPoolStore((s) => s.dismissConsoleHistory);
  const viewedCodeKey = viewedBarItem?.stockCode ? normalizeStockCode(viewedBarItem.stockCode).toUpperCase() : '';

  // 兜底补录：选中报告也可能来自旧入口（自动选中最新报告等），没经过 openConsoleForStock。
  useEffect(() => {
    if (!viewedBarItem || !viewedCodeKey) return;
    // 用户刚点 X 强关了这只票：保存报告还在屏上也不补录，等下次重新打开个股（openConsoleForStock 会清标记）
    if (dismissedConsoleCode === viewedCodeKey) return;
    const alreadyRecorded = consoleHistory.some((entry) => areStockCodesEquivalent(entry.code, viewedBarItem.stockCode));
    if (!alreadyRecorded) {
      recordConsoleHistory({ code: viewedBarItem.stockCode, name: viewedBarItem.stockName });
    }
  }, [consoleHistory, dismissedConsoleCode, recordConsoleHistory, viewedBarItem, viewedCodeKey]);

  const currentViewedEntry = viewedCodeKey
    ? consoleHistory.find((entry) => areStockCodesEquivalent(entry.code, viewedCodeKey))
    : undefined;
  const showPinnedViewed = Boolean(viewedBarItem && currentViewedEntry);
  const recentEntries = consoleHistory
    .filter((entry) => !(viewedBarItem && areStockCodesEquivalent(entry.code, viewedBarItem.stockCode)))
    .slice(0, 4);
  const pinnedNameOf = (entry: { code: string; name?: string }) =>
    items.find((it) => areStockCodesEquivalent(it.stockCode, entry.code))?.stockName || entry.name || entry.code;

  /**
   * 渲染一张个股卡。
   *
   * @param options.pinnedSlot `true` = 顶部固定卡那一份（**当前查看的唯一一份**：
   *                           用户 2026-10-16 定稿「从列表抽出、只在顶部显示」）。
   *                           它同时携带 `data-stock-bar-active` 与箭头，因为列表里已经没有副本。
   */
  const renderBarCard = useCallback((item: StockBarItemType, options?: { pinnedSlot?: boolean }) => {
    const code = item.stockCode || '';
    const isMarket = isMarketReview(code);
    const isSelected = viewedBarItem === item;
    const pinnedSlot = options?.pinnedSlot === true;

    return (
      <motion.div
        layout
        key={pinnedSlot ? `${code}-${item.id}-pinned` : `${code}-${item.id}`}
        // 正在查看的那张卡：带上标记（测试/可见行预热都按它找），箭头指向右侧中控台
        data-stock-bar-active={isSelected ? 'true' : undefined}
        data-stock-bar-pinned-slot={pinnedSlot ? 'true' : undefined}
        // 可见行预热：把"用户正在看的那几行"喂给行情预取（见 utils/quotePrefetch）
        data-stock-bar-code={code || undefined}
        className="group relative flex items-start gap-2"
      >
        {isSelected && (
          <Tooltip
            content={isMarket ? uiText('auto.components.2550') : `当前在右侧控制台查看：${item.stockName || code}`}
            side="right"
            className="pointer-events-none absolute -right-1.5 top-1/2 z-20 -translate-y-1/2"
          >
            <span
              data-testid="stock-bar-active-arrow"
              role="img"
              aria-label={uiText('auto.components.1454')}
              className="stock-bar-active-arrow inline-flex h-6 w-4 items-center justify-center rounded-r-md bg-primary text-primary-foreground ring-1 ring-primary/40"
            >
              <ChevronRight className="h-3.5 w-3.5" strokeWidth={3} />
            </span>
          </Tooltip>
        )}
        <StockBarItemComponent
          item={item}
          isViewing={isSelected}
          onClick={(recordId) => {
            // 置顶卡 = 「一键回到中控台」：只滚动定位，不重新拉取报告
            if (pinnedSlot && onReturnConsole) {
              onReturnConsole();
              return;
            }
            onItemClick(recordId);
          }}
          onDelete={onDeleteStock}
          onReanalyze={onReanalyzeStock}
          onLock={handleLockStock}
          isLocked={!!lookupStockCode(lockedByCode, code)}
          onPin={handlePin}
          isPinned={isPinnedStock(code)}
          lockedInfo={lockedInfoOf(code)}
          stopLossPct={alertPrefs.stopLossPct}
          onManage={handleManageStock}
          isDeleting={isDeleting}
          isMarketReview={isMarket}
          quote={lookupStockCode(quotesByCode, code)}
          isQuoteLoading={isQuotesLoading}
          assessment={lookupStockCode(assessmentsByCode, code) || null}
          engineSignal={lookupStockCode(engineSignalsByCode, code)}
          forecast={lookupStockCode(forecastsByCode, code) || null}
          prediction={lookupStockCode(predictionsByCode, code) ?? null}
          dividend={lookupStockCode(dividendsByCode, code) || null}
          strategy={strategyByCode.get(code) ?? null}
          chip={chipByCode.get(code)}
          indicators={indicatorsByCode.get(code) ?? null}
          categoryTag={categoryTags[code] || null}
          youziSignal={lookupStockCode(youziByCode, code) || null}
          onImportPoolNewer={onImportPoolNewer}
          taskProgress={lookupStockCode(taskProgressByCode, code) ?? null}
          categories={categories}
          onCategoryChanged={(newTag) => {
            setCategoryTags((prev) => ({ ...prev, [newTag.stock_code]: newTag }));
            fetchCategoryData();
          }}
        />
      </motion.div>
    );
  }, [
    viewedBarItem,
    onDeleteStock,
    isDeleting,
    onItemClick,
    onReturnConsole,
    onReanalyzeStock,
    quotesByCode,
    lockedByCode,
    isQuotesLoading,
    assessmentsByCode,
    forecastsByCode,
    predictionsByCode,
    dividendsByCode,
    isMarketReview,
    lockedInfoOf,
    engineSignalsByCode,
    handleLockStock,
    handleManageStock,
    handlePin,
    isPinnedStock,
    alertPrefs.stopLossPct,
    strategyByCode,
    chipByCode,
    indicatorsByCode,
    categoryTags,
    youziByCode,
    onImportPoolNewer,
    taskProgressByCode,
    categories,
    fetchCategoryData,
  ]);

  /**
   * 列表里的一张卡：`renderBarCard` 的单参包装。
   *
   * 包装这一层的唯一理由是 `.map(renderBarItem)` —— 直接传 `renderBarCard` 会把
   * 数组下标当成 `options` 传进去。
   */
  const renderBarItem = useCallback(
    (item: StockBarItemType) => renderBarCard(item),
    [renderBarCard],
  );

  // ── 持仓特别关注：总览（只数 / 浮动盈亏合计） ──────────────────────
  // 口径与「我的持仓」一致：portfolio 真实持仓 ∪ lockedStocks ∪ 模拟，
  // 不再只读 lockedStocks，避免「新增持仓」记入 portfolio 的票在个股栏消失。
  const holdingItems = useMemo(() => {
    const list: { code: string; name: string; buyPrice: number; volume: number; profitPct: number; pnlValue: number }[] = [];
    holdingByCode.forEach((h, code) => {
      if (!(h.avgCost > 0) || !(h.quantity > 0)) return;
      const price = h.price > 0 ? h.price : (lookupStockCode(quotesByCode, code)?.price ?? 0);
      if (!(price > 0)) return;
      const profitPct = ((price - h.avgCost) / h.avgCost) * 100;
      list.push({
        code,
        name: h.name || code,
        buyPrice: h.avgCost,
        volume: h.quantity,
        profitPct,
        pnlValue: (price - h.avgCost) * h.quantity,
      });
    });
    // 持仓视角：按浮盈亏降序排列（仅作展示顺序，不代表价值评级）
    return list.sort((a, b) => b.profitPct - a.profitPct);
  }, [holdingByCode, quotesByCode]);

  const totalPnlValue = holdingItems.reduce((sum, h) => sum + h.pnlValue, 0);
  const totalCost = holdingItems.reduce((sum, h) => sum + h.buyPrice * h.volume, 0);
  const totalPnlPct = totalCost > 0 ? (totalPnlValue / totalCost) * 100 : 0;

  // ── 持仓选项卡：个股栏中属于持仓的股票（按浮盈亏降序，持仓视角） ──
  // 与「我的持仓」同一份快照：标记买入、新增持仓（portfolio）、模拟持仓都能出现在 tab 里。
  const holdingBarItems = useMemo(() => {
    const profitOf = (code: string) => {
      const h = lookupStockCode(holdingByCode, code);
      if (!h || !(h.avgCost > 0)) return -Infinity;
      const price = h.price > 0 ? h.price : (lookupStockCode(quotesByCode, code)?.price ?? 0);
      if (!(price > 0)) return -Infinity;
      return ((price - h.avgCost) / h.avgCost) * 100;
    };
    return sortedItems
      .filter((item) => !!lookupStockCode(holdingByCode, item.stockCode))
      .sort((a, b) => profitOf(b.stockCode) - profitOf(a.stockCode));
  }, [sortedItems, holdingByCode, quotesByCode]);

  const categoryFilteredHoldingBarItems = useMemo(() => {
    if (selectedCategory === 'all') return holdingBarItems;
    return holdingBarItems.filter(
      (item) => categoryTags[item.stockCode]?.category_code === selectedCategory,
    );
  }, [holdingBarItems, selectedCategory, categoryTags]);

  // ── 分组预测信号摘要：各 TAB 内的买入/做T/止损预警数（口径与顶部摘要一致） ──
  // 分组只做聚合，不再逐组重算 CES（判定结果已在 watchSignalsById 里算过一次）。
  const groupSignalSummary = useMemo(() => {
    const nonMarket = sortedItems.filter(i => !isMarketReview(i.stockCode));
    return {
      all: summarizeWatchSignals(nonMarket),
      high: summarizeWatchSignals(tierSegments.groups.high),
      medium: summarizeWatchSignals(tierSegments.groups.medium),
      low: summarizeWatchSignals(tierSegments.groups.low),
      pending: summarizeWatchSignals(tierSegments.pending),
      // 「持仓」页签同样受分类筛选约束：数字、预警列表与卡片列表必须是同一批票
      holdings: summarizeWatchSignals(categoryFilteredHoldingBarItems),
      people: summarizeWatchSignals(youziBarItems.map((signal) => lookupStockCode(youziItemByCode, signal.code)).filter(Boolean) as StockBarItemType[]),
    };
  }, [sortedItems, tierSegments, categoryFilteredHoldingBarItems, youziBarItems, youziItemByCode, isMarketReview, summarizeWatchSignals]);

  // 顶部「预测盯盘」筛选器与「全部」页签摘要同源：同一份判定结果，不重复计算
  const liveWatchSummary = groupSignalSummary.all;

  // ── 选项卡数量与生效页（当前页为空时回落到第一个非空选项卡） ──
  const tabCounts: Record<StockBarTab, number> = {
    all: categoryFilteredItems.filter(item => !isMarketReview(item.stockCode)).length,
    today: todayRecommendStocks.length,
      custom_screen: customScreenStocks.length,
    // 与底部「持仓盯盘 X 只」、右侧「我的持仓」完全同源：用统一快照派生的
    // holdingItems，而非受个股栏 sortedItems 载体限制的 categoryFilteredHoldingBarItems。
    // 否则通过「新增持仓」记入 portfolio、但尚未加入个股栏的真实持仓会让角标恒为 0。
    holdings: holdingItems.length,
    people: youziBarItems.length,
    high: tierSegments.groups.high.length,
    medium: tierSegments.groups.medium.length,
    low: tierSegments.groups.low.length,
    pending: tierSegments.pending.length,
    news: newsStocks.length,
  };
  // 当前展示选项卡：未显式选择时按「价值优先」回退——高价值 → 中等 → 低 → 待评估 → 持仓，
  // 保证新加入的股票（未评估）默认可见，同时避免「有持仓就默认持仓页」的误导；
  // 用户显式点击后精确展示所点档位，空档位显示空态文案而非静默跳走
  const firstNonEmptyTab: StockBarTab = FALLBACK_TAB_ORDER.find((k) => tabCounts[k] > 0) ?? 'all';
  const effectiveTab: StockBarTab = tabChosen ? activeTab : firstNonEmptyTab;

  // ── 「当前查看」的唯一来源 ─────────────────────────────────────────────────
  // 优先 selectedReport（→ selectedStockCode / selectedRecordId），报告还没回来时用乐观态
  // （pending*）。个股栏点击、T+0 矩阵、今日推荐、通知直达……入口不同但都落到同一只票。
  //
  // **个股栏自己不滚动、也不换页签**（用户 2026-10-16：个股栏不要滚动，只把卡片吸顶）：
  // 当前查看的那张卡固定在个股栏顶部（pinned slot，见下面的渲染），列表只在用户手动滚时才动。
  const rootRef = useRef<HTMLElement | null>(null);
  const scrollViewportRef = useRef<HTMLDivElement | null>(null);

  /**
   * 列表里要渲染的条目 = 原列表**去掉已置顶到顶部固定卡的那一条**。
   *
   * 2026-12-26 起「当前查看」一律置顶（不再区分是否从个股栏自己点进去）：
   * 同一只票不再出现两份卡；用户点 X 关掉置顶卡后，该票回到列表原位并保留箭头标记，
   * 列表顺序与滚动位置一律不动。
   * 组容器的 `length > 0` 判断与「空态」判断都必须用这里的数组，
   * 否则会留下"有标题没内容"的空组（例如某档只有这一只票时）。
   */
  const listViews = useMemo(() => {
    const hoisted = showPinnedViewed ? viewedBarItem : null;
    const dropViewed = (list: StockBarItemType[]) =>
      hoisted ? list.filter((it) => it !== hoisted) : list;
    const nonMarket = categoryFilteredItems.filter((i) => !isMarketReview(i.stockCode));
    const people = youziBarItems
      .map((signal) => lookupStockCode(youziItemByCode, signal.code))
      .filter((it): it is StockBarItemType => Boolean(it));
    return {
      all: dropViewed(nonMarket),
      holdingsTab: dropViewed(categoryFilteredHoldingBarItems),
      // 持仓面板与页签列表用同一批票：选中分类后不再出现「页签只数当前分类、
      // 面板却把全部分类的持仓卡都列出来」的不一致
      holdingsPanel: dropViewed(categoryFilteredHoldingBarItems),
      high: dropViewed(tierSegments.groups.high),
      medium: dropViewed(tierSegments.groups.medium),
      low: dropViewed(tierSegments.groups.low),
      pending: dropViewed(tierSegments.pending),
      people: dropViewed(people),
    };
  }, [
    showPinnedViewed,
    viewedBarItem,
    categoryFilteredItems,
    categoryFilteredHoldingBarItems,
    tierSegments,
    youziBarItems,
    youziItemByCode,
    isMarketReview,
  ]);

  /**
   * 「自选列表可见行」预热（2026-10-16 用户要求）：
   * 把个股栏里**真正进入视口**的那几张卡喂给 `prefetchQuotes`——列表行本身由批量行情
   * 轮询保持着热，但「不在批量集合里」的行（如资讯信号那张卡里的票）以及轮询暂停
   * （页面隐藏）时，池内该票的行情就会过期；按可见行预热正好补这两处，
   * 顺带把它们写回公共池给下一位访客用。
   *
   * 成本由 quotePrefetch 自己兜住：同码 30s 一次 + 在途去重 + 调用 silent + 失败静默。
   */
  useEffect(() => {
    const host = scrollViewportRef.current;
    if (!host || typeof IntersectionObserver === 'undefined') return;
    // 一帧内合并：首屏一次性挂上十几张卡，只发一次批量预热请求
    const pending = new Set<string>();
    let frame = 0;
    const flush = () => {
      frame = 0;
      const codes = Array.from(pending);
      pending.clear();
      if (codes.length > 0) prefetchQuotes(codes);
    };
    const observer = new IntersectionObserver(
      (entries) => {
        let added = false;
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const code = (entry.target as HTMLElement).dataset.stockBarCode;
          if (code) {
            pending.add(code);
            added = true;
          }
        }
        if (added && !frame) frame = window.requestAnimationFrame(flush);
      },
      { root: host, threshold: 0.01 },
    );
    // 卡片会随页签/筛选/数据刷新重建：DOM 一变就重新挂观察（对同一节点重复 observe 是幂等的）
    const observeCards = () => {
      host.querySelectorAll('[data-stock-bar-code]').forEach((el) => observer.observe(el));
    };
    observeCards();
    const mutations = typeof MutationObserver === 'undefined' ? null : new MutationObserver(observeCards);
    mutations?.observe(host, { childList: true, subtree: true });
    return () => {
      if (frame) window.cancelAnimationFrame(frame);
      mutations?.disconnect();
      observer.disconnect();
    };
  }, []);

  // 资讯信号卡片点击：直达个股控制台详情（未分析则自动触发深度分析后定位控制台页眉）
  const handleNewsSelect = useCallback((code: string) => {
    if (onOpenStockConsole) {
      onOpenStockConsole(code);
      return;
    }
    const item = items.find((it) => it.stockCode && areStockCodesEquivalent(it.stockCode, code));
    if (item) onItemClick(item.id);
  }, [items, onItemClick, onOpenStockConsole]);

  // 今日推荐点击：已在个股栏则打开报告，否则提交深度分析进入个股栏
  const handleRecommendSelect = useCallback((code: string) => {
    const item = items.find((it) => it.stockCode && areStockCodesEquivalent(it.stockCode, code));
    if (item) {
      onItemClick(item.id);
      return;
    }
    const stock = todayRecommendStocks.find((s) => s.code === code);
    onAddStock?.(code, stock?.name || undefined, 'manual');
  }, [items, onItemClick, onAddStock, todayRecommendStocks]);

  return (
    <aside ref={rootRef} className={`glass-card stock-bar-flush overflow-hidden flex flex-col transform-gpu ${className}`}>
      {/* 「当前查看 + 最近查看」置顶区：钉在个股栏顶部、**不在滚动区里**（用户 2026-10-16 要求：
          个股栏不要滚动，只把卡片吸顶）。2026-12-26 起最新一只始终用完整卡片显示，
          点卡片 = 一键回到中控台；第 2~5 只收成一行标题 + 关闭，点标题打开该股，
          点 X 只把它移出队列（不影响当前中控台内容）。 */}
      {showPinnedViewed || recentEntries.length > 0 ? (
        <div
          data-testid="stock-bar-pinned-slot"
          className="shrink-0 border-b border-border/40 px-0 pb-2 pt-3"
        >
          {showPinnedViewed && viewedBarItem ? (
            <>
              <div className="mb-1.5 flex items-center gap-1.5 text-caption font-bold uppercase tracking-wider text-secondary-text select-none">
                <span className="h-1.5 w-1.5 rounded-full bg-primary" aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate">{uiText('auto.components.1455')}</span>
                <button
                  type="button"
                  data-testid="stock-bar-pinned-dismiss"
                  aria-label={`关闭当前查看 ${viewedBarItem.stockName || viewedBarItem.stockCode || ''}`.trim()}
                  data-tooltip="关闭当前查看（不影响右侧中控台）"
                  onClick={(event) => {
                    event.stopPropagation();
                    dismissConsoleHistory(viewedBarItem.stockCode || '');
                  }}
                  className="flex h-5 w-5 shrink-0 items-center justify-center rounded text-muted-text transition-colors hover:bg-danger/10 hover:text-danger"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </div>
              <div className="stock-bar-pinned-card p-0.5">
                {renderBarCard(viewedBarItem, { pinnedSlot: true })}
              </div>
            </>
          ) : null}

          {recentEntries.length > 0 ? (
            <div
              data-testid="stock-bar-recent-list"
              className={`flex flex-col gap-1 ${showPinnedViewed ? 'mt-2' : ''}`}
            >
              <div className="flex items-center gap-1.5 text-microToken font-semibold uppercase tracking-wider text-muted-text select-none">
                <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                最近查看
              </div>
              {recentEntries.map((entry) => {
                const entryName = pinnedNameOf(entry);
                const matchedItem = items.find((it) => areStockCodesEquivalent(it.stockCode, entry.code));
                return (
                  <div
                    key={normalizeStockCode(entry.code).toUpperCase()}
                    data-testid={`stock-bar-recent-${entry.code}`}
                    className="flex items-center gap-1 rounded-md border border-border/40 bg-background/35 pl-2 pr-1 py-1"
                  >
                    <button
                      type="button"
                      data-testid={`stock-bar-recent-open-${entry.code}`}
                      data-tooltip={`打开 ${entryName} 中控台`}
                      onClick={() => {
                        if (onSelectRecentStock) {
                          onSelectRecentStock(entry.code, entryName);
                        } else if (matchedItem) {
                          onItemClick(matchedItem.id);
                        }
                      }}
                      className="flex min-w-0 flex-1 items-center gap-1.5 text-left text-caption text-foreground transition-colors hover:text-primary"
                    >
                      <span className="min-w-0 flex-1 truncate font-medium">{entryName}</span>
                      <span className="shrink-0 font-mono text-microToken text-muted-text">{entry.code}</span>
                    </button>
                    <button
                      type="button"
                      data-testid={`stock-bar-recent-dismiss-${entry.code}`}
                      aria-label={`关闭最近查看 ${entryName}`}
                      data-tooltip="移出最近查看"
                      onClick={(event) => {
                        event.stopPropagation();
                        removeConsoleHistory(entry.code);
                      }}
                      className="flex h-5 w-5 shrink-0 items-center justify-center rounded text-muted-text transition-colors hover:bg-danger/10 hover:text-danger"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </div>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : null}
      <ScrollArea
        viewportClassName="px-0 py-3"
        testId="home-stock-bar-scroll"
        viewportRef={scrollViewportRef}
        scrollRoot
      >
        {/* 个股栏标题栏：标题 + 添加股票 + 状态提示 */}
        <div className="mb-3 flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 text-labelToken font-bold text-secondary-text uppercase tracking-wider select-none">
            <svg className="h-3.5 w-3.5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
            </svg>
            {t('stockBar.title')}
          </span>
          <button
            type="button"
            onClick={() => setAddOpen((v) => !v)}
            aria-expanded={addOpen}
            className={`flex items-center gap-1 rounded-md px-1.5 py-1 text-caption font-medium transition-colors ${
              addOpen ? 'bg-primary/15 text-primary' : 'text-muted-text hover:bg-primary/10 hover:text-primary'
            }`}
          >
            <svg className="h-3 w-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
            </svg>
            {addOpen ? uiText('auto.components.102') : uiText('auto.components.106')}
          </button>
        </div>

        {/* 添加股票搜索（提交深度分析任务，完成后自动进入个股栏） */}
        {addOpen && (
          <div className="mb-3 rounded-xl border border-primary/20 bg-primary/5 p-2">
            <StockAutocomplete
              value={addQuery}
              onChange={setAddQuery}
              onSubmit={handleAddStock}
              placeholder={uiText('auto.components.1456')}
              className="!h-9 !px-2.5 !text-xs"
            />
            <div className="mt-1.5 px-0.5 text-microToken leading-snug text-muted-text">
              {uiText('auto.components.1457')}
            </div>
          </div>
        )}

        {isLoading && items.length === 0 ? (
          <DashboardStateBlock
            loading
            compact
            title={t('stockBar.loading')}
          />
        ) : items.length === 0 ? (
          <StockBarEmptyGuide onStartAdd={() => setAddOpen(true)} addOpen={addOpen} />
        ) : (
          <LayoutGroup>
            <div className="space-y-1.5">
              {/* 智能评估：单行状态 + 动作（原渐变卡精简为细条，省下的纵向空间全部让给列表） */}
              <div className="rounded-lg border border-primary/20 bg-primary/[0.05] px-2 py-1.5">
                <div className="flex items-center gap-1.5">
                  <Zap className="h-3.5 w-3.5 shrink-0 text-primary" />
                  <span className="flex min-w-0 flex-1 items-center gap-1 truncate text-caption font-medium text-muted-text">
                    {refreshingAssessments && (
                      <span className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-primary animate-ping" />
                    )}
                    <span className="truncate">
                      {assessProgress
                        ? `${assessProgress.stage || uiText('auto.components.1458')} ${assessProgress.done}/${assessProgress.total}`
                        : assessmentData?.last_updated_at
                          ? `智能评估 · 已更新 ${formatAssessmentTime(assessmentData.last_updated_at)}${assessmentData.session ? ` (${assessmentData.session === 'open' ? uiText('auto.components.1459') : uiText('auto.components.254')})` : ''}`
                          : uiText('auto.components.1460')}
                    </span>
                  </span>
                  <button
                    type="button"
                    onClick={handleRefreshAssessments}
                    disabled={refreshingAssessments || isAssessing}
                    aria-label={uiText('auto.components.1461')}
                    className="flex shrink-0 items-center gap-1 rounded-md bg-primary/15 px-2 py-0.5 text-caption font-bold text-primary ring-1 ring-primary/25 transition-colors hover:bg-primary/25 disabled:opacity-50"
                  >
                    <RefreshCw className={`h-3 w-3 ${refreshingAssessments ? 'animate-spin' : ''}`} />
                    {refreshingAssessments ? uiText('auto.components.1462') : uiText('auto.components.1463')}
                  </button>
                </div>
                {assessProgress && (
                  <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-primary/15">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-primary/80 to-primary transition-all duration-300"
                      style={{ width: `${assessProgress.total > 0 ? (assessProgress.done / assessProgress.total) * 100 : 0}%` }}
                    />
                  </div>
                )}
              </div>

              {/* 视图卡：页签（5 列 × 2 行）+ 排序合并为一张卡，去掉独立的「排序」浮条 */}
              <div className="rounded-xl border border-border/40 bg-surface/25 px-1.5 pb-1.5 pt-2">
                <div
                  role="tablist"
                  aria-label={uiText('auto.components.1464')}
                  data-testid="stock-bar-tabs"
                  className="grid grid-cols-5 gap-x-1 gap-y-2"
                >
                  {STOCK_BAR_TABS.map((tab) => {
                    const active = effectiveTab === tab.key;
                    const count = tabCounts[tab.key];
                    return (
                      <button
                        key={tab.key}
                        type="button"
                        role="tab"
                        id={`stock-bar-tab-${tab.key}`}
                        aria-selected={active}
                        aria-controls={`stock-bar-panel-${tab.key}`}
                        onClick={() => {
                          setActiveTab(tab.key);
                          setTabChosen(true);
                        }}
                        className="group relative flex flex-col items-center justify-center gap-1 focus:outline-none cursor-pointer select-none"
                      >
                        {/* 图标容器 */}
                        <div
                          className={`relative flex h-8 w-8 items-center justify-center rounded-lg transition-all duration-200 ${
                            active
                              ? 'bg-primary/15 text-primary shadow-xs ring-1 ring-primary/30 scale-105'
                              : 'bg-surface/60 text-muted-text hover:bg-surface hover:text-foreground ring-1 ring-border/50 hover:ring-border hover:shadow-xs'
                          }`}
                        >
                          <tab.Icon className={`h-4 w-4 transition-transform ${active ? 'scale-105' : 'group-hover:scale-105'}`} />

                          {/* 数量角标 (类似 iOS 通知角标) */}
                          {count > 0 && (
                            <div className={`absolute -right-1.5 -top-1.5 flex h-3.5 min-w-3.5 items-center justify-center rounded-full px-1 text-nanoToken font-bold tracking-tighter text-white shadow-xs ring-1.5 ring-background transition-transform ${active ? 'scale-105' : ''}`}
                                 style={{ backgroundColor: active ? 'hsl(var(--primary))' : 'hsl(var(--danger))' }}>
                              {count > 99 ? '99+' : count}
                            </div>
                          )}
                        </div>
                        {/* 文字标签 */}
                        <span className={`text-microToken font-medium leading-tight whitespace-nowrap text-center transition-colors ${active ? 'text-primary font-semibold' : 'text-muted-text group-hover:text-foreground'}`}>
                          {tab.label}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* 筛选卡：预测盯盘快捷信号 + 股票类别合并为一张卡（原先两个相邻浮块各自带边框） */}
              <div className="rounded-xl border border-primary/15 bg-primary/[0.03] p-2">
                <StockBarLiveFilters
                  activeSignal={activeSignal}
                  setActiveSignal={setActiveSignal}
                  liveWatchSummary={liveWatchSummary}
                  renderBarItem={renderBarItem}
                  bare
                />
                {Array.isArray(categories) && categories.length > 0 ? (
                  <div className="mt-1 border-t border-border/20 px-0.5 pt-1">
                    <StockCategoryFilter
                      categories={categories}
                      selectedCategory={selectedCategory}
                      onSelectCategory={handleSelectCategory}
                      categoryCounts={categoryCounts}
                      totalCount={items.filter((it) => !isMarketReview(it.stockCode)).length}
                      insights={categoryInsights}
                      marketAvgChangePct={marketAvgChangePct}
                      onOpenManager={() => setIsCategoryManagerOpen(true)}
                      trailing={sortMenuNode}
                    />
                  </div>
                ) : (
                  <div className="mt-1 flex items-center justify-end border-t border-border/20 px-0.5 pt-1">
                    {sortMenuNode}
                  </div>
                )}
              </div>

              {/* 内容区 */}
              <div>
                  {/* 全部个股选项卡 — 按分组渲染 + 顶部信号摘要 */}
                  {effectiveTab === 'all' && (
                    <div role="tabpanel" id="stock-bar-panel-all" aria-labelledby="stock-bar-tab-all" className="space-y-3">
                      {/* 预测信号摘要条 */}
                      {(groupSignalSummary.all.buyWindows > 0 || groupSignalSummary.all.t0Signals > 0 || groupSignalSummary.all.stopWarnings > 0) && (
                        <div className="flex flex-wrap items-center gap-2.5 rounded-lg border border-primary/20 bg-primary/[0.04] px-2.5 py-1.5 text-caption leading-none">
                          {groupSignalSummary.all.buyWindows > 0 && (
                            <span className="flex items-center gap-1 font-bold text-danger"><span className="h-1.5 w-1.5 rounded-full bg-danger animate-pulse" />⚡ {groupSignalSummary.all.buyWindows} {uiText('auto.components.1467')}</span>
                          )}
                          {groupSignalSummary.all.t0Signals > 0 && (
                            <span className="flex items-center gap-1 font-bold text-amber-400"><span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" />🔄 {groupSignalSummary.all.t0Signals} {uiText('auto.components.1468')}</span>
                          )}
                          {groupSignalSummary.all.stopWarnings > 0 && (
                            <span className="flex items-center gap-1 font-bold text-success">⚠ {groupSignalSummary.all.stopWarnings} {uiText('auto.components.1469')}</span>
                          )}
                        </div>
                      )}
                      {sortMode === 'pct' ? (
                        /* 未来3天涨幅预测视图 */
                        <>
                          <div className="flex items-center justify-between px-1 text-caption font-bold text-sky-400">
                            <span className="flex items-center gap-1.5">
                              <span className="h-1.5 w-1.5 rounded-full bg-sky-400" />{uiText('auto.components.1470')}
                            </span>
                            {forecastsByCode.size === 0 && (
                              <span className="font-normal text-muted-text/60">{uiText('auto.components.1471')}</span>
                            )}
                          </div>
                          {listViews.all.map(renderBarItem)}
                        </>
                      ) : sortMode === 'engine' ? (
                        /* 引擎评分视图：扁平化按评分降序（真正的「引擎优先」视角） */
                        <>
                          <div className="flex items-center justify-between px-1 text-caption font-bold text-violet-400">
                            <span className="flex items-center gap-1.5">
                              <span className="h-1.5 w-1.5 rounded-full bg-violet-400" />{uiText('auto.components.1472')}
                            </span>
                            {engineSignalsByCode.size === 0 && (
                              <span className="font-normal text-muted-text/60">{uiText('auto.components.1473')}</span>
                            )}
                          </div>
                          {listViews.all.map(renderBarItem)}
                        </>
                      ) : (
                        <>
                          {/* 持仓分组 */}
                          {listViews.holdingsTab.length > 0 && (
                            <div className="space-y-1.5">
                              <div className="flex items-center gap-1.5 px-1 text-caption font-bold text-amber-400">
                                <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />{uiText('auto.components.1474')}{listViews.holdingsTab.length})
                                {groupSignalSummary.holdings.stopWarnings > 0 && <span className="text-danger ml-1">· ⚠ {groupSignalSummary.holdings.stopWarnings} {uiText('auto.components.1475')}</span>}
                              </div>
                              {listViews.holdingsTab.map(renderBarItem)}
                            </div>
                          )}
                          {/* 高价值分组 */}
                          {listViews.high.length > 0 && (
                            <div className="space-y-1.5">
                              <div className="flex items-center gap-1.5 px-1 text-caption font-bold text-emerald-400">
                                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />{uiText('auto.components.1476')}{listViews.high.length})
                                {groupSignalSummary.high.buyWindows > 0 && <span className="text-danger ml-1">· ⚡ {groupSignalSummary.high.buyWindows} {uiText('auto.components.845')}</span>}
                                {groupSignalSummary.high.t0Signals > 0 && <span className="text-amber-400 ml-1">· 🔄 {groupSignalSummary.high.t0Signals} {uiText('auto.components.130')}</span>}
                              </div>
                              {listViews.high.map(renderBarItem)}
                            </div>
                          )}
                          {/* 中等价值分组 */}
                          {listViews.medium.length > 0 && (
                            <div className="space-y-1.5">
                              <div className="flex items-center gap-1.5 px-1 text-caption font-bold text-amber-400/80">
                                <span className="h-1.5 w-1.5 rounded-full bg-amber-400/60" />{uiText('auto.components.1477')}{listViews.medium.length})
                              </div>
                              {listViews.medium.map(renderBarItem)}
                            </div>
                          )}
                          {/* 低价值分组 */}
                          {listViews.low.length > 0 && (
                            <div className="space-y-1.5">
                              <div className="flex items-center gap-1.5 px-1 text-caption font-bold text-red-400/80">
                                <span className="h-1.5 w-1.5 rounded-full bg-red-400/60" />{uiText('auto.components.1478')}{listViews.low.length})
                              </div>
                              {listViews.low.map(renderBarItem)}
                            </div>
                          )}
                          {/* 待评估分组 */}
                          {listViews.pending.length > 0 && (
                            <div className="space-y-1.5 opacity-70">
                              <div className="flex items-center gap-1.5 px-1 text-caption font-bold text-muted-text">
                                <span className="h-1.5 w-1.5 rounded-full bg-muted-text/50" />{uiText('auto.components.1479')}{listViews.pending.length})
                              </div>
                              {listViews.pending.map(renderBarItem)}
                            </div>
                          )}
                        </>
                      )}
                      {/* 空态 */}
                      {listViews.all.length === 0 && (
                        <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-caption text-muted-text">{uiText('auto.components.1480')}</div>
                      )}
                    </div>
                  )}

              {/* 今日推荐选项卡：最新筛选任务精选池（未分析点击即提交深度分析） */}
              
              {/* 指定筛选选项卡 */}
              {effectiveTab === 'custom_screen' && (
                <div role="tabpanel" className="space-y-1.5">
                  <div className="rounded-xl border border-purple-500/25 bg-purple-500/5 p-2.5">
                    <div className="flex flex-col gap-2 mb-2">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-1.5 text-labelToken font-bold text-purple-400 uppercase tracking-wider select-none">
                          <Filter className="w-3.5 h-3.5" />
                          {uiText('auto.components.1481')}{customScreenStocks.length})
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5 w-full">
                        <button
                          type="button"
                          onClick={handleAnalyzeAll}
                          disabled={isScreening || customScreenStocks.length === 0}
                          className="flex-1 flex items-center justify-center gap-1.5 rounded-lg bg-blue-500/10 border border-blue-500/20 px-2 py-1.5 text-labelToken font-medium text-blue-400 hover:bg-blue-500/20 hover:border-blue-500/30 transition-all disabled:opacity-50 whitespace-nowrap"
                        >
                          <Activity className="w-3.5 h-3.5" />
                          {uiText('auto.components.1482')}
                        </button>
                        <button
                          type="button"
                          onClick={handleRefreshCustomScreen}
                          disabled={isScreening}
                          className="flex-1 flex items-center justify-center gap-1.5 rounded-lg bg-purple-500/10 border border-purple-500/20 px-2 py-1.5 text-labelToken font-medium text-purple-400 hover:bg-purple-500/20 hover:border-purple-500/30 transition-all disabled:opacity-50 whitespace-nowrap"
                        >
                          <RefreshCw className={`w-3.5 h-3.5 ${isScreening ? 'animate-spin' : ''}`} />
                          {isScreening ? uiText('auto.components.1483') : uiText('auto.components.1484')}
                        </button>
                      </div>
                    </div>
                    <div className="mb-2 w-full">
                      <input
                        type="text"
                        value={customQuery}
                        onChange={(e) => setCustomQuery(e.target.value)}
                        placeholder={uiText('auto.components.1485')}
                        className="w-full bg-surface/50 border border-border/50 rounded-lg px-2.5 py-1.5 text-labelToken text-foreground focus:outline-none focus:border-purple-400 focus:ring-1 focus:ring-purple-400/30 transition-all"
                      />
                    </div>
                    {customScreenStocks.length > 0 ? (
                      <div className="mt-2 grid grid-cols-2 gap-1.5">
                        {customScreenStocks.map((stock) => {
                          const quote = lookupStockCode(quotesByCode, stock.code);
                          const changePct = Number(quote?.changePct ?? stock.change_pct ?? 0);
                          const isUp = changePct > 0.005; // Use 0.005 to avoid floating point issues rendering 0.00 as red
                          const isDown = changePct < -0.005;
                          const colorClass = isUp ? 'text-danger' : isDown ? 'text-success' : 'text-muted-text';
                          const bgClass = isUp ? 'bg-danger/10 border-danger/20' : isDown ? 'bg-success/10 border-success/20' : 'bg-surface/60 border-border/40';
                          
                          return (
                            <div
                              key={stock.code}
                              onClick={() => handleRecommendSelect(stock.code)}
                              className={`group cursor-pointer overflow-hidden rounded-lg border ${bgClass} px-2 py-1.5 hover:border-purple-400 hover:shadow-[0_0_8px_rgba(168,85,247,0.15)] transition-all flex items-center justify-between`}
                            >
                              <span className="text-labelToken font-semibold text-foreground truncate min-w-0 pr-1">
                                {stock.name || stock.code}
                              </span>
                              <span className={`text-caption font-mono font-bold shrink-0 ${colorClass}`}>
                                {isUp ? '+' : ''}{changePct.toFixed(2)}%
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="text-caption text-muted-text mt-2 text-center py-2 bg-surface/30 rounded-lg border border-border/20">{uiText('auto.components.1486')}</div>
                    )}
                  </div>
                </div>
              )}

              {effectiveTab === 'today' && (
                <div
                  role="tabpanel"
                  id="stock-bar-panel-today"
                  aria-labelledby="stock-bar-tab-today"
                  className="space-y-1.5"
                >
                  {todayRecommendStocks.length > 0 ? (
                    <>
                      <div className="flex flex-wrap items-center gap-1.5 px-1 text-caption font-bold text-amber-400">
                        <span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" />
                        {uiText('auto.components.1487')}{todayRecommendStocks.length} {uiText('auto.components.1488')}
                        {todayRecommendTime && (
                          <span className="font-normal text-muted-text">· {todayRecommendTime}</span>
                        )}
                        {isStaleTodayRecommend && (
                          <span
                            className="rounded-sm bg-danger/10 px-1 py-0.5 text-danger"
                            data-tooltip={`该结果生成于 ${todayRecommendDateKey}，不是今日`}
                          >
                            {uiText('auto.components.2697')}
                          </span>
                        )}
                        <span className="font-normal text-muted-text/70">{uiText('auto.components.1489')}</span>
                      </div>
                      {todayRecommendStocks.map((stock) => {
                        const quote = lookupStockCode(quotesByCode, stock.code);
                        const price = quote?.price ?? stock.price;
                        const changePct = quote?.changePct ?? stock.change_pct;
                        return (
                          <button
                            key={stock.code}
                            type="button"
                            onClick={() => handleRecommendSelect(stock.code)}
                            className="w-full rounded-xl border border-amber-500/20 bg-amber-500/[0.04] p-2 text-left transition-colors hover:border-amber-500/40 hover:bg-amber-500/[0.08]"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex min-w-0 items-center gap-1.5">
                                <span className="truncate text-xs font-bold text-foreground min-w-0">{stock.name || stock.code}</span>
                                <span className="shrink-0 font-mono text-caption text-muted-text">{stock.code}</span>
                              </div>
                              <span className={`shrink-0 rounded-md px-1.5 py-0.5 text-caption font-bold ${
                                stock.ui_climax
                                  ? 'bg-danger/10 text-danger'
                                  : 'bg-amber-500/15 text-amber-400'
                              }`}>
                                {stock.ui_climax ? '🔥' : '⭐'} {stock.score ?? '-'}{uiText('auto.components.35')}
                              </span>
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-2 text-caption">
                              {typeof price === 'number' && price > 0 ? (
                                <span className="font-mono text-foreground">{price.toFixed(2)}</span>
                              ) : null}
                              {typeof changePct === 'number' && (
                                <span className={`font-mono ${changePct >= 0 ? 'text-danger' : 'text-success'}`}>
                                  {changePct >= 0 ? '+' : ''}{changePct.toFixed(2)}%
                                </span>
                              )}
                              <span className="text-muted-text">{uiText('auto.components.1490')} {stock.short_term || uiText('auto.components.1491')}</span>
                            </div>
                            {stock.reason ? (
                              <p className="mt-1 line-clamp-2 text-caption leading-relaxed text-muted-text">{stock.reason}</p>
                            ) : null}
                          </button>
                        );
                      })}
                    </>
                  ) : (
                    <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-caption text-muted-text">
                      {uiText('auto.components.1492')}
                    </div>
                  )}
                </div>
              )}

              {/* 持仓选项卡：成本 / 浮盈亏 / 止损做T提醒（持仓视角，与价值评级无关） */}
              {effectiveTab === 'holdings' && (
                <div role="tabpanel" id="stock-bar-panel-holdings" aria-labelledby="stock-bar-tab-holdings" className="space-y-1.5">
                  {holdingItems.length > 0 && (
                    <div className="rounded-xl border border-amber-500/25 bg-amber-500/5 p-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="flex items-center gap-1.5 text-labelToken font-bold text-amber-400 uppercase tracking-wider select-none">
                          <span className="relative flex h-2 w-2">
                            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-amber-400 opacity-75"></span>
                            <span className="relative inline-flex rounded-full h-2 w-2 bg-amber-500"></span>
                          </span>
                          {uiText('auto.components.1493')}{holdingItems.length} {uiText('auto.components.1488')}
                        </span>
                        <span
                          className={`text-labelToken font-mono font-bold ${totalPnlValue >= 0 ? 'text-danger' : 'text-success'}`}
                          data-tooltip={uiText('auto.components.1494')}
                        >
                          {uiText('auto.components.1495')} {totalPnlValue >= 0 ? '+' : ''}{totalPnlValue.toFixed(0)} {uiText('auto.components.1496')}{totalPnlPct >= 0 ? '+' : ''}{totalPnlPct.toFixed(1)}%）
                        </span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {holdingItems.map((h) => (
                          <span
                            key={h.code}
                            className={`inline-flex items-center gap-0.5 rounded border px-1 py-0.5 text-microToken font-mono leading-none ${
                              h.profitPct >= 0
                                ? 'border-danger/20 bg-danger/5 text-danger'
                                : 'border-success/20 bg-success/5 text-success'
                            }`}
                            data-tooltip={`${h.name} · 成本 ${h.buyPrice.toFixed(2)}`}
                          >
                            {h.name.length > 4 ? `${h.name.slice(0, 4)}…` : h.name}
                            {h.profitPct >= 0 ? '+' : ''}{h.profitPct.toFixed(1)}%
                          </span>
                        ))}
                      </div>
                      {/* 止损预警列表 */}
                      {groupSignalSummary.holdings.stopWarnings > 0 && (
                        <div className="mt-2 space-y-1">
                          <div className="text-microToken font-bold text-danger mb-1">{uiText('auto.components.1497')}</div>
                          {categoryFilteredHoldingBarItems.filter((item) => {
                            const held = lookupStockCode(holdingByCode, item.stockCode);
                            const locked = lookupStockCode(lockedByCode, item.stockCode);
                            const cost = held && held.avgCost > 0 ? held.avgCost : (locked?.buy_price ?? 0);
                            if (!(cost > 0)) return false;
                            return resolveStopLoss({
                              buyPrice: cost,
                              quote: lookupStockCode(quotesByCode, item.stockCode),
                              prediction: lookupStockCode(predictionsByCode, item.stockCode) ?? null,
                              stopLossPct: alertPrefs.stopLossPct,
                            }).triggered;
                          }).map((item) => {
                            const held = lookupStockCode(holdingByCode, item.stockCode);
                            const locked = lookupStockCode(lockedByCode, item.stockCode);
                            const cost = held && held.avgCost > 0 ? held.avgCost : (locked?.buy_price ?? 0);
                            const q = lookupStockCode(quotesByCode, item.stockCode);
                            const pnl = q?.price != null && q.price > 0 && cost > 0
                              ? ((q.price - cost) / cost) * 100
                              : null;
                            const stop = resolveStopLoss({
                              buyPrice: cost,
                              quote: q,
                              prediction: lookupStockCode(predictionsByCode, item.stockCode) ?? null,
                              stopLossPct: alertPrefs.stopLossPct,
                            });
                            return (
                              <div key={item.stockCode} className="flex items-center gap-2 rounded-md border border-danger/30 bg-danger/5 px-2 py-1 text-microToken">
                                <span className="font-bold text-danger">{item.stockName || item.stockCode}</span>
                                <span className="font-mono text-danger">{pnl != null ? `${pnl.toFixed(1)}%` : '--'}</span>
                                <span className="text-muted-text ml-auto font-mono">{uiText('auto.components.1498')} {stop.stopPrice != null ? stop.stopPrice.toFixed(2) : '--'}</span>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}
                  {listViews.holdingsPanel.length > 0 ? (
                    <div className="space-y-1.5">
                      {listViews.holdingsPanel.map(renderBarItem)}
                    </div>
                  ) : (
                    <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-caption text-muted-text">
                      {holdingItems.length > 0
                        ? uiText('auto.components.1499')
                        : uiText('auto.components.1500')}
                    </div>
                  )}
                  {listViews.holdingsPanel.length > 0 && holdingItems.length > holdingBarItems.length && (
                    <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-1 text-center text-microToken leading-snug text-muted-text">
                      {uiText('auto.components.1501')} {holdingItems.length - holdingBarItems.length} {uiText('auto.components.1502')}
                    </div>
                  )}
                </div>
              )}

              {/* 大佬持仓：仅展示有游资席位、牛散或私募公开持仓线索的个股 */}
              {effectiveTab === 'people' && (
                <div
                  role="tabpanel"
                  id="stock-bar-panel-people"
                  aria-labelledby="stock-bar-tab-people"
                  className="space-y-1.5"
                >
                  <div className="rounded-xl border border-violet-500/25 bg-violet-500/[0.04] px-2.5 py-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 text-labelToken font-bold text-violet-400">
                        <UsersRound className="h-3.5 w-3.5" />
                        {uiText('auto.components.1503')}
                        <span className="font-mono text-foreground">{youziBarItems.length}</span>
                      </span>
                      {youziOverview?.updateTime || youziOverview?.updateDate ? (
                        <span className="text-microToken text-muted-text">
                          {uiText('auto.components.811')} {youziOverview.updateTime || youziOverview.updateDate}
                        </span>
                      ) : null}
                    </div>
                    <p className="mt-1 text-microToken leading-snug text-muted-text">
                      {uiText('auto.components.1504')}
                    </p>
                  </div>
                  {listViews.people.length > 0 ? (
                    <div className="space-y-1.5">
                      {listViews.people.map(renderBarItem)}
                    </div>
                  ) : (
                    <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-caption text-muted-text">
                      {uiText('auto.components.1505')}
                    </div>
                  )}
                </div>
              )}

              {/* 价值选项卡：真实高价值 / 中等价值 / 低价值（按评估分排序，与持仓无关） */}
              {(effectiveTab === 'high' || effectiveTab === 'medium' || effectiveTab === 'low') && (
                <div
                  role="tabpanel"
                  id={`stock-bar-panel-${effectiveTab}`}
                  aria-labelledby={`stock-bar-tab-${effectiveTab}`}
                  className={`p-1.5 ${TIER_SEGMENT_META[effectiveTab].className}`}
                >
                  <div className={`flex items-center gap-1.5 px-1 py-0.5 text-caption font-bold select-none ${TIER_SEGMENT_META[effectiveTab].text}`}>
                    <span className={`h-1.5 w-1.5 rounded-full ${TIER_SEGMENT_META[effectiveTab].dot}`} />
                    {TIER_SEGMENT_META[effectiveTab].label}
                    <span className="font-normal text-muted-text">
                      {TIER_SEGMENT_META[effectiveTab].hint} ({listViews[effectiveTab].length})
                    </span>
                  </div>
                  {/* 该分组实时信号摘要 */}
                  {(groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].buyWindows > 0 || groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].t0Signals > 0 || groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].stopWarnings > 0) && (
                    <div className="flex flex-wrap items-center gap-2 rounded-md border border-primary/15 bg-primary/[0.03] px-2 py-1 mt-1 text-microToken leading-none">
                      {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].buyWindows > 0 && (
                        <span className="flex items-center gap-1 font-bold text-danger"><span className="h-1.5 w-1.5 rounded-full bg-danger animate-pulse" />⚡ {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].buyWindows} {uiText('auto.components.1467')}</span>
                      )}
                      {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].t0Signals > 0 && (
                        <span className="flex items-center gap-1 font-bold text-amber-400"><span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" />🔄 {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].t0Signals} {uiText('auto.components.1468')}</span>
                      )}
                      {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].stopWarnings > 0 && (
                        <span className="flex items-center gap-1 font-bold text-success">⚠ {groupSignalSummary[effectiveTab as 'high'|'medium'|'low'].stopWarnings} {uiText('auto.components.1469')}</span>
                      )}
                    </div>
                  )}
                  <div className="mt-1 space-y-1.5">
                    {listViews[effectiveTab].length > 0 ? (
                      listViews[effectiveTab].map(renderBarItem)
                    ) : (
                      <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-caption text-muted-text">
                        {uiText('auto.components.668')}{TIER_SEGMENT_META[effectiveTab].label}{uiText('auto.components.1506')}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* 待评估选项卡：数据不足 / 未到评估窗口 */}
              {effectiveTab === 'pending' && (
                <div
                  role="tabpanel"
                  id="stock-bar-panel-pending"
                  aria-labelledby="stock-bar-tab-pending"
                  className="rounded-xl border border-border/40 bg-surface/30 p-1.5"
                >
                  <div className="flex items-center gap-1.5 px-1 py-0.5 text-caption font-bold text-muted-text select-none">
                    <span className="h-1.5 w-1.5 rounded-full bg-muted-text/50" />
                    {uiText('auto.components.1507')}
                    <span className="font-normal text-muted-text">({listViews.pending.length})</span>
                  </div>
                  <div className="mt-1 space-y-1.5 opacity-70">
                    {listViews.pending.length > 0 ? (
                      listViews.pending.map(renderBarItem)
                    ) : (
                      <div className="rounded-lg border border-border/40 bg-surface/30 px-2 py-2 text-center text-caption text-muted-text">
                        {uiText('auto.components.1508')}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* 资讯信号选项卡：全球资讯 → 个股影响权重（资讯面 70% + 外围姿态 30%） */}
              {effectiveTab === 'news' && (
                <div
                  role="tabpanel"
                  id="stock-bar-panel-news"
                  aria-labelledby="stock-bar-tab-news"
                  className="space-y-3"
                >
                  {/*
                    大盘复盘不再进个股栏：这里只保留资讯列表。
                    面板用 space-y-3（与「全部」页签同一节奏），没有大盘卡时不会产生额外留白。
                  */}
                  <NewsSignalList
                    stocks={newsStocks}
                    meta={newsMeta}
                    isLoading={isNewsLoading}
                    onRefresh={() => { void mutateNewsLinks(); }}
                    onSelect={handleNewsSelect}
                  />
                </div>
              )}
              </div>
            </div>
          </LayoutGroup>
        )}
      </ScrollArea>

      {ledgerTarget && (
        <TransactionLedgerModal
          visible={!!ledgerTarget}
          stock={ledgerTarget}
          currentPrice={lookupStockCode(quotesByCode, ledgerTarget.code)?.price ?? null}
          onClose={() => setLedgerTarget(null)}
          onSuccess={() => {
            lockedStocksApi.getLockedStocks('active').then((res) => {
              if (res.success && res.data) {
                const m = new Map<string, LockedStock>();
                res.data.forEach((s) => m.set(s.code, s));
                setLockedDetails(m);
              }
            }).catch(() => {});
          }}
        />
      )}

      {lockModalTarget && (
        <StockLockActionModal
          visible={!!lockModalTarget}
          stockCode={lockModalTarget.code}
          stockName={lockModalTarget.name}
          currentPrice={lookupStockCode(quotesByCode, lockModalTarget.code)?.price ?? null}
          onClose={() => setLockModalTarget(null)}
          onChanged={() => {
            lockedStocksApi.getLockedStocks('active').then((res) => {
              if (res.success && res.data) {
                const m = new Map<string, LockedStock>();
                res.data.forEach((s) => m.set(s.code, s));
                setLockedDetails(m);
              }
            }).catch(() => {});
          }}
        />
      )}

      {/* 股票分类与规则管理弹窗 */}
      <StockCategoryManager
        open={isCategoryManagerOpen}
        onClose={() => setIsCategoryManagerOpen(false)}
        onDataChanged={() => {
          fetchCategoryData();
          const codes = items.map((it) => it.stockCode).filter((c) => c && c !== 'MARKET');
          if (codes.length) {
            stockCategoryApi.getBatchTags(codes).then((tags) => {
              setCategoryTags((prev) => ({ ...prev, ...tags }));
            }).catch(() => {});
          }
        }}
      />
    </aside>
  );
};
