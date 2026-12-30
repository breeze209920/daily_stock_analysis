import { create } from 'zustand';
import { analysisApi, DuplicateTaskError } from '../api/analysis';
import type { ParsedApiError } from '../api/error';
import { getParsedApiError } from '../api/error';
import { historyApi } from '../api/history';
import { poolAnalysisApi, type PoolAnalysisResponse, type PoolBarItem } from '../api/poolAnalysis';
import type { AnalysisReport, HistoryItem, HistoryListResponse, ReportLanguage, StockBarItem, StockHistoryFilters, StockHistoryRange, TaskInfo } from '../types/analysis';
import { getRecentStartDate, getTodayInShanghai } from '../utils/format';
import { normalizeStockCode, areStockCodesEquivalent } from '../utils/stockCode';
import { isObviouslyInvalidStockQuery, looksLikeStockCode, validateStockCode } from '../utils/validation';

const PAGE_SIZE = 20;
const STOCK_HISTORY_PAGE_SIZE = 20;
const MARKET_REVIEW_HISTORY_PAGE_SIZE = 10;
const MARKET_REVIEW_HISTORY_CODE = 'MARKET';

type SelectionSource = 'manual' | 'autocomplete' | 'import' | 'image';

type FetchHistoryOptions = {
  autoSelectFirst?: boolean;
  reset?: boolean;
  silent?: boolean;
  selectLatestForStockCode?: string;
};

type SubmitAnalysisOptions = {
  stockCode?: string;
  stockName?: string;
  originalQuery?: string;
  selectionSource?: SelectionSource;
  notify?: boolean;
  forceRefresh?: boolean;
  skills?: string[];
  reportLanguage?: ReportLanguage;
};

type CompletedTaskSelectionIntent = {
  manualSelectionSeq: number;
  selectedReportId: number | undefined;
};

/**
 * 中控台「正在准备」的标的（乐观态）。
 *
 * 为什么要它：点击个股后控制台原先要么等报告详情、要么等分析任务完成才换内容，
 * 期间屏幕上还是上一只股票的报告（或空态），用户感受就是"点了没反应 / 要等很久"。
 * 这个状态在**点击瞬间**就有，控制台可以立刻切到"正在加载 / 正在分析 <该股>"，
 * 报告一到就自动替换。
 */
export interface ConsoleTarget {
  code: string;
  name?: string;
  recordId?: number;
  /** true = 该股还没有报告，分析任务正在跑（或刚提交） */
  analyzing: boolean;
  startedAt: number;
}

/**
 * 「最近查看」个股条目（个股栏置顶区）。
 *
 * 队列按浏览时间倒序排列，最多保留 CONSOLE_HISTORY_LIMIT 只：
 * 第 1 条显示完整卡片（即「当前查看」），第 2~5 条只显示标题行 + 关闭按钮。
 */
export interface ConsoleHistoryEntry {
  code: string;
  name?: string;
}

export const CONSOLE_HISTORY_LIMIT = 5;

/** 把一只股票移动到浏览队列最前；重复代码去重，超出上限时自动挤掉最旧的一条。 */
function pushConsoleHistory(
  history: ConsoleHistoryEntry[],
  entry: { code?: string; name?: string },
): ConsoleHistoryEntry[] {
  const code = (entry.code || '').trim();
  if (!code || code.toUpperCase() === 'MARKET') return history;
  const existing = history.find((item) => areStockCodesEquivalent(item.code, code));
  const nextEntry: ConsoleHistoryEntry = {
    code: existing?.code || code,
    name: entry.name?.trim() || existing?.name || '',
  };
  const rest = history.filter((item) => !areStockCodesEquivalent(item.code, code));
  return [nextEntry, ...rest].slice(0, CONSOLE_HISTORY_LIMIT);
}

/** 报告详情缓存条目：同一只股票反复点开不再重复请求（点过就秒开） */
type CachedReportDetail = { report: AnalysisReport; cachedAt: number };

/** 报告缓存 TTL：10 分钟（报告本身不会频繁变，过期再取） */
const REPORT_CACHE_TTL_MS = 10 * 60 * 1000;
const REPORT_CACHE_LIMIT = 40;

/** 公共池报告缓存条目：按股票代码存"池里那份"的完整响应 */
type CachedPoolReport = { response: PoolAnalysisResponse; cachedAt: number };

/**
 * 公共池报告缓存 TTL：5 分钟（池报告旧了也不阻塞浏览；stale 时后台刷新会替换它）。
 *
 * 比本账户报告缓存的 10 分钟短：池子是别人在写回的热数据，宁可多取一次也别给用户
 * 看一份已经明显过期的。
 */
const POOL_REPORT_CACHE_TTL_MS = 5 * 60 * 1000;
const POOL_REPORT_CACHE_LIMIT = 60;

// Persist seqs in globalThis to survive HMR
const g = globalThis as any;
g.__dsa = g.__dsa || {};

let reportRequestSeq = g.__dsa.reportRequestSeq || 0;
let analyzeRequestSeq = g.__dsa.analyzeRequestSeq || 0;
let historyRequestSeq = g.__dsa.historyRequestSeq || 0;
let marketReviewHistoryRequestSeq = g.__dsa.marketReviewHistoryRequestSeq || 0;
let stockHistoryRequestSeq = g.__dsa.stockHistoryRequestSeq || 0;
let activeTaskRequestSeq = g.__dsa.activeTaskRequestSeq || 0;
let activeTaskLocalRevision = g.__dsa.activeTaskLocalRevision || 0;
let manualSelectionRequestSeq = g.__dsa.manualSelectionRequestSeq || 0;
let manualSelectionRequestId = g.__dsa.manualSelectionRequestId || 0;
const dismissedTaskIds = g.__dsa.dismissedTaskIds || new Set<string>();
const pendingCompletedTaskSelectionKeys = g.__dsa.pendingCompletedTaskSelectionKeys || new Map<string, CompletedTaskSelectionIntent>();

// Sync back to global object when modified
// const updateGlobal = (key: string, val: any) => { g.__dsa[key] = val; return val; };

const getInitialPinnedStocks = (): string[] => {
  try {
    const data = localStorage.getItem('dsa_pinned_stocks');
    return data ? JSON.parse(data) : [];
  } catch {
    return [];
  }
};

/**
 * 个股栏一次并入多少条池报告（最新在前；池会一直长大，列表不能无上限地长）。
 *
 * 2026-10-17 用户诉求 ④：把 N 调小（120 → 60，后续进一步收到 30），腾出的位置让给"看过的 /
 * 本账户有记录的 /（开关打开后）优先级头"三路来源 —— 只按"最新"堆 N 条，价值密度太低。
 */
const POOL_BAR_LIMIT = 30;
/** 个股栏历史记录单次拉取上限（后端 /history/stocks 的 limit 上限为 500） */
const STOCK_BAR_FULL_LIMIT = 500;
/** 「本账户点开过的池报告」本地台账：键 + 上限（池条目会被更新的挤出榜单，看过的得钉住） */
const POOL_VIEWED_KEY = 'dsa_pool_viewed_stocks';
const MAX_VIEWED_POOL_STOCKS = 40;

/** 本账户自己有个股记录的代码（三路来源里的第三路）*/
function barOwnedCodes(items: StockBarItem[]): string[] {
  return items
    .filter((item) => item.stockCode && item.id > 0)   // id>0 = 本账户的历史记录，池条目(id<0)不算
    .map((item) => item.stockCode)
    .slice(0, 60);
}

/** 池条目在个股栏里的卡片：`id` 取负（= 池行 id 的相反数），与历史记录主键天然分区 */
function toPoolBarItem(item: Partial<PoolBarItem> & { stockCode?: string }): StockBarItem | null {
  const code = (item.stockCode || '').trim();
  const id = Number(item.id ?? 0);
  if (!code || !id) return null;
  return {
    id,
    stockCode: code,
    stockName: item.stockName || undefined,
    reportType: item.reportType || undefined,
    sentimentScore: item.sentimentScore ?? undefined,
    operationAdvice: item.operationAdvice ?? undefined,
    action: (item.action as StockBarItem['action']) ?? null,
    actionLabel: item.actionLabel ?? null,
    analysisCount: item.analysisCount ?? 1,
    lastAnalysisTime: item.lastAnalysisTime ?? undefined,
    modelUsed: item.modelUsed || undefined,
    marketPhaseSummary: item.marketPhaseSummary ?? null,
    poolOnly: true,
    poolSource: item.poolSource ?? null,
  };
}

/** 本账户点开过的池报告（持久化：下次打开首页，看过的票还在列表里） */
function getInitialViewedPoolStocks(): StockBarItem[] {
  try {
    const data = localStorage.getItem(POOL_VIEWED_KEY);
    const parsed = data ? JSON.parse(data) : [];
    return Array.isArray(parsed)
      ? (parsed.map(toPoolBarItem).filter(Boolean) as StockBarItem[])
      : [];
  } catch {
    return [];
  }
}

