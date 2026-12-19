/**
 * 持仓总览：四个盯盘模块（四价强弱榜 / T+0 / 多股盯盘 / 个股中控台）共用的**唯一**持仓口径。
 *
 * 为什么是 SWR + 固定 key，而不是每个面板各自 `listPositions()`：
 *  - 同一 key 在 SWR 缓存里只有一份数据，所有面板读到的是同一时刻的持仓快照；
 *  - 任何一处下单/改阈值后调用 `mutate`，其余模块在同一帧内同步，不会出现
 *    「榜单显示 1000 股、中控台显示 800 股」这类口径分裂；
 *  - 行情走已有的 `useRealtimeQuotesBatch`（WS 推送 + HTTP 兜底），今日涨跌不再另造取数。
 *
 * 止盈止损不新建表：复用 AlertService 的 `price_cross` 规则（单标的、方向 above/below），
 * 名称前缀 `持仓止损-<code>` / `持仓止盈-<code>` 作为识别与 upsert 依据。
 */
import { useCallback, useMemo, useRef, useState } from 'react';
import useSWR, { mutate as globalMutate } from 'swr';
import { alertsApi } from '../api/alerts';
import { lockedStocksApi } from '../api/lockedStocks';
import { simApi } from '../api/sim';
import { portfolioApi } from '../api/portfolio';
import type { RealtimeQuote } from '../api/kline';
import type { SimAccount, SimPosition } from '../types/sim';
import type { AlertRuleItem, AlertTriggerItem } from '../types/alerts';
import type { PortfolioAccountSnapshot, PortfolioPositionItem } from '../types/portfolio';
import { useRealtimeQuotesBatch } from './useRealtimeQuote';
import { pollIntervalMs } from '../utils/realtime';

/** 持仓止损/止盈规则的名称前缀：单一来源在 holdingBootstrap，止盈止损对话框与初始化共用 */
import { HOLDING_STOP_PREFIX, HOLDING_TAKE_PREFIX } from '../utils/holdingBootstrap';
export { HOLDING_STOP_PREFIX, HOLDING_TAKE_PREFIX };

/** 距阈值 3% 内视为「接近」，用于琥珀色高亮 */
export const HOLDING_NEAR_RATIO = 0.03;

const ALERT_SEEN_STORAGE_PREFIX = 'dsa:holding-alerts-last-seen:';

function readSeenAt(key: string): number {
  try {
    const raw = window.localStorage.getItem(key);
    const value = raw ? Number(raw) : 0;
    return Number.isFinite(value) && value > 0 ? value : 0;
  } catch {
    return 0;
  }
}

function writeSeenAt(key: string, value: number): void {
  try {
    window.localStorage.setItem(key, String(value));
  } catch {
    // localStorage 不可用时退化为「本次会话内已读」，不阻断主流程
  }
}

export type HoldingAlertState = 'normal' | 'near' | 'breach';

/** 持仓来源：模拟账户仓位 / 持仓盯盘里标记的真实买入 */
export type HoldingSource = 'sim' | 'real';

export interface HoldingView {
  /** 来源：决定行内标识文案，以及是否允许走模拟下单 */
  source: HoldingSource;
  /** 真实持仓对应的 locked stock id；模拟持仓为 null */
  lockedStockId: number | null;
  code: string;
  symbol: string;
  name: string;
  quantity: number;
  availableQuantity: number;
  avgCost: number;
  /** 实时价；行情缺失时回落到持仓表里的 lastPrice */
  price: number;
  prevClose: number | null;
  /** 今日涨跌幅（收盘价相对昨收），行情缺失为 null */
  dayChangePct: number | null;
  /** 当日最高价（行情源提供，用于日内冲高回落保护）；行情缺失为 null */
  dayHigh?: number | null;
  /** 成本对应的浮动盈亏（%） */
  pnlPct: number;
  marketValue: number;
  stopLoss: number | null;
  takeProfit: number | null;
  /** 规则 id 即便已停用也返回，用于「重新启用」而不是重复创建 */
  stopRuleId: number | null;
  takeRuleId: number | null;
  stopState: HoldingAlertState;
  takeState: HoldingAlertState;
  /** 两者取更严重的状态，供行高亮/汇总计数使用 */
  alertState: HoldingAlertState;
  /** 是否由 portfolio 账户背书（可平仓/做T/增仓）；lockedStocks 未导入时为 false */
  portfolioBacked: boolean;
  /** portfolio 持仓的标准 symbol（createTrade 回传用），未导入为 null */
  portfolioSymbol: string | null;
  /** portfolio 持仓的市场（cn/hk/...），createTrade 回传用 */
  portfolioMarket: string | null;
  /** lockedStocks 标记买入但 portfolio 尚无该持仓 → 展示「待导入」 */
  pendingImport: boolean;
}