function rememberViewedPoolStock(item: StockBarItem): void {
  try {
    const next = [
      item,
      ...getInitialViewedPoolStocks().filter((old) => !areStockCodesEquivalent(old.stockCode, item.stockCode)),
    ].slice(0, MAX_VIEWED_POOL_STOCKS);
    localStorage.setItem(POOL_VIEWED_KEY, JSON.stringify(next));
  } catch {
    /* 本地台账写不进去不影响主链路（下次点开重新记） */
  }
}

/** 池条目按代码去重（保留首次出现顺序，新的在前由调用方保证） */
function dedupePoolBarItems(items: StockBarItem[]): StockBarItem[] {
  const seen = new Set<string>();
  const result: StockBarItem[] = [];
  for (const item of items) {
    const code = normalizeStockCode(item.stockCode);
    if (!code || seen.has(code)) continue;
    seen.add(code);
    result.push(item);
  }
  return result;
}

function poolBarSignature(items: StockBarItem[]): string {
  return items.map((item) => normalizeStockCode(item.stockCode)).join('|');
}

/**
 * 以「本次池响应」为准重建池快照（而不是只并新增）。
 *
 * 池条目会随池增长被挤出「最新 N 只」。原先只做并集，被挤出的票会一直留在个股栏，
 * 直到整页刷新（store 重新初始化）才消失，列表长期膨胀。看过的池票已经通过
 * `poolRequestCodes` 持久化并随请求一起取回，重建不会丢掉用户点开过的票。
 *
 * 两个保底：
 * ① 响应为空时视为接口不可用/无数据，保留现有快照，避免一次抖动清空全部池卡片；
 * ② 本地台账里「看过但本次没返回」的票补回，防止在途刷新把刚点开的卡刷掉。
 */
function rebuildPoolBarItems(
  current: StockBarItem[],
  incoming: StockBarItem[],
): StockBarItem[] {
  if (incoming.length === 0) return current;

  const next = dedupePoolBarItems(incoming);
  const present = new Set(next.map((item) => normalizeStockCode(item.stockCode)));
  const viewedCodes = new Set(
    getInitialViewedPoolStocks().map((item) => normalizeStockCode(item.stockCode)),
  );
  const retained = dedupePoolBarItems(
    current.filter((item) => {
      const code = normalizeStockCode(item.stockCode);
      return viewedCodes.has(code) && !present.has(code);
    }),
  );
  const result = retained.length > 0 ? [...next, ...retained] : next;

  // 引用稳定：内容没变就原样返回，别让每次刷新都生成新数组
  // （个股栏是个大组件，引用一变就整块重渲染 —— 2026-10-17 实测会把首页滚动对齐挤掉帧）
  return poolBarSignature(result) === poolBarSignature(current) ? current : result;
}

/**
 * 本账户历史 ∪ 池报告（三路来源里的前两路）：同一只票本账户有记录就用自己的
 * （能删、能看诊断），池只补缺的；另外给"池里那份更新"的本账户记录挂一个标记
 * `poolNewerAt`，卡面显示「池↻更新」小标 —— 不改点击行为（2026-10-17 用户诉求 ④）。
 */
function mergeStockBarWithPool(localItems: StockBarItem[], poolItems: StockBarItem[]): StockBarItem[] {
  const owned = new Set(
    localItems.filter((item) => item.stockCode).map((item) => normalizeStockCode(item.stockCode)),
  );
  const additions = poolItems.filter((item) => !owned.has(normalizeStockCode(item.stockCode)));
  const poolAt = new Map(
    poolItems
      .filter((item) => item.stockCode && item.lastAnalysisTime)
      .map((item) => [normalizeStockCode(item.stockCode), item.lastAnalysisTime as string]),
  );
  let annotationsChanged = false;
  const annotated = localItems.map((item) => {
    const at = poolAt.get(normalizeStockCode(item.stockCode));
    if (!at) return item;
    const localAt = item.lastAnalysisTime ? Date.parse(item.lastAnalysisTime) : 0;
    const isNewer = !Number.isFinite(localAt) || localAt === 0 || Date.parse(at) > localAt;
    const next = isNewer ? at : null;
    // 引用稳定：标记没变就返回原对象，别让整块列表跟着重渲染
    if ((item.poolNewerAt ?? null) === next) return item;
    annotationsChanged = true;
    return { ...item, poolNewerAt: next };
  });
  if (additions.length === 0) {
    return annotationsChanged ? annotated : localItems;
  }
  return [...annotated, ...additions];
}

/** 把一条池条目并进列表（同代码替换：报告的摘要可能更新了） */
function upsertPoolBarItem(items: StockBarItem[], item: StockBarItem): StockBarItem[] {
  return [item, ...items.filter((old) => !areStockCodesEquivalent(old.stockCode, item.stockCode))];
}

/**
 * 屏上那份池报告 → 个股栏卡片。
 *
 * 为什么要它：池是全局的、一直长大，列表只取"最新 N 只"，用户刚点开的那只随时可能被
 * 更新的条目挤出榜单 —— 那就成了"右边有报告、左边列表里找不到"（用户 2026-10-16 反馈）。
 * 所以点开即入栏（并落到本地台账，下次打开还在）。
 */
function poolBarItemFromReport(
  report: AnalysisReport,
  poolMeta?: { poolId?: number | null; generatedAt?: string | null; source?: string | null } | null,
): StockBarItem | null {
  const poolId = Number(poolMeta?.poolId ?? 0);
  const code = (report?.meta?.stockCode || '').trim();
  if (!poolId || !code) return null;
  return {
    id: -poolId,
    stockCode: code,
    stockName: report.meta.stockName || undefined,
    reportType: report.meta.reportType,
    sentimentScore: report.summary?.sentimentScore,
    operationAdvice: report.summary?.operationAdvice,
    action: report.summary?.action ?? null,
    actionLabel: report.summary?.actionLabel ?? null,
    analysisCount: 1,
    lastAnalysisTime: report.meta.createdAt || poolMeta?.generatedAt || undefined,
    modelUsed: report.meta.modelUsed || undefined,
    marketPhaseSummary: report.meta.marketPhaseSummary ?? null,
    poolOnly: true,
    poolSource: poolMeta?.source ?? null,
  };
}

/**
 * 池列表要带的额外代码（三路来源里的后两路，2026-10-17 用户诉求 ④）：
 *   ①「最新 N 只」由 limit 决定；② 本账户**看过的**池报告；③ 本账户**自己有记录**的代码。
 */
function poolRequestCodes(ownedCodes: string[] = []): string[] {
  const viewedCodes = getInitialViewedPoolStocks().map((item) => item.stockCode);
  return Array.from(new Set([...viewedCodes, ...ownedCodes].filter(Boolean))).slice(0, 120);
}

/** 取池列表（最新 N 只 + 指定代码）→ 个股栏卡片；池接口不可用就当没有池（绝不挡住本账户列表） */
async function fetchPoolBarItems(codes: string[]): Promise<StockBarItem[]> {
  try {
    const response = await poolAnalysisApi.list(POOL_BAR_LIMIT, codes);
    return (response.items || []).map(toPoolBarItem).filter(Boolean) as StockBarItem[];
  } catch {
    return [];
  }
}

/**
 * 本账户列表 + 池列表一起取。
 *
 * 为什么要两段：本账户的代码只有拿到 `/history/stocks` 才知道（首次进首页时 store 里还是空的），
 * 所以先用"已知的"本账户代码并行取一次；等本账户列表回来，如果里面出现了没问过的代码，
 * 再补一次（只在首次/新票出现时发生，日常刷新仍是一次池请求）。
 */
async function fetchStockBarAndPool(
  ownedKnown: string[],
  params: { startDate: string; endDate: string },
  options?: { silent?: boolean },
): Promise<{ items: StockBarItem[]; poolItems: StockBarItem[] }> {
  const asked = poolRequestCodes(ownedKnown);
  const [response, first] = await Promise.all([
    // 排序需要「全量本地浏览记录」：显式拉满后端上限（/history/stocks 默认只给 200 条，
    // 只取一页会让排序在增量数据上计算，卡片看起来漏排名）。后端 limit 上限为 500。
    historyApi.getStockBarList({ ...params, limit: STOCK_BAR_FULL_LIMIT }, options),
    fetchPoolBarItems(asked),
  ]);
  const ownedFresh = barOwnedCodes(response.items);
  const askedSet = new Set(asked);
  const uncovered = ownedFresh.filter((code) => !askedSet.has(code));
  if (uncovered.length === 0) {
    return { items: response.items, poolItems: first };
  }
  return {
    items: response.items,
    poolItems: await fetchPoolBarItems(poolRequestCodes([...ownedKnown, ...ownedFresh])),
  };
}

function mergePartialStockBar(
  current: Pick<StockPoolState, 'stockBarItems' | 'poolBarItems'>,
  accountItems?: StockBarItem[],
  incomingPoolItems?: StockBarItem[],
) {
  const nextPool = incomingPoolItems
    ? rebuildPoolBarItems(current.poolBarItems, incomingPoolItems)
    : current.poolBarItems;
  if (accountItems === undefined && nextPool === current.poolBarItems) {
    return {};
  }
  // Pool-only cards are derived output. Keep account records as the input so a
  // pool response that arrives after the account response can be merged again.
  const accountOnlyItems = accountItems
    ?? current.stockBarItems.filter((item) => !item.poolOnly);
  const nextBar = mergeStockBarWithPool(accountOnlyItems, nextPool);
  if (nextPool === current.poolBarItems && nextBar === current.stockBarItems) return {};
  return { poolBarItems: nextPool, stockBarItems: nextBar };
}

export interface StockPoolState {
  query: string;
  selectionSource: SelectionSource;
  notify: boolean;
  inputError?: string;
  duplicateError: string | null;
  error: ParsedApiError | null;
  isAnalyzing: boolean;
  historyItems: HistoryItem[];
  selectedHistoryIds: number[];
  isDeletingHistory: boolean;
  isLoadingHistory: boolean;
  isLoadingMore: boolean;
  hasMore: boolean;
  currentPage: number;
  marketReviewHistoryItems: HistoryItem[];
  selectedMarketReviewHistoryIds: number[];
  isLoadingMarketReviewHistory: boolean;
  isLoadingMoreMarketReviewHistory: boolean;
  isDeletingMarketReviewHistory: boolean;
  marketReviewHistoryHasMore: boolean;
  marketReviewHistoryPage: number;
  selectedReport: AnalysisReport | null;
  /** 当前屏上的报告来自「公共池」时的元信息（更新于 / 是否正在后台刷新 / 池行 id） */
  poolReport: { poolId?: number | null; generatedAt?: string | null; stale?: boolean; source?: string | null } | null;
  isLoadingReport: boolean;
  isHistoryTrendOpen: boolean;
  stockHistoryItems: HistoryItem[];
  stockHistoryTotal: number;
  stockHistoryPage: number;
  stockHistoryHasMore: boolean;
  isLoadingStockHistory: boolean;
  isLoadingMoreStockHistory: boolean;
  stockHistoryError: ParsedApiError | null;
  stockHistoryFilters: StockHistoryFilters;
  activeTasks: TaskInfo[];
  markdownDrawerOpen: boolean;
  stockBarItems: StockBarItem[];
  /** 并进个股栏的池报告（只含池里那部分，供刷新时重新合并） */
  poolBarItems: StockBarItem[];
  isLoadingStockBar: boolean;
  pinnedStocks: string[];
  /** 用户主动点击个股导航至控制台的滚动请求计数（HomePage 消费后归零） */
  consoleNavSeq: number;
  /** 请求滚动定位到首页 T+0 实时监控矩阵的计数（HomePage 消费后归零） */
  t0NavSeq: number;
  setQuery: (query: string) => void;
  /** 请求点击个股后滚动定位至控制台页眉（自增计数，保证同一股票重复点击也生效） */
  markConsoleNav: () => void;
  /** 消费控制台滚动请求（HomePage 完成定位后调用归零） */
  consumeConsoleNav: () => void;
  /** 请求滚动定位到 T+0 实时监控矩阵 */
  markT0Nav: () => void;
  /** 消费 T+0 矩阵滚动请求 */
  consumeT0Nav: () => void;
  /** 控制台正在准备的标的（乐观态：点击瞬间就有，报告到达后清空） */
  consoleTarget: ConsoleTarget | null;
  /** 「当前查看 + 最近查看」队列（最多 5 只，最新在前） */
  consoleHistory: ConsoleHistoryEntry[];
  /** 把一只股票记入最近查看队列（移动到最前、去重、超 5 顶掉最旧） */
  recordConsoleHistory: (entry: { code?: string; name?: string }) => void;
  /** 从最近查看队列移除一只股票（用户点 X 关闭） */
  removeConsoleHistory: (code: string) => void;
  /** 用户点 X 强关「当前查看」后记住的代码：阻止兜底补录立刻加回，下次打开个股时清除 */
  dismissedConsoleCode: string | null;
  /** 关闭「当前查看」：移出队列并打上强关标记 */
  dismissConsoleHistory: (code: string) => void;
  /** 点击个股的瞬间调用：立刻把控制台切到"该股正在加载/正在分析"，并请求滚动定位 */
  openConsoleForStock: (target: { code: string; name?: string; recordId?: number; analyzing?: boolean }) => void;
  /** 报告已就位（或用户离开该标的）后清空乐观态 */
  clearConsoleTarget: () => void;
  /** 悬停预取报告详情：点开时直接命中缓存（失败静默） */
  prefetchHistoryDetail: (recordId: number | undefined) => void;
  /** 悬停预取公共池报告（按股票代码）：点开池里那只票时直接命中缓存（失败静默） */
  prefetchPoolReport: (code: string | undefined) => void;
  /**
   * 取公共池报告（点开链路用）：命中缓存/在途预取就不再打接口。
   * 返回 null 表示网络失败 —— 调用方退回"提交分析"路径。
   */
  loadPoolReport: (code: string) => Promise<PoolAnalysisResponse | null>;
  clearError: () => void;
  clearInlineMessages: () => void;
  openMarkdownDrawer: () => void;
  closeMarkdownDrawer: () => void;
  openHistoryTrend: () => Promise<void>;
  closeHistoryTrend: () => void;
  clearHistoryTrend: () => void;
  togglePinStock: (stockCode: string) => void;
  setStockHistoryRange: (range: StockHistoryRange) => Promise<void>;
  loadMoreStockHistory: () => Promise<void>;
  loadInitialHistory: () => Promise<void>;
  refreshHistory: (silent?: boolean) => Promise<void>;
  refreshHistoryForCompletedTask: (task: TaskInfo) => Promise<void>;
  loadMoreHistory: () => Promise<void>;
  loadMarketReviewHistory: () => Promise<void>;
  refreshMarketReviewHistory: (silent?: boolean) => Promise<void>;
  loadMoreMarketReviewHistory: () => Promise<void>;
  selectHistoryItem: (recordId: number, isUserInitiated?: boolean) => Promise<void>;
  /**
   * 直接把「公共池报告」上屏（不经用户历史库、不等待任何任务）。
   *
   * 场景：任何账户点开个股时，池子里已有别的账户/预热任务跑好的报告 —— 直接渲染；
   * 同时作废在途的用户选择与报告加载，避免旧请求回来把屏幕覆盖成群。
   */
  showPoolReport: (
    report: AnalysisReport,
    poolMeta?: { poolId?: number | null; generatedAt?: string | null; stale?: boolean; source?: string | null } | null,
  ) => void;
  toggleHistorySelection: (recordId: number) => void;
  toggleSelectAllVisible: () => void;
  deleteSelectedHistory: () => Promise<void>;
  toggleMarketReviewHistorySelection: (recordId: number) => void;
  toggleSelectAllVisibleMarketReviewHistory: () => void;
  deleteSelectedMarketReviewHistory: () => Promise<void>;
  submitAnalysis: (options?: SubmitAnalysisOptions) => Promise<void>;
  setNotify: (notify: boolean) => void;
  syncTaskCreated: (task: TaskInfo) => void;
  syncTaskUpdated: (task: TaskInfo) => void;
  syncTaskFailed: (task: TaskInfo) => void;
  refreshActiveTasks: () => Promise<void>;
  removeTask: (taskId: string) => void;
  resetDashboardState: () => void;
  loadStockBar: () => Promise<void>;
  refreshStockBar: () => Promise<void>;
}

const initialState = {
  query: '',
  selectionSource: 'manual' as SelectionSource,
  notify: true,
  inputError: undefined,
  duplicateError: null,
  error: null,
  isAnalyzing: false,
  historyItems: [] as HistoryItem[],
  selectedHistoryIds: [] as number[],
  isDeletingHistory: false,
  isLoadingHistory: false,
  isLoadingMore: false,
  hasMore: true,
  currentPage: 1,
  marketReviewHistoryItems: [] as HistoryItem[],
  selectedMarketReviewHistoryIds: [] as number[],
  isLoadingMarketReviewHistory: false,
  isLoadingMoreMarketReviewHistory: false,
  isDeletingMarketReviewHistory: false,
  marketReviewHistoryHasMore: false,
  marketReviewHistoryPage: 1,
  selectedReport: null as AnalysisReport | null,
  poolReport: null as { poolId?: number | null; generatedAt?: string | null; stale?: boolean; source?: string | null } | null,
  isLoadingReport: false,
  isHistoryTrendOpen: false,
  stockHistoryItems: [] as HistoryItem[],
  stockHistoryTotal: 0,
  stockHistoryPage: 1,
  stockHistoryHasMore: false,
  isLoadingStockHistory: false,
  isLoadingMoreStockHistory: false,
  stockHistoryError: null as ParsedApiError | null,
  stockHistoryFilters: {
    range: 'all' as StockHistoryRange,
    model: 'all',
    sort: 'desc' as const,
  },
  activeTasks: [] as TaskInfo[],
  markdownDrawerOpen: false,
  stockBarItems: getInitialViewedPoolStocks(),
  poolBarItems: getInitialViewedPoolStocks(),
  isLoadingStockBar: false,
  pinnedStocks: getInitialPinnedStocks(),
  consoleNavSeq: 0,
  t0NavSeq: 0,
  consoleTarget: null as ConsoleTarget | null,
  consoleHistory: [] as ConsoleHistoryEntry[],
  dismissedConsoleCode: null as string | null,
};