interface HoldingRule {
  id: number;
  price: number;
  enabled: boolean;
}

interface HoldingThresholds {
  stop: HoldingRule | null;
  take: HoldingRule | null;
}

/** 去掉市场后缀/前缀，榜单与持仓的代码才能对上 */
export function normalizeHoldingCode(raw: string | null | undefined): string {
  const text = String(raw ?? '').trim().toUpperCase();
  if (!text) return '';
  const head = text.split('.')[0];
  return head.replace(/^(SH|SZ|BJ|HK)/, '');
}

function readRulePrice(rule: AlertRuleItem): number | null {
  const params = (rule.parameters ?? {}) as Record<string, unknown>;
  const raw = params.price;
  const value = typeof raw === 'number' ? raw : Number(raw);
  return Number.isFinite(value) && value > 0 ? value : null;
}

function buildThresholds(rules: AlertRuleItem[]): Map<string, HoldingThresholds> {
  const map = new Map<string, HoldingThresholds>();
  for (const rule of rules) {
    const name = String(rule.name ?? '');
    const isStop = name.startsWith(HOLDING_STOP_PREFIX);
    const isTake = name.startsWith(HOLDING_TAKE_PREFIX);
    if (!isStop && !isTake) continue;
    const price = readRulePrice(rule);
    if (price == null) continue;
    const code = normalizeHoldingCode(rule.target);
    if (!code) continue;
    const entry = map.get(code) ?? { stop: null, take: null };
    const value: HoldingRule = { id: rule.id, price, enabled: rule.enabled !== false };
    if (isStop) entry.stop = value;
    else entry.take = value;
    map.set(code, entry);
  }
  return map;
}

function solveAlertState(price: number, threshold: number | null, side: 'stop' | 'take'): HoldingAlertState {
  if (!threshold || threshold <= 0 || !Number.isFinite(price) || price <= 0) return 'normal';
  if (side === 'stop') {
    if (price <= threshold) return 'breach';
    return price <= threshold * (1 + HOLDING_NEAR_RATIO) ? 'near' : 'normal';
  }
  if (price >= threshold) return 'breach';
  return price >= threshold * (1 - HOLDING_NEAR_RATIO) ? 'near' : 'normal';
}

function worstState(a: HoldingAlertState, b: HoldingAlertState): HoldingAlertState {
  if (a === 'breach' || b === 'breach') return 'breach';
  if (a === 'near' || b === 'near') return 'near';
  return 'normal';
}

export function quoteForCode(
  quotes: Map<string, RealtimeQuote>,
  code: string,
): RealtimeQuote | undefined {
  if (!code) return undefined;
  const direct = quotes.get(code);
  if (direct) return direct;
  for (const [key, quote] of quotes) {
    if (normalizeHoldingCode(key) === code) return quote;
  }
  return undefined;
}

export interface HoldingsSummary {
  count: number;
  dayChangePct: number | null;
  pnlPct: number | null;
  alertCount: number;
  marketValue: number;
}

/** 按市值加权汇总一组持仓：模拟与真实两段共用同一套口径 */
export function summarizeHoldings(holdings: HoldingView[]): HoldingsSummary {
  const totalValue = holdings.reduce((sum, item) => sum + (item.marketValue || 0), 0);
  const weight = (item: HoldingView) =>
    totalValue > 0 ? (item.marketValue || 0) / totalValue : 1 / Math.max(1, holdings.length);
  const dayParts = holdings.filter((item) => item.dayChangePct != null);
  const dayChangePct = dayParts.length
    ? dayParts.reduce((sum, item) => sum + (item.dayChangePct as number) * weight(item), 0)
    : null;
  const pnlPct = holdings.length
    ? holdings.reduce((sum, item) => sum + item.pnlPct * weight(item), 0)
    : null;
  return {
    count: holdings.length,
    dayChangePct,
    pnlPct,
    alertCount: holdings.filter((item) => item.alertState !== 'normal').length,
    marketValue: totalValue,
  };
}