/** 报告详情缓存（模块级：不进 state，避免每次 set 都新建 Map 触发订阅者重渲染） */
const reportDetailCache = g.__dsa.reportDetailCache || new Map<number, CachedReportDetail>();
g.__dsa.reportDetailCache = reportDetailCache;
/**
 * 正在预取的 recordId → 这次预取的 promise。
 *
 * 为什么存 promise 而不是只存 id：悬停预取和"点开"是**同一份数据**，
 * 只存 id 的话点开那一刻（预取还在飞）读不到缓存，会再发一份请求 —— 用户看到的就是
 * "正在打开报告"的骨架多闪一次（2026-10-16 线上反馈「打开个股有加载问题」）。
 * 存 promise 就能接上那一次请求：等待时间 = 预取的剩余时间，且只打一次接口。
 */
const reportPrefetchInFlight = g.__dsa.reportPrefetchInFlight || new Map<number, Promise<AnalysisReport | null>>();
g.__dsa.reportPrefetchInFlight = reportPrefetchInFlight;

function readCachedReport(recordId: number | undefined): AnalysisReport | null {
  if (recordId === undefined || recordId === null) return null;
  const hit = reportDetailCache.get(recordId);
  if (!hit) return null;
  if (Date.now() - hit.cachedAt > REPORT_CACHE_TTL_MS) {
    reportDetailCache.delete(recordId);
    return null;
  }
  return hit.report;
}

function writeCachedReport(report: AnalysisReport): void {
  const recordId = report.meta?.id;
  if (recordId === undefined || recordId === null) return;
  reportDetailCache.set(recordId, { report, cachedAt: Date.now() });
  // 控制体积：超限时丢掉最早写入的几条
  while (reportDetailCache.size > REPORT_CACHE_LIMIT) {
    const oldest = reportDetailCache.keys().next();
    if (oldest.done) break;
    reportDetailCache.delete(oldest.value);
  }
}

/**
 * 仅供测试：清空报告详情缓存。
 * 缓存是模块级的（跨组件实例存活，正是"点过就秒开"的关键），但也会跨用例存活，
 * 断言"点开会发请求"的用例必须先清一下。
 */
export function __resetReportDetailCache(): void {
  reportDetailCache.clear();
  reportPrefetchInFlight.clear();
}

/**
 * 公共池报告缓存（模块级）：按**股票代码**存池里那份报告。
 *
 * 为什么不复用 reportDetailCache：池报告不是本账户的历史记录（池条目 id 为负），
 * 而"公共池里已经存在的个股"恰恰是本账户**从没看过**的那些票 —— 只有用代码做键，
 * 悬停预取和点开才能落在同一条数据上（点开即上屏，2026-10-17 用户诉求）。
 */
const poolReportCache = g.__dsa.poolReportCache || new Map<string, CachedPoolReport>();
g.__dsa.poolReportCache = poolReportCache;
const poolReportPrefetchInFlight =
  g.__dsa.poolReportPrefetchInFlight || new Map<string, Promise<PoolAnalysisResponse | null>>();
g.__dsa.poolReportPrefetchInFlight = poolReportPrefetchInFlight;

function poolReportCacheKey(code: string | undefined | null): string {
  return String(code ?? '').trim().toUpperCase();
}

function readCachedPoolReport(code: string): PoolAnalysisResponse | null {
  const key = poolReportCacheKey(code);
  if (!key) return null;
  const hit = poolReportCache.get(key);
  if (!hit) return null;
  if (Date.now() - hit.cachedAt > POOL_REPORT_CACHE_TTL_MS) {
    poolReportCache.delete(key);
    return null;
  }
  return hit.response;
}

function writeCachedPoolReport(code: string, response: PoolAnalysisResponse): void {
  const key = poolReportCacheKey(code) || poolReportCacheKey(response.code);
  if (!key) return;
  poolReportCache.set(key, { response, cachedAt: Date.now() });
  // 控制体积：超限时丢掉最早写入的几条
  while (poolReportCache.size > POOL_REPORT_CACHE_LIMIT) {
    const oldest = poolReportCache.keys().next();
    if (oldest.done) break;
    poolReportCache.delete(oldest.value);
  }
}

/**
 * 仅供测试：清空公共池报告缓存。
 * 与 __resetReportDetailCache 同理 —— 缓存是模块级的（正是"悬停过就秒开"的关键），
 * 但会跨用例存活，断言"点开会发请求"的用例必须先清一下。
 */
export function __resetPoolReportCache(): void {
  poolReportCache.clear();
  poolReportPrefetchInFlight.clear();
}

function buildHistoryParams(page: number) {
  return {
    startDate: getRecentStartDate(30),
    endDate: getTodayInShanghai(),
    page,
    limit: PAGE_SIZE,
  };
}

function buildMarketReviewHistoryParams(page: number) {
  return {
    stockCode: MARKET_REVIEW_HISTORY_CODE,
    reportType: 'market_review' as const,
    page,
    limit: MARKET_REVIEW_HISTORY_PAGE_SIZE,
  };
}

function buildStockHistoryParams(stockCode: string, page: number, filters: StockHistoryFilters) {
  const params: {
    stockCode: string;
    reportType?: 'market_review';
    startDate?: string;
    endDate?: string;
    page: number;
    limit: number;
  } = {
    stockCode,
    page,
    limit: STOCK_HISTORY_PAGE_SIZE,
  };

  if (stockCode === MARKET_REVIEW_HISTORY_CODE) {
    params.reportType = 'market_review';
  }

  if (filters.range === '30d') {
    params.startDate = getRecentStartDate(30);
    params.endDate = getTodayInShanghai();
  } else if (filters.range === '90d') {
    params.startDate = getRecentStartDate(90);
    params.endDate = getTodayInShanghai();
  }

  return params;
}

function reportToHistoryItem(report: AnalysisReport): HistoryItem | null {
  if (report.meta.id === undefined) {
    return null;
  }

  return {
    id: report.meta.id,
    queryId: report.meta.queryId,
    stockCode: report.meta.stockCode,
    stockName: report.meta.stockName,
    reportType: report.meta.reportType,
    trendPrediction: report.summary.trendPrediction,
    analysisSummary: report.summary.analysisSummary,
    sentimentScore: report.summary.sentimentScore,
    operationAdvice: report.summary.operationAdvice,
    action: report.summary.action,
    actionLabel: report.summary.actionLabel,
    currentPrice: report.meta.currentPrice,
    changePct: report.meta.changePct,
    modelUsed: report.meta.modelUsed,
    createdAt: report.meta.createdAt,
  };
}

function normalizeSelectedReport(report: AnalysisReport): AnalysisReport {
  if (report.meta.reportType !== 'market_review' || report.meta.stockCode) {
    return report;
  }
  return {
    ...report,
    meta: {
      ...report.meta,
      stockCode: MARKET_REVIEW_HISTORY_CODE,
    },
  };
}

function normalizeStockCodeKey(stockCode: string | undefined): string {
  const trimmed = (stockCode ?? '').trim();
  return trimmed ? normalizeStockCode(trimmed).toUpperCase() : '';
}

function queueCompletedTaskSelection(
  stockCode: string | undefined,
  selectedReport: AnalysisReport | null,
): void {
  const key = normalizeStockCodeKey(stockCode);
  if (key) {
    pendingCompletedTaskSelectionKeys.set(key, {
      manualSelectionSeq: manualSelectionRequestSeq,
      selectedReportId: selectedReport?.meta.id,
    });
  }
}

function consumeCompletedTaskSelection(items: HistoryItem[], selectedReport: AnalysisReport | null): HistoryItem | undefined {
  if (pendingCompletedTaskSelectionKeys.size === 0) {
    return undefined;
  }
  if (manualSelectionRequestId !== 0) {
    pendingCompletedTaskSelectionKeys.clear();
    return undefined;
  }

  if (selectedReport?.meta.reportType === 'market_review') {
    pendingCompletedTaskSelectionKeys.clear();
    return undefined;
  }

  if (selectedReport) {
    const selectedStockCode = normalizeStockCodeKey(selectedReport.meta.stockCode);
    const pendingSelectionIntent = selectedStockCode
      ? pendingCompletedTaskSelectionKeys.get(selectedStockCode)
      : undefined;
    if (!selectedStockCode || pendingSelectionIntent === undefined) {
      pendingCompletedTaskSelectionKeys.clear();
      return undefined;
    }
    if (pendingSelectionIntent.manualSelectionSeq !== manualSelectionRequestSeq) {
      pendingCompletedTaskSelectionKeys.clear();
      return undefined;
    }
    if (pendingSelectionIntent.selectedReportId !== selectedReport.meta.id) {
      pendingCompletedTaskSelectionKeys.clear();
      return undefined;
    }

    for (const key of Array.from(pendingCompletedTaskSelectionKeys.keys())) {
      if (key !== selectedStockCode) {
        pendingCompletedTaskSelectionKeys.delete(key);
      }
    }

    const latestItem = items.find(
      (item) =>
        item.reportType !== 'market_review' &&
        normalizeStockCodeKey(item.stockCode) === selectedStockCode,
    );
    if (latestItem) {
      pendingCompletedTaskSelectionKeys.delete(selectedStockCode);
    }
    return latestItem;
  }

  const latestItem = items.find((item) => {
    if (item.reportType === 'market_review') {
      return false;
    }
    const stockCode = normalizeStockCodeKey(item.stockCode);
    const pendingSelectionIntent = pendingCompletedTaskSelectionKeys.get(stockCode);
    return stockCode.length > 0 && pendingSelectionIntent?.manualSelectionSeq === manualSelectionRequestSeq;
  });
  if (latestItem) {
    pendingCompletedTaskSelectionKeys.clear();
  }
  return latestItem;
}

function isDateInHistoryRange(createdAt: string | undefined, range: StockHistoryRange): boolean {
  if (range === 'all') {
    return true;
  }
  if (!createdAt) {
    return false;
  }

  const reportDate = createdAt.slice(0, 10);
  const startDate = range === '30d' ? getRecentStartDate(30) : getRecentStartDate(90);
  const endDate = getTodayInShanghai();

  return reportDate >= startDate && reportDate <= endDate;
}

function includeSelectedReport(
  items: HistoryItem[],
  report: AnalysisReport,
  range: StockHistoryRange,
): HistoryItem[] {
  const current = reportToHistoryItem(report);
  if (!current || !isDateInHistoryRange(current.createdAt, range) || items.some((item) => item.id === current.id)) {
    return items;
  }
  return [current, ...items];
}

function dedupeHistoryItems(items: HistoryItem[]): HistoryItem[] {
  const seen = new Set<number>();
  return items.filter((item) => {
    if (seen.has(item.id)) {
      return false;
    }
    seen.add(item.id);
    return true;
  });
}

function resetStockHistoryState(set: (partial: Partial<StockPoolState>) => void) {
  set({
    stockHistoryItems: [],
    stockHistoryTotal: 0,
    stockHistoryPage: 1,
    stockHistoryHasMore: false,
    isLoadingStockHistory: false,
    isLoadingMoreStockHistory: false,
    stockHistoryError: null,
  });
}

async function fetchStockHistory(
  get: () => StockPoolState,
  set: (partial: Partial<StockPoolState>) => void,
  options: { reset?: boolean } = {},
): Promise<HistoryListResponse | null> {
  const { reset = true } = options;
  const state = get();
  const report = state.selectedReport;

  if (!report || !report.meta.stockCode) {
    resetStockHistoryState(set);
    set({
      isHistoryTrendOpen: false,
    });
    return null;
  }

  const page = reset ? 1 : state.stockHistoryPage + 1;
  const requestId = ++stockHistoryRequestSeq;
  set(
    reset
      ? { isLoadingStockHistory: true, isLoadingMoreStockHistory: false, stockHistoryError: null }
      : { isLoadingMoreStockHistory: true, stockHistoryError: null },
  );

  try {
    const response = await historyApi.getList(
      buildStockHistoryParams(report.meta.stockCode, page, state.stockHistoryFilters),
    );
    if (requestId !== stockHistoryRequestSeq) {
      return null;
    }

    const nextItems = reset
      ? dedupeHistoryItems(includeSelectedReport(response.items, report, state.stockHistoryFilters.range))
      : dedupeHistoryItems([...get().stockHistoryItems, ...response.items]);
    const nextTotal = Math.max(response.total, nextItems.length);
    set({
      stockHistoryItems: nextItems,
      stockHistoryTotal: nextTotal,
      stockHistoryPage: page,
      stockHistoryHasMore: nextItems.length < nextTotal,
    });
    return response;
  } catch (error) {
    if (requestId !== stockHistoryRequestSeq) {
      return null;
    }
    set({ stockHistoryError: getParsedApiError(error) });
    return null;
  } finally {
    if (requestId === stockHistoryRequestSeq) {
      set({
        isLoadingStockHistory: false,
        isLoadingMoreStockHistory: false,
      });
    }
  }
}

async function fetchHistory(
  get: () => StockPoolState,
  set: (partial: Partial<StockPoolState>) => void,
  options: FetchHistoryOptions = {},
): Promise<HistoryListResponse | null> {
  const {
    autoSelectFirst = false,
    reset = true,
    silent = false,
    selectLatestForStockCode,
  } = options;
  const currentState = get();
  const page = reset ? 1 : currentState.currentPage + 1;
  if (reset) {
    queueCompletedTaskSelection(selectLatestForStockCode, currentState.selectedReport);
  }
  const requestId = ++historyRequestSeq;

  if (!silent) {
    set(
      reset
        ? { isLoadingHistory: true, isLoadingMore: false, currentPage: 1 }
        : { isLoadingMore: true },
    );
  }

  try {
    const response = await historyApi.getList(buildHistoryParams(page));
    if (requestId !== historyRequestSeq) {
      return null;
    }

    if (silent && reset) {
      const existingItems = get().historyItems;
      const responseIds = new Set(response.items.map((item) => item.id));
      const remainingOldItems = existingItems.filter((item) => !responseIds.has(item.id));
      
      set({ historyItems: [...response.items, ...remainingOldItems] });
    } else if (reset) {
      set({
        historyItems: response.items,
        currentPage: 1,
      });
    } else {
      set({
        historyItems: [...get().historyItems, ...response.items],
        currentPage: page,
      });
    }

    if (!silent) {
      const totalLoaded = reset ? response.items.length : get().historyItems.length;
      set({ hasMore: totalLoaded < response.total });
    }

    const visibleIds = new Set(get().historyItems.map((item) => item.id));
    set({
      selectedHistoryIds: get().selectedHistoryIds.filter((id) => visibleIds.has(id)),
    });

    if (reset) {
      const latestCompletedTaskItem = consumeCompletedTaskSelection(response.items, get().selectedReport);
      const selectedReport = get().selectedReport;
      if (latestCompletedTaskItem && latestCompletedTaskItem.id !== selectedReport?.meta.id) {
        await get().selectHistoryItem(latestCompletedTaskItem.id, false);
      } else if (autoSelectFirst && response.items.length > 0 && !selectedReport) {
        await get().selectHistoryItem(response.items[0].id, false);
      }
    }

    return response;
  } catch (error) {
    if (requestId !== historyRequestSeq) {
      return null;
    }
    set({ error: getParsedApiError(error) });
    return null;
  } finally {
    if (requestId === historyRequestSeq) {
      set({
        isLoadingHistory: false,
        isLoadingMore: false,
      });
    }
  }
}

async function fetchMarketReviewHistory(
  get: () => StockPoolState,
  set: (partial: Partial<StockPoolState>) => void,
  options: FetchHistoryOptions = {},
): Promise<HistoryListResponse | null> {
  const { reset = true, silent = false } = options;
  const currentState = get();
  const page = reset ? 1 : currentState.marketReviewHistoryPage + 1;
  const requestId = ++marketReviewHistoryRequestSeq;

  if (!silent) {
    set(
      reset
        ? { isLoadingMarketReviewHistory: true, isLoadingMoreMarketReviewHistory: false, marketReviewHistoryPage: 1 }
        : { isLoadingMoreMarketReviewHistory: true },
    );
  }

  try {
    const response = await historyApi.getList(buildMarketReviewHistoryParams(page));
    if (requestId !== marketReviewHistoryRequestSeq) {
      return null;
    }

    if (silent && reset) {
      const existingItems = get().marketReviewHistoryItems;
      const responseIds = new Set(response.items.map((item) => item.id));
      const remainingOldItems = existingItems.filter((item) => !responseIds.has(item.id));
      
      set({ marketReviewHistoryItems: [...response.items, ...remainingOldItems] });
    } else if (reset) {
      set({
        marketReviewHistoryItems: response.items,
        marketReviewHistoryPage: 1,
      });
    } else {
      set({
        marketReviewHistoryItems: dedupeHistoryItems([...get().marketReviewHistoryItems, ...response.items]),
        marketReviewHistoryPage: page,
      });
    }

    const totalLoaded = reset ? response.items.length : get().marketReviewHistoryItems.length;
    set({ marketReviewHistoryHasMore: totalLoaded < response.total });

    const visibleIds = new Set(get().marketReviewHistoryItems.map((item) => item.id));
    set({
      selectedMarketReviewHistoryIds: get().selectedMarketReviewHistoryIds.filter((id) => visibleIds.has(id)),
    });

    return response;
  } catch (error) {
    if (requestId !== marketReviewHistoryRequestSeq) {
      return null;
    }
    set({ error: getParsedApiError(error) });
    return null;
  } finally {
    if (requestId === marketReviewHistoryRequestSeq) {
      set({
        isLoadingMarketReviewHistory: false,
        isLoadingMoreMarketReviewHistory: false,
      });
    }
  }
}