export interface HoldingsOverview {
  accountId: number | null;
  /** 当前模拟账户（可用资金、总权益），四个面板共用同一份快照 */
  account: SimAccount | null;
  positions: SimPosition[];
  /** 模拟账户持仓（加仓/减仓/卖出的对象） */
  holdings: HoldingView[];
  /** 持仓盯盘（标记买入）里的真实持仓，只读展示与阈值预警，不走模拟下单 */
  realHoldings: HoldingView[];
  /** 模拟 + 真实的合并索引，同一只票两者都有时以模拟持仓为准 */
  byCode: Map<string, HoldingView>;
  loading: boolean;
  error: string | null;
  /** 持仓只数 / 今日加权涨跌 / 加权浮盈 / 触发阈值只数 */
  summary: HoldingsSummary;
  /** 真实持仓的同一套口径 */
  realSummary: HoldingsSummary;
  /** 真实持仓使用的 portfolio 账户快照（总资金/可用现金/市值/已实现盈亏）；尚无账户为 null */
  realAccount: PortfolioAccountSnapshot | null;
  realAccountId: number | null;
  /** 是否已加载到可用的 portfolio 真实账户（false 时引导创建/导入） */
  realAccountReady: boolean;
  refresh: () => Promise<void>;
  thresholds: Map<string, HoldingThresholds>;
  /** 持仓止盈止损规则的最近触发记录（按触发时间倒序，最多 5 条） */
  triggers: AlertTriggerItem[];
  /** 上次查看（本地时间戳）之后新增的触发数 */
  unreadAlertCount: number;
  markAlertsRead: () => void;
}

/**
 * @param accountId 已知账户 id 时直接传入；未传则退回 `simApi.getAccount()` 取当前账户
 */