export const useStockPoolStore = create<StockPoolState>((set, get) => ({
  ...initialState,

  markConsoleNav: () => set((state) => ({ consoleNavSeq: state.consoleNavSeq + 1 })),
  consumeConsoleNav: () => set({ consoleNavSeq: 0 }),

  markT0Nav: () => set((state) => ({ t0NavSeq: state.t0NavSeq + 1 })),
  consumeT0Nav: () => set({ t0NavSeq: 0 }),

  openConsoleForStock: (target) => {
    const code = (target.code || '').trim().toUpperCase();
    if (!code) return;
    set((state) => ({
      consoleTarget: {
        code,
        name: target.name?.trim() || undefined,
        recordId: target.recordId,
        analyzing: target.analyzing ?? false,
        startedAt: Date.now(),
      },
      // 与个股点击同一条滚动链路：立刻把控制台滚进视野（不等报告 / 不等分析任务）
      consoleNavSeq: state.consoleNavSeq + 1,
      consoleHistory: pushConsoleHistory(state.consoleHistory, { code, name: target.name }),
      dismissedConsoleCode: null,
    }));
  },

  clearConsoleTarget: () => set({ consoleTarget: null }),

  recordConsoleHistory: (entry) => {
    set((state) => {
      const next = pushConsoleHistory(state.consoleHistory, entry);
      return next === state.consoleHistory ? {} : { consoleHistory: next };
    });
  },

  removeConsoleHistory: (code) => {
    if (!(code || '').trim()) return;
    set((state) => ({
      consoleHistory: state.consoleHistory.filter((item) => !areStockCodesEquivalent(item.code, code)),
    }));
  },

  dismissConsoleHistory: (code) => {
    if (!(code || '').trim()) return;
    set((state) => ({
      consoleHistory: state.consoleHistory.filter((item) => !areStockCodesEquivalent(item.code, code)),
      dismissedConsoleCode: normalizeStockCode(code).toUpperCase(),
    }));
  },

  prefetchHistoryDetail: (recordId) => {
    if (recordId === undefined || recordId === null) return;
    // 池条目（id 为负）不是本账户的历史记录：`/history/{id}` 必然 404，别去预取
    if (recordId <= 0) return;
    if (readCachedReport(recordId) || reportPrefetchInFlight.has(recordId)) return;
    const pending = historyApi
      .getDetail(recordId)
      .then((report) => {
        const normalized = normalizeSelectedReport(report);
        writeCachedReport(normalized);
        return normalized;
      })
      .catch(() => {
        /* 预取失败无所谓：真正点开时会再取一次 */
        return null;
      })
      .finally(() => {
        reportPrefetchInFlight.delete(recordId);
      });
    reportPrefetchInFlight.set(recordId, pending);
  },

  prefetchPoolReport: (code) => {
    const key = poolReportCacheKey(code);
    if (!key) return;
    if (readCachedPoolReport(key) || poolReportPrefetchInFlight.has(key)) return;
    // 池里没有这只票（available=false）也缓存：悬停一排票时不再反复打接口
    const pending = poolAnalysisApi
      .get(key)
      .then((response) => {
        writeCachedPoolReport(key, response);
        return response;
      })
      .catch(() => null)
      .finally(() => {
        poolReportPrefetchInFlight.delete(key);
      });
    poolReportPrefetchInFlight.set(key, pending);
  },

  loadPoolReport: async (code) => {
    const key = poolReportCacheKey(code);
    if (!key) return null;
    const cached = readCachedPoolReport(key);
    if (cached) return cached;
    const inflight = poolReportPrefetchInFlight.get(key);
    if (inflight) return inflight;
    // 没有缓存也没有在途请求：发起一次，并把这次请求返回给调用方（只打一次接口）
    get().prefetchPoolReport(key);
    return poolReportPrefetchInFlight.get(key) ?? null;
  },

  setQuery: (query) => {
    set({
      query,
      selectionSource: 'manual',
      inputError: undefined,
      duplicateError: null,
    });
  },

  clearError: () => set({ error: null }),

  clearInlineMessages: () => set({ inputError: undefined, duplicateError: null }),

  setNotify: (notify) => set({ notify }),

  openMarkdownDrawer: () => set({ markdownDrawerOpen: true }),

  closeMarkdownDrawer: () => set({ markdownDrawerOpen: false }),

  openHistoryTrend: async () => {
    if (!get().selectedReport || !get().selectedReport?.meta.stockCode) {
      return;
    }
    set({ isHistoryTrendOpen: true });
    await fetchStockHistory(get, set, { reset: true });
  },

  closeHistoryTrend: () => {
    stockHistoryRequestSeq += 1;
    resetStockHistoryState(set);
    set({
      isHistoryTrendOpen: false,
    });
  },

  clearHistoryTrend: () => {
    set({
      isHistoryTrendOpen: false,
      stockHistoryItems: [],
      stockHistoryPage: 1,
      stockHistoryTotal: 0,
      stockHistoryHasMore: false,
      stockHistoryError: null,
    });
  },

  setStockHistoryRange: async (range) => {
    set({
      stockHistoryFilters: {
        ...get().stockHistoryFilters,
        range,
      },
    });
    if (get().isHistoryTrendOpen) {
      await fetchStockHistory(get, set, { reset: true });
    }
  },

  loadMoreStockHistory: async () => {
    const state = get();
    if (!state.isHistoryTrendOpen || state.isLoadingMoreStockHistory || !state.stockHistoryHasMore) {
      return;
    }
    await fetchStockHistory(get, set, { reset: false });
  },

  loadInitialHistory: async () => {
    await fetchHistory(get, set, { autoSelectFirst: true, reset: true });
  },

  refreshHistory: async (silent = false) => {
    await fetchHistory(get, set, { reset: true, silent });
  },

  refreshHistoryForCompletedTask: async (task) => {
    await fetchHistory(get, set, {
      reset: true,
      silent: true,
      selectLatestForStockCode: task.reportType === 'market_review' ? undefined : task.stockCode,
    });
  },

  loadMoreHistory: async () => {
    const state = get();
    if (state.isLoadingMore || !state.hasMore) {
      return;
    }
    await fetchHistory(get, set, { reset: false });
  },

  loadMarketReviewHistory: async () => {
    await fetchMarketReviewHistory(get, set, { reset: true });
  },

  refreshMarketReviewHistory: async (silent = false) => {
    await fetchMarketReviewHistory(get, set, { reset: true, silent });
  },

  loadMoreMarketReviewHistory: async () => {
    const state = get();
    if (state.isLoadingMoreMarketReviewHistory || !state.marketReviewHistoryHasMore) {
      return;
    }
    await fetchMarketReviewHistory(get, set, { reset: false });
  },

  showPoolReport: (report, poolMeta = null) => {
    // 作废在途请求：池报告已经就绪，不需要再等任何加载/选择（否则旧请求回来会覆盖屏幕）
    manualSelectionRequestSeq += 1;
    reportRequestSeq += 1;
    // 点开即入「个股栏」：池列表只取最新 N 只，刚点开的这只随时可能被挤出榜单，
    // 右边有报告、左边列表里找不到就是用户 2026-10-16 反馈的那个"对不上号"。
    const poolItem = poolBarItemFromReport(report, poolMeta);
    set((state) => ({
      selectedReport: report,
      poolReport: poolMeta,
      consoleTarget: null,
      consoleHistory: pushConsoleHistory(state.consoleHistory, {
        code: report.meta.stockCode,
        name: report.meta.stockName,
      }),
      dismissedConsoleCode: null,
      error: null,
      isLoadingReport: false,
      ...(poolItem
        ? {
            poolBarItems: upsertPoolBarItem(state.poolBarItems, poolItem),
            stockBarItems: upsertPoolBarItem(state.stockBarItems, poolItem),
          }
        : {}),
    }));
    if (poolItem) {
      rememberViewedPoolStock(poolItem);
    }
    if (report.meta.stockCode && get().isHistoryTrendOpen) {
      void fetchStockHistory(get, set, { reset: true });
    }
  },

  selectHistoryItem: async (recordId, isUserInitiated = true) => {
    const requestId = ++reportRequestSeq;
    if (isUserInitiated) {
      manualSelectionRequestSeq += 1;
      manualSelectionRequestId = requestId;
    }
    const currentReportId = get().selectedReport?.meta.id;
    // 换成另一条记录时也要给出加载态：旧实现只在"当前没有任何报告"时置 loading，
    // 于是切个股期间屏幕上一直是上一只的报告，看起来像"点了没反应"。
    const shouldShowInitialLoading = !get().selectedReport || currentReportId !== recordId;

    if (shouldShowInitialLoading) {
      set({ isLoadingReport: true });
    }

    // 命中缓存（含悬停预取）→ 立刻上屏，不再等网络
    const cached = readCachedReport(recordId);
    if (cached && requestId === reportRequestSeq) {
      set({
        selectedReport: cached,
        poolReport: null,
        error: null,
        isLoadingReport: false,
        consoleTarget: null,
      });
      if (!cached.meta.stockCode) {
        stockHistoryRequestSeq += 1;
        resetStockHistoryState(set);
        set({ isHistoryTrendOpen: false });
        return;
      }
      if (get().isHistoryTrendOpen) {
        await fetchStockHistory(get, set, { reset: true });
      }
      return;
    }

    try {
      // 悬停/触摸时可能已经在预取同一条：接上那次请求，而不是再发一份
      // （否则预取还没回来就点开 → 缓存未命中 → 又发一次，用户的等待时间凭空翻倍）
      const prefetched = reportPrefetchInFlight.get(recordId);
      const raw = (prefetched ? await prefetched : null) ?? (await historyApi.getDetail(recordId));
      const report = normalizeSelectedReport(raw);
      if (requestId !== reportRequestSeq) {
        return;
      }

      set({
        selectedReport: report,
        poolReport: null,
        error: null,
        isLoadingReport: false,
        // 报告已就位：撤掉乐观态，交给真实报告渲染
        consoleTarget: null,
      });
      writeCachedReport(report);

      if (!report.meta.stockCode) {
        stockHistoryRequestSeq += 1;
        resetStockHistoryState(set);
        set({ isHistoryTrendOpen: false });
        return;
      }

      if (get().isHistoryTrendOpen) {
        await fetchStockHistory(get, set, { reset: true });
      }
    } catch (error) {
      if (requestId !== reportRequestSeq) {
        return;
      }

      set({
        error: getParsedApiError(error),
        isLoadingReport: false,
      });
    } finally {
      if (isUserInitiated && manualSelectionRequestId === requestId) {
        manualSelectionRequestId = 0;
      }
    }
  },

  toggleHistorySelection: (recordId) => {
    const selected = new Set(get().selectedHistoryIds);
    if (selected.has(recordId)) {
      selected.delete(recordId);
    } else {
      selected.add(recordId);
    }

    set({ selectedHistoryIds: Array.from(selected) });
  },

  toggleSelectAllVisible: () => {
    const visibleIds = get().historyItems.map((item) => item.id);
    const selectedIds = get().selectedHistoryIds;
    const visibleSet = new Set(visibleIds);
    const allSelected = visibleIds.length > 0 && visibleIds.every((id) => selectedIds.includes(id));

    set({
      selectedHistoryIds: allSelected
        ? selectedIds.filter((id) => !visibleSet.has(id))
        : Array.from(new Set([...selectedIds, ...visibleIds])),
    });
  },

  deleteSelectedHistory: async () => {
    const state = get();
    const recordIds = Array.from(new Set(state.selectedHistoryIds));
    if (recordIds.length === 0 || state.isDeletingHistory) {
      return;
    }

    set({ isDeletingHistory: true });
    try {
      await historyApi.deleteRecords(recordIds);

      const deletedIds = new Set(recordIds);
      const selectedWasDeleted = state.selectedReport?.meta.id !== undefined
        && deletedIds.has(state.selectedReport.meta.id);

      set({ selectedHistoryIds: [] });

      const freshPage = await fetchHistory(get, set, { reset: true });

      if (selectedWasDeleted) {
        const nextItem = freshPage?.items?.[0];
        if (nextItem) {
          await get().selectHistoryItem(nextItem.id, false);
        } else {
          stockHistoryRequestSeq += 1;
          resetStockHistoryState(set);
          set({
            isHistoryTrendOpen: false,
            selectedReport: null,
          });
        }
      }
    } catch (error) {
      set({ error: getParsedApiError(error) });
    } finally {
      set({ isDeletingHistory: false });
    }
  },

  toggleMarketReviewHistorySelection: (recordId) => {
    const selected = new Set(get().selectedMarketReviewHistoryIds);
    if (selected.has(recordId)) {
      selected.delete(recordId);
    } else {
      selected.add(recordId);
    }

    set({ selectedMarketReviewHistoryIds: Array.from(selected) });
  },

  toggleSelectAllVisibleMarketReviewHistory: () => {
    const visibleIds = get().marketReviewHistoryItems.map((item) => item.id);
    const selectedIds = get().selectedMarketReviewHistoryIds;
    const visibleSet = new Set(visibleIds);
    const allSelected = visibleIds.length > 0 && visibleIds.every((id) => selectedIds.includes(id));

    set({
      selectedMarketReviewHistoryIds: allSelected
        ? selectedIds.filter((id) => !visibleSet.has(id))
        : Array.from(new Set([...selectedIds, ...visibleIds])),
    });
  },

  deleteSelectedMarketReviewHistory: async () => {
    const state = get();
    const recordIds = Array.from(new Set(state.selectedMarketReviewHistoryIds));
    if (recordIds.length === 0 || state.isDeletingMarketReviewHistory) {
      return;
    }

    set({ isDeletingMarketReviewHistory: true });
    try {
      await historyApi.deleteRecords(recordIds);

      const deletedIds = new Set(recordIds);
      const selectedWasDeleted = state.selectedReport?.meta.id !== undefined
        && state.selectedReport.meta.reportType === 'market_review'
        && deletedIds.has(state.selectedReport.meta.id);

      set({ selectedMarketReviewHistoryIds: [] });

      const freshPage = await fetchMarketReviewHistory(get, set, { reset: true });

      if (selectedWasDeleted) {
        const nextItem = freshPage?.items?.[0];
        if (nextItem) {
          await get().selectHistoryItem(nextItem.id, false);
        } else {
          set({ selectedReport: null });
        }
      }
    } catch (error) {
      set({ error: getParsedApiError(error) });
    } finally {
      set({ isDeletingMarketReviewHistory: false });
    }
  },

  submitAnalysis: async (options) => {
    const state = get();
    const rawStockCode = options?.stockCode ?? state.query;
    const stockCodeInput = rawStockCode.trim();
    const stockName = options?.stockName;
    const selectionSource = options?.selectionSource ?? state.selectionSource;
    const originalQuery = (options?.originalQuery ?? state.query).trim();
    const notify = options?.notify ?? state.notify;
    const forceRefresh = options?.forceRefresh ?? false;
    const skills = options?.skills;

    if (!stockCodeInput) {
      set({ inputError: '请输入股票代码', duplicateError: null });
      return;
    }

    if (selectionSource !== 'autocomplete' && isObviouslyInvalidStockQuery(stockCodeInput)) {
      set({ inputError: '请输入有效的股票代码或股票名称', duplicateError: null });
      return;
    }

    let normalizedStockCode = stockCodeInput;
    if (selectionSource === 'autocomplete' || looksLikeStockCode(stockCodeInput)) {
      const { valid, message, normalized } = validateStockCode(stockCodeInput);
      if (!valid) {
        set({ inputError: message, duplicateError: null });
        return;
      }
      normalizedStockCode = normalized;
    }

    // 拦截：如果在历史列表中已存在且未强制刷新，直接选中即可
    if (!forceRefresh) {
      const existingItem = state.historyItems.find(
        (i) => i.stockCode !== 'MARKET' && areStockCodesEquivalent(i.stockCode, normalizedStockCode)
      );
      if (existingItem && existingItem.id > 0) {
        await state.selectHistoryItem(existingItem.id);
        set({
          query: '',
          selectionSource: 'manual',
          inputError: undefined,
          duplicateError: null,
          error: null,
        });
        return;
      }
    }

    set((prev) => ({
      inputError: undefined,
      duplicateError: null,
      error: null,
      isAnalyzing: true,
      // 提交分析的瞬间就把控制台切到这个标的：用户立刻看到"正在分析 <名称/代码>"，
      // 而不是继续盯着上一只的报告或空态等任务跑完。
      consoleTarget: {
        code: normalizedStockCode.toUpperCase(),
        name: stockName?.trim() || undefined,
        analyzing: true,
        startedAt: Date.now(),
      },
      consoleNavSeq: prev.consoleNavSeq + 1,
      consoleHistory: pushConsoleHistory(prev.consoleHistory, {
        code: normalizedStockCode,
        name: stockName,
      }),
      dismissedConsoleCode: null,
    }));

    const requestId = ++analyzeRequestSeq;
    try {
      await analysisApi.analyzeAsync({
        stockCode: normalizedStockCode,
        reportType: 'detailed',
        stockName,
        originalQuery: originalQuery || stockCodeInput,
        selectionSource,
        notify,
        forceRefresh,
        skills,
        ...(options?.reportLanguage !== undefined && { reportLanguage: options.reportLanguage }),
      });

      if (requestId !== analyzeRequestSeq) {
        return;
      }

      set({
        query: '',
        selectionSource: 'manual',
      });
    } catch (error) {
      if (requestId !== analyzeRequestSeq) {
        return;
      }

      if (error instanceof DuplicateTaskError) {
        // 该股已有进行中的分析任务：登记「任务完成后自动打开控制台」意图，
        // 任务完成触发的 history 刷新会消费该意图并自动选中最新报告
        // （与正常提交路径行为一致，避免 409 后任务完成却不打开）。
        await fetchHistory(get, set, {
          reset: true,
          silent: true,
          selectLatestForStockCode: error.stockCode,
        });
        set({
          duplicateError: `股票 ${error.stockCode} 正在分析中，完成后将自动打开`,
        });
        return;
      }

      // 提交失败：撤掉"正在分析"乐观态，别让控制台一直挂着分析中
      set({ error: getParsedApiError(error), consoleTarget: null });
    } finally {
      if (requestId === analyzeRequestSeq) {
        set({ isAnalyzing: false });
      }
    }
  },

  syncTaskCreated: (task) => {
    if (dismissedTaskIds.has(task.taskId)) {
      return;
    }
    if (get().activeTasks.some((item) => item.taskId === task.taskId)) {
      return;
    }
    activeTaskLocalRevision += 1;
    set({ activeTasks: [...get().activeTasks, task] });
  },

  syncTaskUpdated: (task) => {
    if (dismissedTaskIds.has(task.taskId)) {
      return;
    }
    const nextTasks = [...get().activeTasks];
    const index = nextTasks.findIndex((item) => item.taskId === task.taskId);
    if (index >= 0) {
      nextTasks[index] = task;
      activeTaskLocalRevision += 1;
      set({ activeTasks: nextTasks });
    }
  },

  syncTaskFailed: (task) => {
    get().syncTaskUpdated(task);
    set({ error: getParsedApiError(task.error || '分析失败') });
  },

  refreshActiveTasks: async () => {
    const requestId = ++activeTaskRequestSeq;
    const localRevisionAtRequest = activeTaskLocalRevision;
    try {
      const response = await analysisApi.getTasks({
        status: 'pending,processing,cancel_requested',
        limit: 100,
      });
      if (requestId !== activeTaskRequestSeq) {
        return;
      }

      const remoteTasks = response.tasks.filter(
        (task) => !dismissedTaskIds.has(task.taskId),
      );
      const remoteTaskIds = new Set(remoteTasks.map((task) => task.taskId));
      const remoteTaskById = new Map(remoteTasks.map((task) => [task.taskId, task]));
      const activeTaskCount = response.pending
        + response.processing
        + response.tasks.filter((task) => task.status === 'cancel_requested').length;
      const isCompleteSnapshot = response.tasks.length === activeTaskCount;
      const canPruneLocalTasks = isCompleteSnapshot && activeTaskLocalRevision === localRevisionAtRequest;

      const currentTasks = get().activeTasks;
      const nextTasks = currentTasks
        .filter((task) => !dismissedTaskIds.has(task.taskId))
        .filter((task) => !canPruneLocalTasks || remoteTaskIds.has(task.taskId))
        .map((task) => remoteTaskById.get(task.taskId) ?? task);

      const localTaskIds = new Set(nextTasks.map((task) => task.taskId));
      for (const task of remoteTasks) {
        if (!localTaskIds.has(task.taskId)) {
          nextTasks.push(task);
        }
      }

      const hasActiveTaskChanges = nextTasks.length !== currentTasks.length
        || nextTasks.some((task, index) => task !== currentTasks[index]);
      if (hasActiveTaskChanges) {
        activeTaskLocalRevision += 1;
        set({ activeTasks: nextTasks });
      }
    } catch {
      // Keep the current task panel when reconciliation cannot reach the API.
    }
  },

  removeTask: (taskId) => {
    dismissedTaskIds.add(taskId);
    const currentTasks = get().activeTasks;
    const nextTasks = currentTasks.filter((task) => task.taskId !== taskId);
    if (nextTasks.length !== currentTasks.length) {
      activeTaskLocalRevision += 1;
    }
    set({ activeTasks: nextTasks });
  },

  resetDashboardState: () => {
    historyRequestSeq += 1;
    marketReviewHistoryRequestSeq += 1;
    stockHistoryRequestSeq += 1;
    reportRequestSeq = 0;
    analyzeRequestSeq = 0;
    manualSelectionRequestSeq = 0;
    manualSelectionRequestId = 0;
    activeTaskRequestSeq += 1;
    activeTaskLocalRevision += 1;
    dismissedTaskIds.clear();
    pendingCompletedTaskSelectionKeys.clear();
    set({ ...initialState });
  },

  loadStockBar: async () => {
    const state = get();
    if (state.isLoadingStockBar) return;
    set({ isLoadingStockBar: true });
    const ownedKnown = barOwnedCodes(state.stockBarItems);
    const params = { startDate: getRecentStartDate(90), endDate: getTodayInShanghai() };
    const asked = poolRequestCodes(ownedKnown);
    // 同 fetchStockBarAndPool：排序要在全量浏览记录上算，这里也必须拉满后端上限
    const accountPromise = historyApi.getStockBarList({ ...params, limit: STOCK_BAR_FULL_LIMIT }, { silent: true });
    const poolPromise = fetchPoolBarItems(asked);
    let historySettled = false;
    let poolSettled = false;
    let historyApplied = false;
    let poolApplied = false;
    const releaseLoadingWhenUseful = () => {
      if (historyApplied || poolApplied || (historySettled && poolSettled)) {
        set({ isLoadingStockBar: false });
      }
    };

    accountPromise.then((response) => {
      historyApplied = response.items.length > 0;
      set((current) => mergePartialStockBar(current, response.items));
    }).catch(() => undefined).finally(() => {
      historySettled = true;
      releaseLoadingWhenUseful();
    });
    poolPromise.then((poolItems) => {
      poolApplied = poolItems.length > 0;
      set((current) => mergePartialStockBar(current, undefined, poolItems));
    }).catch(() => undefined).finally(() => {
      poolSettled = true;
      releaseLoadingWhenUseful();
    });

    const [accountResult, poolResult] = await Promise.allSettled([
      accountPromise,
      poolPromise,
    ]);
    if (accountResult.status === 'fulfilled' && poolResult.status === 'fulfilled') {
      const response = accountResult.value;
      const ownedFresh = barOwnedCodes(response.items);
      const askedSet = new Set(asked);
      const uncovered = ownedFresh.filter((code) => !askedSet.has(code));
      if (uncovered.length > 0) {
        const supplemental = await fetchPoolBarItems(
          poolRequestCodes([...ownedKnown, ...ownedFresh]),
        );
        set((current) => mergePartialStockBar(current, undefined, supplemental));
      }
    }
    if (!historyApplied && !poolApplied) {
      set((current) => {
        const accountOnlyItems = current.stockBarItems.filter((item) => !item.poolOnly);
        const nextBar = mergeStockBarWithPool(accountOnlyItems, current.poolBarItems);
        return nextBar === current.stockBarItems ? {} : { stockBarItems: nextBar };
      });
    }
    if (get().isLoadingStockBar) {
      set({ isLoadingStockBar: false });
    }
  },

  refreshStockBar: async () => {
    try {
      const { items, poolItems } = await fetchStockBarAndPool(
        barOwnedCodes(get().stockBarItems),
        { startDate: getRecentStartDate(90), endDate: getTodayInShanghai() },
        { silent: true },
      );
      set((current) => {
        const nextPool = rebuildPoolBarItems(current.poolBarItems, poolItems);
        const nextBar = mergeStockBarWithPool(items, nextPool);
        if (nextPool === current.poolBarItems && nextBar === current.stockBarItems) return {};
        return { poolBarItems: nextPool, stockBarItems: nextBar };
      });
    } catch {
      // keep existing items on error
    }
  },

  togglePinStock: (stockCode) => {
    set((state) => {
      const code = normalizeStockCode(stockCode);
      const isPinned = state.pinnedStocks.includes(code);
      const newPinned = isPinned 
        ? state.pinnedStocks.filter(c => c !== code) 
        : [...state.pinnedStocks, code];
      
      try {
        localStorage.setItem('dsa_pinned_stocks', JSON.stringify(newPinned));
      } catch (e) {
        console.error('Failed to save pinned stocks', e);
      }
      
      return { pinnedStocks: newPinned };
    });
  },
}));