export function useHoldingsOverview(accountId?: number | null): HoldingsOverview {
  const accountQuery = useSWR('sim-account:current', () => simApi.getAccount(), {
    revalidateOnFocus: false,
    refreshInterval: pollIntervalMs(60_000, 300_000),
  });
  const resolvedAccountId = accountId ?? accountQuery.data?.id ?? null;

  const positionsQuery = useSWR(
    resolvedAccountId == null ? null : ['sim-positions', resolvedAccountId],
    () => simApi.listPositions(resolvedAccountId as number),
    {
      refreshInterval: pollIntervalMs(5_000, 30_000),
      revalidateOnFocus: true,
      keepPreviousData: true,
    },
  );

  const rulesQuery = useSWR(
    'alert-rules:holding-thresholds',
    () => alertsApi.listRules({ alertType: 'price_cross', pageSize: 100 }),
    { refreshInterval: pollIntervalMs(30_000, 120_000), revalidateOnFocus: false },
  );

  /**
   * 真实持仓：来自「持仓盯盘」里标记买入的 active 记录（locked stocks），
   * 与模拟账户仓位是两套口径，不能混算，因此单独取数与汇总。
   */
  const lockedQuery = useSWR(
    'locked-stocks:active',
    async () => {
      const response = await lockedStocksApi.getLockedStocks('active');
      return Array.isArray(response?.data) ? response.data : [];
    },
    { refreshInterval: pollIntervalMs(60_000, 300_000), revalidateOnFocus: true },
  );

  /**
   * 真实持仓的记账与资金口径来自 portfolio 账户引擎：
   * 取首个 active 账户的快照（含实时价），与 lockedStocks 合并展示。
   * 尚无 portfolio 账户时 realAccount 为 null，面板引导创建/导入。
   */
  const realAccountsQuery = useSWR(
    'portfolio-accounts:active',
    () => portfolioApi.getAccounts(false),
    { refreshInterval: pollIntervalMs(120_000, 600_000), revalidateOnFocus: true },
  );
  const realAccountId = realAccountsQuery.data?.accounts?.find((a) => a.isActive)?.id ?? null;
  const realSnapshotQuery = useSWR(
    realAccountId == null ? null : ['portfolio-snapshot', realAccountId],
    () => portfolioApi.getSnapshot({ accountId: realAccountId as number, includeRealtime: true }),
    { refreshInterval: pollIntervalMs(30_000, 120_000), revalidateOnFocus: true, keepPreviousData: true },
  );
  const realAccount: PortfolioAccountSnapshot | null =
    realSnapshotQuery.data?.accounts?.find((a) => a.accountId === realAccountId) ?? null;
  const portfolioPositions = useMemo<PortfolioPositionItem[]>(
    () => realAccount?.positions ?? [],
    [realAccount],
  );

  const positions = useMemo<SimPosition[]>(
    () => (Array.isArray(positionsQuery.data) ? positionsQuery.data : []),
    [positionsQuery.data],
  );
  const thresholds = useMemo(() => {
    const items = rulesQuery.data?.items;
    return buildThresholds(Array.isArray(items) ? items : []);
  }, [rulesQuery.data]);

  const lockedStocks = useMemo(
    () => (Array.isArray(lockedQuery.data) ? lockedQuery.data : []),
    [lockedQuery.data],
  );

  const codes = useMemo(
    () => Array.from(new Set([
      ...positions.map((item) => normalizeHoldingCode(item.symbol)),
      ...lockedStocks.map((item) => normalizeHoldingCode(item.code)),
      ...portfolioPositions.map((item) => normalizeHoldingCode(item.symbol)),
    ].filter(Boolean))),
    [positions, lockedStocks, portfolioPositions],
  );
  const { quotes } = useRealtimeQuotesBatch(codes, { enabled: codes.length > 0 });

  const holdings = useMemo<HoldingView[]>(() => {
    return positions.map((item) => {
      const code = normalizeHoldingCode(item.symbol);
      const quote = quoteForCode(quotes, code);
      const quotePrice = typeof quote?.price === 'number' && quote.price > 0 ? quote.price : null;
      const price = quotePrice ?? item.lastPrice;
      const prevClose = typeof quote?.prevClose === 'number' && quote.prevClose > 0 ? quote.prevClose : null;
      const dayChangePct =
        typeof quote?.changePct === 'number' && Number.isFinite(quote.changePct)
          ? quote.changePct
          : prevClose && price > 0
            ? ((price - prevClose) / prevClose) * 100
            : null;
      const cost = item.avgCost > 0 ? item.avgCost : 0;
      const pnlPct =
        typeof item.pnlPct === 'number' && Number.isFinite(item.pnlPct)
          ? item.pnlPct
          : cost > 0
            ? ((price - cost) / cost) * 100
            : 0;
      const rule = thresholds.get(code) ?? null;
      const stopLoss = rule?.stop?.enabled ? rule.stop.price : null;
      const takeProfit = rule?.take?.enabled ? rule.take.price : null;
      const stopState = solveAlertState(price, stopLoss, 'stop');
      const takeState = solveAlertState(price, takeProfit, 'take');
      return {
        source: 'sim' as const,
        lockedStockId: null,
        code,
        symbol: item.symbol,
        name: item.name || quote?.stockName || item.symbol,
        quantity: item.quantity,
        availableQuantity: item.availableQuantity,
        avgCost: item.avgCost,
        price,
        prevClose,
        dayChangePct,
        dayHigh: typeof quote?.high === 'number' && quote.high > 0 ? quote.high : null,
        pnlPct,
        marketValue: item.marketValue,
        stopLoss,
        takeProfit,
        stopRuleId: rule?.stop?.id ?? null,
        takeRuleId: rule?.take?.id ?? null,
        stopState,
        takeState,
        alertState: worstState(stopState, takeState),
        portfolioBacked: false,
        portfolioSymbol: null,
        portfolioMarket: null,
        pendingImport: false,
      };
    });
  }, [positions, quotes, thresholds]);

  const realHoldings = useMemo<HoldingView[]>(() => {
    type LockedItem = (typeof lockedStocks)[number];
    const result: HoldingView[] = [];
    const seenCodes = new Set<string>();
    const lockedByCode = new Map<string, LockedItem>();
    for (const item of lockedStocks) {
      const code = normalizeHoldingCode(item.code);
      if (code) lockedByCode.set(code, item);
    }

    // 阈值口径统一：优先 AlertService 规则，其次 lockedStocks 自带的止盈止损价
    const resolveThresholds = (code: string, locked: LockedItem | undefined) => {
      const rule = thresholds.get(code) ?? null;
      const stopLoss = rule?.stop?.enabled
        ? rule.stop.price
        : typeof locked?.stop_loss_price === 'number' && locked.stop_loss_price > 0
          ? locked.stop_loss_price
          : null;
      const takeProfit = rule?.take?.enabled
        ? rule.take.price
        : typeof locked?.target_price === 'number' && locked.target_price > 0
          ? locked.target_price
          : null;
      return {
        stopLoss,
        takeProfit,
        stopRuleId: rule?.stop?.id ?? null,
        takeRuleId: rule?.take?.id ?? null,
      };
    };

    const dayChangeFromQuote = (quote: RealtimeQuote | undefined, price: number) => {
      const prevClose = typeof quote?.prevClose === 'number' && quote.prevClose > 0 ? quote.prevClose : null;
      const dayChangePct =
        typeof quote?.changePct === 'number' && Number.isFinite(quote.changePct)
          ? quote.changePct
          : prevClose && price > 0
            ? ((price - prevClose) / prevClose) * 100
            : null;
      return { prevClose, dayChangePct };
    };

    // 1) portfolio 持仓（主口径）：可平仓 / 做T / 增仓
    for (const pos of portfolioPositions) {
      const code = normalizeHoldingCode(pos.symbol);
      if (!code || !(pos.quantity > 0)) continue;
      seenCodes.add(code);
      const quote = quoteForCode(quotes, code);
      const quotePrice = typeof quote?.price === 'number' && quote.price > 0 ? quote.price : null;
      const cost = pos.avgCost > 0 ? pos.avgCost : 0;
      const price = quotePrice ?? (pos.lastPrice > 0 ? pos.lastPrice : cost);
      const { prevClose, dayChangePct } = dayChangeFromQuote(quote, price);
      const pnlPct =
        typeof pos.unrealizedPnlPct === 'number' && Number.isFinite(pos.unrealizedPnlPct)
          ? pos.unrealizedPnlPct
          : cost > 0
            ? ((price - cost) / cost) * 100
            : 0;
      const locked = lockedByCode.get(code);
      const th = resolveThresholds(code, locked);
      const stopState = solveAlertState(price, th.stopLoss, 'stop');
      const takeState = solveAlertState(price, th.takeProfit, 'take');
      result.push({
        source: 'real' as const,
        lockedStockId: locked?.id ?? null,
        code,
        symbol: pos.symbol,
        name: locked?.name || quote?.stockName || pos.symbol,
        quantity: pos.quantity,
        availableQuantity: pos.quantity,
        avgCost: cost,
        price,
        prevClose,
        dayChangePct,
        dayHigh: typeof quote?.high === 'number' && quote.high > 0 ? quote.high : null,
        pnlPct,
        marketValue: price * pos.quantity,
        stopLoss: th.stopLoss,
        takeProfit: th.takeProfit,
        stopRuleId: th.stopRuleId,
        takeRuleId: th.takeRuleId,
        stopState,
        takeState,
        alertState: worstState(stopState, takeState),
        portfolioBacked: true,
        portfolioSymbol: pos.symbol,
        portfolioMarket: pos.market ?? null,
        pendingImport: false,
      });
    }

    // 2) lockedStocks 中 portfolio 尚无的持仓 → 待导入（仍展示数量/成本/预警）
    for (const item of lockedStocks) {
      const code = normalizeHoldingCode(item.code);
      if (!code || seenCodes.has(code)) continue;
      const quote = quoteForCode(quotes, code);
      const quotePrice = typeof quote?.price === 'number' && quote.price > 0 ? quote.price : null;
      const cost = item.buy_price > 0 ? item.buy_price : item.lock_price;
      const price = quotePrice ?? cost;
      const { prevClose, dayChangePct } = dayChangeFromQuote(quote, price);
      const pnlPct = cost > 0 ? ((price - cost) / cost) * 100 : 0;
      const quantity = Number.isFinite(item.volume) ? item.volume : 0;
      const th = resolveThresholds(code, item);
      const stopState = solveAlertState(price, th.stopLoss, 'stop');
      const takeState = solveAlertState(price, th.takeProfit, 'take');
      result.push({
        source: 'real' as const,
        lockedStockId: item.id,
        code,
        symbol: item.code,
        name: item.name || quote?.stockName || item.code,
        quantity,
        availableQuantity: quantity,
        avgCost: cost,
        price,
        prevClose,
        dayChangePct,
        dayHigh: typeof quote?.high === 'number' && quote.high > 0 ? quote.high : null,
        pnlPct,
        marketValue: price * quantity,
        stopLoss: th.stopLoss,
        takeProfit: th.takeProfit,
        stopRuleId: th.stopRuleId,
        takeRuleId: th.takeRuleId,
        stopState,
        takeState,
        alertState: worstState(stopState, takeState),
        portfolioBacked: false,
        portfolioSymbol: null,
        portfolioMarket: null,
        pendingImport: true,
      });
    }

    return result;
  }, [portfolioPositions, lockedStocks, quotes, thresholds]);

  const byCode = useMemo(() => {
    const map = new Map<string, HoldingView>();
    for (const item of realHoldings) map.set(item.code, item);
    // 同一只票同时有模拟与真实持仓时，以模拟持仓为准（快捷交易对象更明确）
    for (const item of holdings) map.set(item.code, item);
    return map;
  }, [holdings, realHoldings]);

  const summary = useMemo(() => summarizeHoldings(holdings), [holdings]);
  const realSummary = useMemo(() => summarizeHoldings(realHoldings), [realHoldings]);

  // ---- 触发提醒：复用 AlertService 的 triggers，不新增后端字段 ----
  const seenKey = `${ALERT_SEEN_STORAGE_PREFIX}${resolvedAccountId ?? 'anon'}`;
  // 首次使用没有历史时间戳时，以「本次挂载时间」为基线，避免把旧触发一次性算成未读
  const mountedAtRef = useRef(Date.now());
  const [seen, setSeen] = useState<{ key: string; at: number }>(() => ({
    key: seenKey,
    at: readSeenAt(seenKey),
  }));
  const storedSeenAt = seen.key === seenKey ? seen.at : readSeenAt(seenKey);
  const seenAt = storedSeenAt > 0 ? storedSeenAt : mountedAtRef.current;

  const ruleIds = useMemo(() => {
    const set = new Set<number>();
    for (const entry of thresholds.values()) {
      if (entry.stop) set.add(entry.stop.id);
      if (entry.take) set.add(entry.take.id);
    }
    return set;
  }, [thresholds]);

  const triggersQuery = useSWR(
    ruleIds.size > 0 ? 'alert-triggers:holding' : null,
    () => alertsApi.listTriggers({ page: 1, pageSize: 50 }),
    { refreshInterval: pollIntervalMs(60_000, 300_000), revalidateOnFocus: false },
  );

  const triggers = useMemo<AlertTriggerItem[]>(() => {
    const items = triggersQuery.data?.items ?? [];
    return items
      .filter((item) => item.ruleId != null && ruleIds.has(item.ruleId))
      .sort((a, b) => Date.parse(b.triggeredAt ?? '') - Date.parse(a.triggeredAt ?? ''))
      .slice(0, 5);
  }, [triggersQuery.data, ruleIds]);

  const unreadAlertCount = useMemo(
    () =>
      triggers.filter((item) => {
        const at = Date.parse(item.triggeredAt ?? '');
        return Number.isFinite(at) && at > seenAt;
      }).length,
    [triggers, seenAt],
  );

  const markAlertsRead = useCallback(() => {
    const now = Date.now();
    setSeen({ key: seenKey, at: now });
    writeSeenAt(seenKey, now);
  }, [seenKey]);

  const refresh = useCallback(async () => {
    const tasks: Promise<unknown>[] = [
      globalMutate('alert-rules:holding-thresholds'),
      globalMutate('alert-triggers:holding'),
      globalMutate('sim-account:current'),
      globalMutate('locked-stocks:active'),
      globalMutate('portfolio-accounts:active'),
    ];
    if (resolvedAccountId != null) {
      tasks.push(globalMutate(['sim-positions', resolvedAccountId]));
    }
    if (realAccountId != null) {
      tasks.push(globalMutate(['portfolio-snapshot', realAccountId]));
    }
    await Promise.all(tasks);
  }, [resolvedAccountId, realAccountId]);

  return {
    accountId: resolvedAccountId,
    account: accountQuery.data ?? null,
    positions,
    holdings,
    realHoldings,
    byCode,
    loading: positionsQuery.isLoading,
    error: positionsQuery.error instanceof Error ? positionsQuery.error.message : null,
    summary,
    realSummary,
    realAccount,
    realAccountId,
    realAccountReady: realAccount != null,
    refresh,
    thresholds,
    triggers,
    unreadAlertCount,
    markAlertsRead,
  };
}
