/**
 * 资金管理模块（主页「T+0 实时监控矩阵」下方独立模块）
 *
 * 需求对应：
 *   1) 实时展示模拟交易个股涨跌：现价 / 涨跌幅 / 成交量（行情走 WS + 自适应轮询）
 *   2) 买入 / 卖出信号提醒：个股、建议价格、建议数量、触发条件
 *   3) 每笔模拟交易盈亏明细：买入成本、当前市值、浮动盈亏（金额 + 百分比）
 *   4) 信号与成交自动同步至「今日预警日志」（stores/alertLogStore，与个股栏共写一份）
 *   5) 预留同花顺交易接口（utils/brokerBridge，仅契约与占位，不做真实下单）
 *   6) 数据实时更新：行情用 useRealtimeQuotesBatch（WS 推送 + 10s 兜底轮询），
 *      账户/持仓/委托/自动操盘状态用 SWR 定时刷新
 *   7) 成交（含部分成交）在「今日风控」弹窗提醒
 *   8) 今日成交明细：无持仓时也展示今日已成交的个股记录（对齐量化模拟交易）
 *   9) 自动 + 人工对齐接入：自动量化操盘（/api/v1/sim/account/auto）的「自动选股候选」
 *      与「已买入个股」统一纳入「持仓盈亏明细」表；成交按 source（auto / manual）
 *      分别统计自动操盘与人工操盘的笔数 / 成交额 / 已实现盈亏，并在成交明细标注来源。
 *
 * 数据口径：全部来自模拟盘 /api/v1/sim（账户、持仓、委托、自动操盘状态）。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import useSWR from 'swr';
import {
  Activity,
  AlertTriangle,
  Bot,
  Briefcase,
  ChevronDown,
  ChevronUp,
  Flame,
  PlugZap,
  Radio,
  Receipt,
  RefreshCw,
  ShieldAlert,
  Target,
  TrendingDown,
  TrendingUp,
  UserRound,
} from 'lucide-react';
import { Modal, notification } from '../common';
import { SimFollowPanel } from '../sim/SimFollowPanel';
import { Tooltip } from '../common/Tooltip';
import { simApi } from '../../api/sim';
import { shortTermReviewApi, type BoardStock } from '../../api/shortTermReview';
import { inlineScoreToItem } from '../../api/jiayiScore';
import { JiayiPredictionLine, JiayiRoeCell, JiayiScoreCard } from '../common/JiayiScoreCard';
import type { SimAutoCandidate, SimFourPriceTrace, SimOrder, SimPosition } from '../../types/sim';
import { useRealtimeQuotesBatch } from '../../hooks';
import { useCapitalStrategy } from '../../hooks/useCapitalStrategy';
import { formatDateTimeIntl } from '../../utils/format';
import { BOARD_LADDER_EXPANDED_KEY, readPersistedFlag, writePersistedFlag } from '../../utils/persistedFlag';
import {
  calcT0WatchlistSignal,
  type T0CardAction,
  type T0CardSignal,
} from '../../utils/t0WatchlistSignal';
import { useAlertLogStore } from '../../stores/alertLogStore';
import { getTradeBridge, TRADE_CHANNEL_TONGHUASHUN } from '../../utils/brokerBridge';
import { uiText } from '../../i18n/translate';

interface FundManagementPanelProps {
  onSelectStock?: (code: string) => void;
  visible?: boolean;
  visibilityMode?: 'auto' | 'pinned';
  onToggleVisibility?: () => void;
}

/** 会触发买卖提醒的信号类型 */
const ACTIONABLE_ACTIONS: T0CardAction[] = ['BUY_T', 'SELL_T', 'FORCE_SELL_T', 'BACK_VWAP'];

type SignalSide = 'buy' | 'sell' | 'hint';

/** 操盘来源：量化模拟盘按委托 source 区分自动 / 人工 */
type TradeSource = 'auto' | 'manual';

const signalSideOf = (action: T0CardAction): SignalSide => {
  if (action === 'BUY_T') return 'buy';
  if (action === 'SELL_T' || action === 'FORCE_SELL_T') return 'sell';
  return 'hint';
};

const ACTION_TONE: Record<T0CardAction, string> = {
  BUY_T: 'border-red-500/30 bg-red-500/10 text-red-400',
  SELL_T: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-400',
  FORCE_SELL_T: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
  BACK_VWAP: 'border-sky-500/30 bg-sky-500/10 text-sky-400',
  WATCH_SPIKE: 'border-amber-500/30 bg-amber-500/10 text-amber-400',
  HOLD: 'border-border/50 bg-card/50 text-secondary-text',
  NO_TRADE: 'border-border/50 bg-card/50 text-muted-text',
};

/** 操盘来源展示口径（自动 = 量化策略下单，人工 = 手动下单） */
const SOURCE_META: Record<TradeSource, { label: string; tone: string }> = {
  auto: { label: '自动', tone: 'border-violet-500/30 bg-violet-500/10 text-violet-400' },
  manual: { label: '人工', tone: 'border-amber-500/30 bg-amber-500/10 text-amber-400' },
};

const sourceOf = (raw?: string | null): TradeSource | null =>
  raw === 'auto' ? 'auto' : raw === 'manual' ? 'manual' : null;

const fmt2 = (value: number | null | undefined) =>
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '--';

const fmtPct = (value: number | null | undefined) =>
  typeof value === 'number' && Number.isFinite(value)
    ? `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
    : '--';

const fmtQty = (value: number | null | undefined) =>
  typeof value === 'number' && Number.isFinite(value) ? String(Math.max(0, Math.floor(value))) : '--';

const fmtVol = (value: number | null | undefined) => {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return '--';
  if (value >= 1e8) return `${(value / 1e8).toFixed(2)}亿`;
  if (value >= 1e4) return `${(value / 1e4).toFixed(2)}万`;
  return String(Math.floor(value));
};

/** A 股口径：红涨绿跌 */
const changeClass = (value: number | null | undefined) =>
  typeof value === 'number' && value !== 0
    ? value > 0
      ? 'text-danger'
      : 'text-success'
    : 'text-secondary-text';

/** 打板个股筛选维度：全部 / 连板 / 首板 / 炸板回封 */
type BoardFilter = 'all' | 'continuous' | 'first' | 'resealed';

const BOARD_FILTERS: Array<{ key: BoardFilter; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'continuous', label: '连板' },
  { key: 'first', label: '首板' },
  { key: 'resealed', label: '炸板回封' },
];

/** 次日打板潜力分档位配色：高 / 中 / 低 */
const promoteClass = (level: string) =>
  level === '高' ? 'text-danger' : level === '中' ? 'text-amber-400' : 'text-muted-text';

/** 涨停概率配色：≥60 偏强 / 30~60 中性 / <30 偏弱 */
const limitUpProbClass = (value: number | null | undefined) =>
  value == null
    ? 'text-muted-text'
    : value >= 60
      ? 'text-danger'
      : value >= 30
        ? 'text-amber-400'
        : 'text-emerald-400';

interface FundRow {
  code: string;
  name: string;
  /** 现价（优先实时行情） */
  price: number;
  changePct: number;
  volume: number;
  quantity: number;
  availableQuantity: number;
  avgCost: number;
  costValue: number;
  marketValue: number;
  unrealizedPnl: number;
  pnlPct: number;
  signal: T0CardSignal | null;
  signalAction: T0CardAction;
  suggestQuantity: number;
}

/** 「持仓 / 候选盈亏明细」行：模拟盘持仓 ∪ 自动选股候选 的统一口径 */
interface AlignedRow {
  code: string;
  name: string;
  /** held = 已买入（模拟盘持仓），candidate = 自动选股候选（尚未买入） */
  kind: 'held' | 'candidate';
  /** 操盘来源：候选固定为自动；持仓按该股最近一笔成交的 source 归因 */
  source: TradeSource | 'unknown';
  price: number;
  changePct: number;
  volume: number;
  quantity: number;
  availableQuantity: number;
  avgCost: number;
  marketValue: number;
  unrealizedPnl: number;
  pnlPct: number;
  score: number | null;
  probabilityPct: number | null;
  /** 选股基准溯源：候选来自「四价强弱榜」时带榜位/预期涨幅/概率/档位 */
  fourPrice?: SimFourPriceTrace | null;
  note: string;
}

/** 判断时间戳是否为「今天」（本地日期） */
const isToday = (iso?: string | null): boolean => {
  if (!iso) return false;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return false;
  const now = new Date();
  return (
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate()
  );
};

/** 格式化成交时间为 HH:mm */
const fmtTime = (iso?: string | null): string => {
  if (!iso) return '--:--';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '--:--';
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
};

/** 成交单来源标签 */
const SourceTag: React.FC<{ source: TradeSource | 'unknown' }> = ({ source }) => {
  if (source === 'unknown') {
    return <span className="text-[10px] text-muted-text">--</span>;
  }
  const meta = SOURCE_META[source];
  return (
    <span className={`inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[10px] font-semibold ${meta.tone}`}>
      {source === 'auto' ? <Bot className="h-2.5 w-2.5" /> : <UserRound className="h-2.5 w-2.5" />}
      {meta.label}
    </span>
  );
};

export const FundManagementPanel: React.FC<FundManagementPanelProps> = ({
  onSelectStock,
  visible = true,
  visibilityMode = 'auto',
  onToggleVisibility,
}) => {
  const { strategy } = useCapitalStrategy();
  const addLog = useAlertLogStore((s) => s.addLog);

  // ── 资金账户（模拟盘） ───────────────────────────────────────────
  const {
    data: account,
    error: accountError,
    isLoading: accountLoading,
    mutate: reloadAccount,
    isValidating: accountValidating,
  } = useSWR('sim-account', () => simApi.getAccount(), {
    refreshInterval: 15000,
    revalidateOnFocus: false,
  });

  const accountId = account?.id;

  const { data: positions } = useSWR(
    accountId ? ['sim-positions', accountId] : null,
    () => simApi.listPositions(accountId as number),
    { refreshInterval: 10000, revalidateOnFocus: false },
  );

  const { data: orders } = useSWR(
    accountId ? ['sim-orders', accountId] : null,
    () => simApi.listOrders(accountId as number),
    { refreshInterval: 8000, revalidateOnFocus: false },
  );

  // ── 自动量化操盘状态（候选 / 策略 / 快照） ───────────────────────
  const { data: autoStatus } = useSWR(
    accountId ? ['sim-auto-status', accountId] : null,
    () => simApi.getAutoStatus(),
    { refreshInterval: 15000, revalidateOnFocus: false },
  );

  const positionList: SimPosition[] = useMemo(() => positions ?? [], [positions]);
  const candidateList: SimAutoCandidate[] = useMemo(
    () => autoStatus?.candidates ?? [],
    [autoStatus],
  );
  /** 自动选股基准是否已对齐「四价强弱榜」（后端 selection_basis=four_price） */
  const basisIsFourPrice = autoStatus?.selectionBasis === 'four_price';

  // ── 打板个股（连板梯队）：东财涨停池，支持按涨停价打板 ─────────────
  // 抓取成本高于快照，每 5 分钟刷新一次；key 与量化雷达一致，跨面板共享只取一次，
  // 且不受模块显隐门控（与账户 / 持仓等 SWR 一致），避免面板收起时取不到数据。
  const { data: boardLadder } = useSWR(
    'short-term-limit-up-ladder',
    () => shortTermReviewApi.getLimitUpLadder(),
    { refreshInterval: 5 * 60 * 1000, revalidateOnFocus: false, dedupingInterval: 5 * 60 * 1000 },
  );
  const boardStocks: BoardStock[] = boardLadder?.boardStocks ?? [];
  const [boardFilter, setBoardFilter] = useState<BoardFilter>('all');
  // 打板梯队默认只露 4~5 行（否则一张 69 只的表把整屏撑满），可滚动、可一键展开；偏好与量化雷达共用。
  const [boardExpanded, setBoardExpanded] = useState(() => readPersistedFlag(BOARD_LADDER_EXPANDED_KEY, false));
  const toggleBoardExpanded = () => {
    setBoardExpanded((prev) => {
      writePersistedFlag(BOARD_LADDER_EXPANDED_KEY, !prev);
      return !prev;
    });
  };
  const filteredBoardStocks = useMemo(() => {
    if (boardFilter === 'first') return boardStocks.filter((s) => s.boardCount === 1);
    if (boardFilter === 'continuous') return boardStocks.filter((s) => s.boardCount >= 2);
    if (boardFilter === 'resealed') return boardStocks.filter((s) => s.resealed);
    return boardStocks;
  }, [boardStocks, boardFilter]);
  const [boardTarget, setBoardTarget] = useState<BoardStock | null>(null);
  const [boardQty, setBoardQty] = useState('100');
  const [boardBusy, setBoardBusy] = useState(false);
  const [boardNotice, setBoardNotice] = useState<string | null>(null);

  // ── 实时行情（WS 推送 + 10s 兜底轮询）：持仓 ∪ 自动候选 ──────────
  const codes = useMemo(() => {
    const set = new Set<string>();
    positionList.forEach((p) => {
      if (p.symbol) set.add(p.symbol);
    });
    candidateList.forEach((c) => {
      if (c.code) set.add(c.code);
    });
    return Array.from(set);
  }, [positionList, candidateList]);
  const { quotes, refresh: refreshQuotes } = useRealtimeQuotesBatch(codes, { enabled: visible });

  // ── 同花顺通道（预留，仅展示能力声明） ───────────────────────────
  const thsBridge = useMemo(() => getTradeBridge(TRADE_CHANNEL_TONGHUASHUN), []);

  // ── 逐笔盈亏明细 + 信号 ─────────────────────────────────────────
  const rows: FundRow[] = useMemo(() => {
    const cash = account?.cashAvailable ?? 0;
    return positionList.map((pos) => {
      const quote = quotes.get(pos.symbol);
      const price = quote?.price && quote.price > 0 ? quote.price : pos.lastPrice || pos.avgCost;
      const quantity = pos.quantity || 0;
      const avgCost = pos.avgCost || 0;
      const costValue = avgCost * quantity;
      const marketValue = price * quantity;
      const unrealizedPnl = marketValue - costValue;
      const pnlPct = costValue > 0 ? (unrealizedPnl / costValue) * 100 : 0;

      const signal = quote ? calcT0WatchlistSignal(quote, [], strategy) : null;
      const action: T0CardAction = signal?.action ?? 'NO_TRADE';
      const side = signalSideOf(action);

      let suggestQuantity = 0;
      if (price > 0) {
        if (side === 'sell') {
          const sellable = pos.availableQuantity > 0 ? pos.availableQuantity : quantity;
          const half = Math.floor(sellable / 2 / 100) * 100;
          suggestQuantity = half > 0 ? half : Math.floor(sellable);
        } else if (side === 'buy') {
          const budget = cash * (strategy.t0BatchPct / 100);
          suggestQuantity = Math.floor(budget / (price * 100)) * 100;
        }
      }

      return {
        code: pos.symbol,
        name: pos.name || pos.symbol,
        price,
        changePct: quote?.changePct ?? 0,
        volume: quote?.volume ?? 0,
        quantity,
        availableQuantity: pos.availableQuantity ?? 0,
        avgCost,
        costValue,
        marketValue,
        unrealizedPnl,
        pnlPct,
        signal,
        signalAction: action,
        suggestQuantity,
      };
    });
  }, [positionList, quotes, account?.cashAvailable, strategy]);

  const actionableRows = useMemo(
    () => rows.filter((r) => ACTIONABLE_ACTIONS.includes(r.signalAction)),
    [rows],
  );

  // ── 已成交委托：自动 / 人工 分别统计（笔数 / 成交额 / 已实现盈亏） ──
  const filledOrders = useMemo(
    () =>
      (orders ?? []).filter(
        (o: SimOrder) => o.status === 'filled' || o.status === 'partially_filled',
      ),
    [orders],
  );

  const sourceStats = useMemo(() => {
    const acc: Record<TradeSource, { count: number; notional: number; pnl: number }> = {
      auto: { count: 0, notional: 0, pnl: 0 },
      manual: { count: 0, notional: 0, pnl: 0 },
    };
    filledOrders.forEach((o) => {
      const key = sourceOf(o.source);
      if (!key) return;
      const qty = o.quantityFilled || o.quantity || 0;
      const price = o.avgFillPrice || o.referencePrice || o.limitPrice || 0;
      acc[key].count += 1;
      acc[key].notional += price * qty;
      acc[key].pnl += typeof o.realizedPnl === 'number' ? o.realizedPnl : 0;
    });
    return acc;
  }, [filledOrders]);

  /** 持仓来源归因：取该股最近一笔已成交委托的 source */
  const sourceByCode = useMemo(() => {
    const map = new Map<string, TradeSource>();
    [...filledOrders]
      .sort(
        (a, b) =>
          new Date(b.filledAt ?? b.createdAt ?? 0).getTime() -
          new Date(a.filledAt ?? a.createdAt ?? 0).getTime(),
      )
      .forEach((o) => {
        const key = sourceOf(o.source);
        if (key && !map.has(o.symbol)) map.set(o.symbol, key);
      });
    return map;
  }, [filledOrders]);

  // ── 持仓盈亏明细（模拟盘持仓 ∪ 自动候选，已买入优先） ─────────────
  const alignedRows = useMemo<AlignedRow[]>(() => {
    const out: AlignedRow[] = [];
    const seen = new Set<string>();

    positionList.forEach((pos) => {
      const quote = quotes.get(pos.symbol);
      const price = quote?.price && quote.price > 0 ? quote.price : pos.lastPrice || pos.avgCost;
      const quantity = pos.quantity || 0;
      const avgCost = pos.avgCost || 0;
      const costValue = avgCost * quantity;
      const marketValue = price * quantity;
      const unrealizedPnl = marketValue - costValue;
      out.push({
        code: pos.symbol,
        name: pos.name || pos.symbol,
        kind: 'held',
        source: sourceByCode.get(pos.symbol) ?? 'unknown',
        price,
        changePct: quote?.changePct ?? 0,
        volume: quote?.volume ?? 0,
        quantity,
        availableQuantity: pos.availableQuantity ?? 0,
        avgCost,
        marketValue,
        unrealizedPnl,
        pnlPct: costValue > 0 ? (unrealizedPnl / costValue) * 100 : 0,
        score: null,
        probabilityPct: null,
        note: '模拟盘持仓',
      });
      seen.add(pos.symbol);
    });

    candidateList.forEach((item) => {
      if (seen.has(item.code)) return;
      const quote = quotes.get(item.code);
      const price = quote?.price && quote.price > 0 ? quote.price : item.close || 0;
      out.push({
        code: item.code,
        name: item.name || item.code,
        kind: 'candidate',
        source: 'auto',
        price,
        changePct: quote?.changePct ?? item.changePct ?? 0,
        volume: quote?.volume ?? 0,
        quantity: 0,
        availableQuantity: 0,
        avgCost: 0,
        marketValue: 0,
        unrealizedPnl: 0,
        pnlPct: 0,
        score: typeof item.score === 'number' ? item.score : null,
        probabilityPct:
          typeof item.probabilityPct === 'number' ? item.probabilityPct : null,
        fourPrice: item.fourPrice ?? null,
        note: [item.entryLabel, item.reason].filter(Boolean).join(' · '),
      });
      seen.add(item.code);
    });

    return out.sort((a, b) => {
      if (a.kind !== b.kind) return a.kind === 'held' ? -1 : 1;
      return (b.score ?? b.probabilityPct ?? 0) - (a.score ?? a.probabilityPct ?? 0);
    });
  }, [positionList, candidateList, quotes, sourceByCode]);

  // ── 今日成交明细（含已平仓个股，对齐量化模拟交易） ──────────────
  const todayTrades = useMemo(() => {
    if (!orders) return [];
    return orders
      .filter(
        (o: SimOrder) =>
          (o.status === 'filled' || o.status === 'partially_filled') &&
          (o.quantityFilled ?? 0) > 0 &&
          isToday(o.filledAt ?? o.createdAt),
      )
      .sort((a, b) => {
        const ta = new Date(a.filledAt ?? a.createdAt ?? 0).getTime();
        const tb = new Date(b.filledAt ?? b.createdAt ?? 0).getTime();
        return tb - ta; // 最新在前
      });
  }, [orders]);

  // ── 需求 4：信号自动同步至「今日预警日志」（按 代码+动作 每分钟去重） ──
  const lastSignalBucketRef = useRef<Map<string, number>>(new Map());
  useEffect(() => {
    if (!visible) return;
    const bucket = Math.floor(Date.now() / 60000);
    actionableRows.forEach((row) => {
      const key = `${row.code}:${row.signalAction}`;
      if (lastSignalBucketRef.current.get(key) === bucket) return;
      lastSignalBucketRef.current.set(key, bucket);
      const side = signalSideOf(row.signalAction);
      const sideText = side === 'buy' ? '买入' : side === 'sell' ? '卖出' : '提示';
      addLog(
        row.code,
        row.name,
        'signal',
        `${row.signal?.label ?? ''}｜建议${sideText} ${fmtQty(row.suggestQuantity)} 股 @ ${fmt2(row.price)}｜${row.signal?.reason ?? ''}`,
        { price: row.price, quantity: row.suggestQuantity, action: sideText },
      );
      notification.warning({
        message: `${row.name}（${row.code}）${row.signal?.label ?? '交易信号'}`,
        description: `建议${sideText} ${fmtQty(row.suggestQuantity)} 股 @ ${fmt2(row.price)}｜触发条件：${row.signal?.reason ?? '-'}`,
        duration: 6,
        onClick: onSelectStock ? () => onSelectStock(row.code) : undefined,
      });
    });
    // onSelectStock 仅在点击回调中使用，不参与触发条件
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [actionableRows, visible, addLog]);

  // ── 需求 7：成交（含部分成交）在「今日风控」弹窗提醒 ──────────────
  const seenOrderIdsRef = useRef<Set<number>>(new Set());
  const firstOrdersLoadRef = useRef(true);
  const [riskAlert, setRiskAlert] = useState<{ title: string; lines: string[] } | null>(null);

  useEffect(() => {
    if (!orders) return;
    const traded = orders.filter(
      (o: SimOrder) => o.status === 'filled' || o.status === 'partially_filled',
    );
    const fresh = traded.filter((o) => !seenOrderIdsRef.current.has(o.id));
    traded.forEach((o) => seenOrderIdsRef.current.add(o.id));

    // 首次加载只做「已见」登记，避免刷新页面就弹历史单
    if (firstOrdersLoadRef.current) {
      firstOrdersLoadRef.current = false;
      return;
    }
    if (fresh.length === 0) return;

    const lines: string[] = [];
    fresh.forEach((order) => {
      const filledQty = order.quantityFilled || order.quantity;
      const price = order.avgFillPrice || order.referencePrice || order.limitPrice || 0;
      const sideText = order.side === 'buy' ? '买入' : '卖出';
      const sourceText = sourceOf(order.source) === 'manual' ? '人工' : '自动';
      const pnlText =
        typeof order.realizedPnl === 'number' && order.realizedPnl !== 0
          ? `｜本笔已实现盈亏 ${order.realizedPnl > 0 ? '+' : ''}${order.realizedPnl.toFixed(2)}`
          : '';
      lines.push(
        `[${sourceText}] ${order.name || order.symbol}（${order.symbol}）${sideText} ${filledQty} 股 @ ${fmt2(price)}${pnlText}`,
      );
      addLog(
        order.symbol,
        order.name || order.symbol,
        order.side === 'buy' ? 'buy' : 'sell',
        `${sourceText}${sideText}成交 ${filledQty} 股 @ ${fmt2(price)}${pnlText}`,
        {
          price,
          quantity: filledQty,
          pnl: order.realizedPnl,
          action: sideText,
        },
      );
    });

    setRiskAlert({ title: '⚠️ 交易成交提醒', lines });
    const allFilled = fresh.every((o) => o.status === 'filled');
    const notify = allFilled ? notification.success : notification.info;
    notify({
      message: `模拟盘成交 ${fresh.length} 笔`,
      description: lines.join('；'),
      duration: 6,
    });
  }, [orders, addLog]);

  // ── 打板：按涨停价（连板封板价）下限价买单；涨停价缺失时按市价兜底 ──
  const submitBoardOrder = useCallback(async () => {
    if (!account || !boardTarget) return;
    const qty = Math.floor(Number(boardQty) / 100) * 100;
    if (!Number.isFinite(qty) || qty <= 0) {
      setBoardNotice('打板数量需为 100 的整数倍');
      return;
    }
    // 涨停价来自东财涨停池「最新价」；偶发缺失时不能下 0 元限价单，退化为市价买入。
    const hasLimitPrice = !!(boardTarget.price && boardTarget.price > 0);
    setBoardBusy(true);
    setBoardNotice(null);
    try {
      const order = await simApi.createOrder(account.id, {
        symbol: boardTarget.code,
        side: 'buy',
        quantity: qty,
        orderType: hasLimitPrice ? 'limit' : 'market',
        limitPrice: hasLimitPrice ? (boardTarget.price as number) : 0,
        name: boardTarget.name,
        reason: `打板 ${boardTarget.boardCount} 连板 ${boardTarget.limitStat}${
          hasLimitPrice ? '' : '（涨停价缺失，市价成交）'
        }`.trim(),
        note: hasLimitPrice ? '打板（涨停价）' : '打板（市价兜底）',
      });
      setBoardNotice(
        order.status === 'filled'
          ? `打板成交：${order.symbol} ${order.quantityFilled} 股 @ ${fmt2(order.avgFillPrice)}`
          : `打板委托已提交（${order.status}）：${order.errorMessage || '等待撮合'}`,
      );
      setBoardTarget(null);
      await reloadAccount();
    } catch (err) {
      setBoardNotice(err instanceof Error ? `打板失败：${err.message}` : '打板失败');
    } finally {
      setBoardBusy(false);
    }
  }, [account, boardTarget, boardQty, reloadAccount]);

  const handleRefresh = useCallback(() => {
    void reloadAccount();
    refreshQuotes();
  }, [reloadAccount, refreshQuotes]);

  const equity = account?.equity;
  const totalMarketValue = rows.reduce((sum, r) => sum + r.marketValue, 0);
  const totalUnrealized = rows.reduce((sum, r) => sum + r.unrealizedPnl, 0);
  const todayFilled = filledOrders.filter((o) => isToday(o.filledAt ?? o.createdAt)).length;

  const cashAvailable = equity?.cashAvailable ?? account?.cashAvailable ?? 0;
  const cashFrozen = equity?.cashFrozen ?? account?.cashFrozen ?? 0;
  const totalEquity = equity?.equity ?? cashAvailable + cashFrozen + totalMarketValue;

  // 今日已实现盈亏合计
  const todayRealizedPnl = todayTrades.reduce(
    (sum, t) => sum + (typeof t.realizedPnl === 'number' ? t.realizedPnl : 0),
    0,
  );

  // ── 自动操盘展示口径 ─────────────────────────────────────────────
  const autoRunning = Boolean(autoStatus?.enabled);
  const autoStrategyLabel =
    autoStatus?.strategy?.strategyLabel || autoStatus?.strategy?.name || '未配置策略';
  const autoUniverseLabel = autoStatus?.universeMode === 'manual' ? '指定标的' : '自动选股';
  const autoSnapshotDate = autoStatus?.snapshot?.tradeDate || '未就绪';

  return (
    <div className="rounded-2xl border border-border/60 bg-card/60 p-3 md:p-4 shadow-sm">
      {/* 头部 */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Briefcase className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-bold text-foreground md:text-base">
            {uiText('auto.components.670')}
          </h3>
          <span className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-sky-400">
            {uiText('auto.components.671')}
          </span>
          <Tooltip content={`量化自动操盘：${autoRunning ? uiText('auto.components.673') : uiText('auto.components.674')}｜策略 ${autoStrategyLabel}`}>
            <span
              className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${
                autoRunning
                  ? 'border-violet-500/30 bg-violet-500/10 text-violet-400'
                  : 'border-border/60 bg-card/60 text-muted-text'
              }`}
            >
              <Bot className="mr-0.5 inline h-3 w-3 align-[-2px]" />
              {uiText('auto.components.672')} {autoRunning ? uiText('auto.components.673') : uiText('auto.components.674')}
            </span>
          </Tooltip>
          <Tooltip content={uiText('auto.components.675')}>
            <span className="rounded border border-border/60 bg-card/60 px-1.5 py-0.5 text-[10px] text-muted-text">
              <PlugZap className="mr-0.5 inline h-3 w-3 align-[-2px]" />
              {thsBridge.capabilities.label}
            </span>
          </Tooltip>
        </div>
        <div className="flex items-center gap-2 text-[10px] text-muted-text">
          <span className="inline-flex items-center gap-1">
            <Radio className={`h-3 w-3 ${accountValidating ? 'animate-pulse text-primary' : 'text-success'}`} />
            {uiText('auto.components.676')} {accountValidating ? uiText('auto.components.677') : uiText('auto.components.407')}
          </span>
          {visibilityMode === 'pinned' && onToggleVisibility ? (
            <button
              type="button"
              onClick={onToggleVisibility}
              className="rounded border border-border/60 px-1.5 py-0.5 hover:text-foreground"
            >
              {uiText('auto.components.678')}
            </button>
          ) : null}
          <button
            type="button"
            onClick={handleRefresh}
            className="inline-flex items-center gap-1 rounded border border-border/60 px-1.5 py-0.5 hover:text-foreground"
          >
            <RefreshCw className="h-3 w-3" /> {uiText('auto.components.547')}
          </button>
        </div>
      </div>

      {/* 资金概览 */}
      <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-5">
        <div className="rounded-xl border border-border/50 bg-background/40 p-2.5">
          <div className="text-[10px] text-muted-text">{uiText('auto.components.679')}</div>
          <div className="text-sm font-bold text-foreground">{fmt2(totalEquity)}</div>
        </div>
        <div className="rounded-xl border border-border/50 bg-background/40 p-2.5">
          <div className="text-[10px] text-muted-text">{uiText('auto.components.680')}</div>
          <div className="text-sm font-bold text-foreground">{fmt2(cashAvailable)}</div>
        </div>
        <div className="rounded-xl border border-border/50 bg-background/40 p-2.5">
          <div className="text-[10px] text-muted-text">{uiText('auto.components.681')}</div>
          <div className="text-sm font-bold text-foreground">{fmt2(totalMarketValue)}</div>
        </div>
        <div className="rounded-xl border border-border/50 bg-background/40 p-2.5">
          <div className="text-[10px] text-muted-text">{uiText('auto.components.682')}</div>
          <div className={`text-sm font-bold ${changeClass(totalUnrealized)}`}>
            {totalUnrealized > 0 ? '+' : ''}
            {fmt2(totalUnrealized)}
          </div>
        </div>
        <div className="rounded-xl border border-border/50 bg-background/40 p-2.5">
          <div className="text-[10px] text-muted-text">{uiText('auto.components.683')}</div>
          <div className="text-sm font-bold text-foreground">
            {todayFilled} {uiText('auto.components.684')}
            {todayRealizedPnl !== 0 && (
              <span className={`ml-1 text-[10px] font-semibold ${changeClass(todayRealizedPnl)}`}>
                ({todayRealizedPnl > 0 ? '+' : ''}
                {fmt2(todayRealizedPnl)})
              </span>
            )}
          </div>
        </div>
      </div>

      {/* 自动量化操盘：持仓盈亏明细（模拟盘持仓 ∪ 自动候选）+ 自动 / 人工对齐 */}
      <div className="mb-3">
        <div className="mb-1.5 flex flex-wrap items-center gap-1.5 text-[11px] font-semibold text-foreground">
          <Bot className="h-3.5 w-3.5 text-violet-400" />
          {uiText('auto.components.685')}
          <span className="text-[10px] font-normal text-muted-text">
            {uiText('auto.components.686')} {autoRunning ? uiText('auto.components.673') : uiText('auto.components.674')}｜{autoStrategyLabel}｜{autoUniverseLabel}{' '}
            {autoStatus?.universeSize ?? candidateList.length} {uiText('auto.components.687')} {autoSnapshotDate}）
          </span>
        </div>
        <div className="mb-2 text-[10px] leading-relaxed text-muted-text">
          {uiText('auto.components.688')}
        </div>

        {/* 选股基准（2026-10-16）：模拟盘自动选股默认与「四价强弱榜」对齐，
            榜内标的优先占名额，其余名额才由量化快照精排补齐。这里把基准与台账口径写清楚，
            避免"榜上推的票"和"模拟盘买的票"各说各话时无从对照。 */}
        {autoStatus ? (
          <div
            data-testid="sim-selection-basis"
            className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10px]"
          >
            <span
              className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-semibold ring-1 ${
                basisIsFourPrice
                  ? 'bg-amber-500/10 text-amber-400 ring-amber-500/25'
                  : 'bg-surface/60 text-muted-text ring-border/50'
              }`}
            >
              <Target className="h-3 w-3 shrink-0" />
              {uiText('auto.components.689')}{basisIsFourPrice ? uiText('auto.components.655') : uiText('auto.components.690')}
            </span>
            {basisIsFourPrice ? (
              <span className="text-muted-text">
                {uiText('auto.components.289')} {autoStatus.fourPriceRank?.targetDate || '--'}{uiText('auto.components.691')}{' '}
                {formatDateTimeIntl(autoStatus.fourPriceRank?.asOf) || '--'}{uiText('auto.components.692')}{' '}
                {autoStatus.fourPriceRank?.cohortSize ?? 0} {uiText('auto.components.292')}
              </span>
            ) : (
              <span className="text-muted-text">
                {uiText('auto.components.693')}
              </span>
            )}
          </div>
        ) : null}

        <div className="mb-2 grid gap-2 md:grid-cols-2">
          <div className="rounded-xl border border-violet-500/25 bg-violet-500/5 p-2.5">
            <div className="flex items-center gap-1.5 text-[10px] font-semibold text-violet-400">
              <Bot className="h-3 w-3" /> {uiText('auto.components.694')}
            </div>
            <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-[11px]">
              <span className="text-secondary-text">
                {uiText('auto.components.695')} <b className="font-mono text-foreground">{sourceStats.auto.count}</b> {uiText('auto.components.684')}
              </span>
              <span className="text-secondary-text">
                {uiText('auto.components.696')} <b className="font-mono text-foreground">{fmt2(sourceStats.auto.notional)}</b>
              </span>
              <span className={`text-secondary-text`}>
                {uiText('auto.components.697')}{' '}
                <b className={`font-mono ${changeClass(sourceStats.auto.pnl)}`}>
                  {sourceStats.auto.pnl > 0 ? '+' : ''}
                  {fmt2(sourceStats.auto.pnl)}
                </b>
              </span>
            </div>
          </div>
          <div className="rounded-xl border border-amber-500/25 bg-amber-500/5 p-2.5">
            <div className="flex items-center gap-1.5 text-[10px] font-semibold text-amber-400">
              <UserRound className="h-3 w-3" /> {uiText('auto.components.698')}
            </div>
            <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-0.5 text-[11px]">
              <span className="text-secondary-text">
                {uiText('auto.components.695')} <b className="font-mono text-foreground">{sourceStats.manual.count}</b> {uiText('auto.components.684')}
              </span>
              <span className="text-secondary-text">
                {uiText('auto.components.696')} <b className="font-mono text-foreground">{fmt2(sourceStats.manual.notional)}</b>
              </span>
              <span className="text-secondary-text">
                {uiText('auto.components.697')}{' '}
                <b className={`font-mono ${changeClass(sourceStats.manual.pnl)}`}>
                  {sourceStats.manual.pnl > 0 ? '+' : ''}
                  {fmt2(sourceStats.manual.pnl)}
                </b>
              </span>
            </div>
          </div>
        </div>

        {alignedRows.length === 0 ? (
          <div className="rounded-xl border border-border/50 bg-background/30 p-2.5 text-[11px] text-muted-text">
            {accountLoading
              ? uiText('auto.components.699')
              : accountError
                ? uiText('auto.components.700')
                : uiText('auto.components.701')}
          </div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-border/50">
            <table className="w-full min-w-[1180px] border-collapse text-[11px]">
              <thead className="bg-background/50 text-muted-text">
                <tr>
                  <th className="px-2 py-1.5 text-left font-medium">{uiText('auto.components.702')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.703')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.15')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.25')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.704')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.126')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.705')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.706')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.707')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.682')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.708')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.709')}</th>
                  <th className="px-2 py-1.5 text-left font-medium">{uiText('auto.components.710')}</th>
                </tr>
              </thead>
              <tbody>
                {alignedRows.map((row) => {
                  const held = row.kind === 'held';
                  return (
                    <tr
                      key={`${row.kind}-${row.code}`}
                      onClick={onSelectStock ? () => onSelectStock(row.code) : undefined}
                      className={`border-t border-border/40 ${onSelectStock ? 'cursor-pointer hover:bg-primary/10' : ''}`}
                    >
                      <td className="px-2 py-1.5">
                        <div className="font-semibold text-foreground">{row.name}</div>
                        <div className="font-mono text-[9px] text-muted-text">{row.code}</div>
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <SourceTag source={row.source} />
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <span
                          className={`inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            held
                              ? 'bg-primary/15 text-primary'
                              : 'bg-background/60 text-muted-text border border-border/50'
                          }`}
                        >
                          {held ? uiText('auto.components.711') : uiText('auto.components.712')}
                        </span>
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono">{fmt2(row.price)}</td>
                      <td className={`px-2 py-1.5 text-right font-mono ${changeClass(row.changePct)}`}>
                        {fmtPct(row.changePct)}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-secondary-text">{fmtVol(row.volume)}</td>
                      <td className="px-2 py-1.5 text-right font-mono text-secondary-text">
                        {held ? `${fmtQty(row.quantity)}/${fmtQty(row.availableQuantity)}` : '--'}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-secondary-text">
                        {held ? fmt2(row.avgCost) : '--'}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-secondary-text">
                        {held ? fmt2(row.marketValue) : '--'}
                      </td>
                      <td className={`px-2 py-1.5 text-right font-mono ${held ? changeClass(row.unrealizedPnl) : 'text-muted-text'}`}>
                        {held
                          ? `${row.unrealizedPnl > 0 ? '+' : ''}${fmt2(row.unrealizedPnl)}`
                          : '--'}
                      </td>
                      <td className={`px-2 py-1.5 text-right font-mono ${held ? changeClass(row.pnlPct) : 'text-muted-text'}`}>
                        {held ? fmtPct(row.pnlPct) : '--'}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-secondary-text">
                        {row.score !== null ? row.score.toFixed(1) : '--'}
                        {row.probabilityPct !== null ? (
                          <span className="ml-1 text-[10px] text-muted-text">
                            {row.probabilityPct.toFixed(1)}%
                          </span>
                        ) : null}
                      </td>
                      <td className="px-2 py-1.5 text-[10px] text-muted-text">
                        {row.fourPrice ? (
                          <div
                            data-testid={`sim-four-price-${row.code}`}
                            className="mb-0.5 flex flex-wrap items-center gap-x-1 text-[9px] font-semibold text-amber-400"
                          >
                            <Target className="h-2.5 w-2.5 shrink-0" />
                            <span>{uiText('auto.components.713')}{row.fourPrice.rank}</span>
                            <span>
                              {uiText('auto.components.714')}{row.fourPrice.expectedPct > 0 ? '+' : ''}
                              {row.fourPrice.expectedPct.toFixed(2)}%
                            </span>
                            {row.fourPrice.probUp != null ? (
                              <span className="text-muted-text">{uiText('auto.components.556')} {row.fourPrice.probUp.toFixed(0)}%</span>
                            ) : null}
                            {row.fourPrice.engineTier ? (
                              <span className="text-muted-text">{row.fourPrice.engineTier}{uiText('auto.components.715')}</span>
                            ) : null}
                          </div>
                        ) : null}
                        <div className="max-w-[260px] truncate" data-tooltip={row.note}>
                          {row.note || '--'}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 买卖信号提醒 */}
      <div className="mb-3">
        <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold text-foreground">
          <ShieldAlert className="h-3.5 w-3.5 text-amber-400" />
          {uiText('auto.components.716')}
          <span className="text-[10px] font-normal text-muted-text">
            {uiText('auto.components.717')}{strategy.t0BatchPct}{uiText('auto.components.718')}
          </span>
        </div>
        {actionableRows.length === 0 ? (
          <div className="rounded-xl border border-border/50 bg-background/30 p-2.5 text-[11px] text-muted-text">
            {positionList.length === 0
              ? uiText('auto.components.719')
              : uiText('auto.components.720')}
          </div>
        ) : (
          <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
            {actionableRows.map((row) => {
              const side = signalSideOf(row.signalAction);
              const sideText = side === 'buy' ? uiText('auto.components.721') : side === 'sell' ? uiText('auto.components.722') : uiText('auto.components.723');
              return (
                <div
                  key={row.code}
                  onClick={onSelectStock ? () => onSelectStock(row.code) : undefined}
                  className={`rounded-xl border p-2.5 ${ACTION_TONE[row.signalAction]} ${
                    onSelectStock ? 'cursor-pointer hover:brightness-110' : ''
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-bold">
                      {row.name}（{row.code}）
                    </span>
                    <span className="text-[10px] font-bold">
                      {side === 'buy' ? (
                        <TrendingUp className="inline h-3 w-3 align-[-2px]" />
                      ) : (
                        <TrendingDown className="inline h-3 w-3 align-[-2px]" />
                      )}{' '}
                      {row.signal?.label ?? sideText}
                    </span>
                  </div>
                  <div className="mt-1 text-[10px] leading-relaxed">
                    <div>
                      {uiText('auto.components.374')}{sideText}：<b>{fmtQty(row.suggestQuantity)}</b> {uiText('auto.components.724')} <b>{fmt2(row.price)}</b>
                      {row.signal?.entryHint ? `｜${row.signal.entryHint}` : ''}
                      {row.signal?.exitHint ? `｜${row.signal.exitHint}` : ''}
                      {row.signal?.stopHint ? `｜${row.signal.stopHint}` : ''}
                    </div>
                    <div className="text-[10px] opacity-90">{uiText('auto.components.725')}{row.signal?.reason ?? '-'}</div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 打板个股：全量涨停梯队（东财涨停池），支持按涨停价打板 */}
      <div className="mb-3">
        <div className="mb-1.5 flex flex-wrap items-center gap-1.5 text-[11px] font-semibold text-foreground">
          <Flame className="h-3.5 w-3.5 text-red-500" />
          {uiText('auto.components.726')}
          <span className="text-[10px] font-normal text-muted-text">
            {uiText('auto.components.727')}
            {boardLadder?.compositeMeta?.generatedAt
              ? ` · 评分数据 ${formatDateTimeIntl(boardLadder.compositeMeta.generatedAt, {
                  locale: 'zh-CN',
                  fields: {
                    timeZone: 'Asia/Shanghai',
                    month: '2-digit',
                    day: '2-digit',
                    hour: '2-digit',
                    minute: '2-digit',
                    hour12: false,
                  },
                  empty: '',
                })}`
              : ''}
            ）
          </span>
          {boardLadder?.boardStats ? (
            <>
              <span className="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-amber-400">
                {uiText('auto.components.728')} {boardLadder.boardStats.continuous}
              </span>
              <span className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-sky-400">
                {uiText('auto.components.729')} {boardLadder.boardStats.firstBoard}
              </span>
              <Tooltip
                content={uiText('auto.components.730')}
                className="rounded border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary"
              >
                {uiText('auto.components.731')} {boardLadder.boardStats.resealed}
              </Tooltip>
            </>
          ) : null}
        </div>
        {boardLadder?.promotionStats?.length ? (
          <div className="mb-1.5 flex flex-wrap items-center gap-1.5 text-[10px] text-muted-text">
            <Tooltip content={uiText('auto.components.732')}>
              {uiText('auto.components.733')}
            </Tooltip>
            {boardLadder.promotionStats.map((item) => (
              <span key={item.fromBoard} className="rounded bg-background/60 px-1.5 py-0.5 ring-1 ring-border/50">
                {item.fromBoard}→{item.fromBoard + 1}{uiText('auto.components.734')} {item.ratePct.toFixed(1)}%（{item.promoted}/{item.total}）
              </span>
            ))}
          </div>
        ) : null}
        <div className="mb-2 flex flex-wrap items-center gap-1">
          {BOARD_FILTERS.map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setBoardFilter(item.key)}
              className={`rounded-md px-1.5 py-0.5 text-[11px] transition-colors ${
                boardFilter === item.key
                  ? 'bg-primary/15 text-primary ring-1 ring-primary/30'
                  : 'text-secondary-text hover:bg-hover hover:text-foreground'
              }`}
            >
              {item.label}
            </button>
          ))}
          <span className="ml-1 text-[10px] text-muted-text">{uiText('auto.components.541')} {filteredBoardStocks.length} {uiText('auto.components.292')}</span>
          <button
            type="button"
            onClick={toggleBoardExpanded}
            aria-expanded={boardExpanded}
            aria-controls="fund-board-ladder-table"
            className="ml-1 flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[10px] font-medium text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
          >
            {boardExpanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
            {boardExpanded ? uiText('auto.components.102') : `展开全部 ${filteredBoardStocks.length} 只`}
          </button>
        </div>
        {boardNotice ? (
          <div className="mb-2 rounded-lg border border-primary/30 bg-primary/5 px-2.5 py-1.5 text-[10px] text-primary">
            {boardNotice}
          </div>
        ) : null}
        {filteredBoardStocks.length === 0 ? (
          <div className="rounded-xl border border-border/50 bg-background/30 p-2.5 text-[11px] text-muted-text">
            {boardLadder ? uiText('auto.components.735') : uiText('auto.components.736')}
          </div>
        ) : (
          <div
            id="fund-board-ladder-table"
            className={`rounded-xl border border-border/50 ${
              boardExpanded ? 'overflow-x-auto' : 'max-h-[236px] overflow-auto'
            }`}
          >
            <table className="w-full min-w-[1260px] border-collapse text-[11px]">
              <thead className={`${boardExpanded ? 'bg-background/50' : 'sticky top-0 z-10 bg-card'} text-muted-text`}>
                <tr>
                  <th className="px-2 py-1.5 text-left font-medium">{uiText('auto.components.737')}</th>
                  <th className="px-2 py-1.5 text-left font-medium">{uiText('auto.components.702')}</th>
                  <th className="px-2 py-1.5 text-left font-medium">{uiText('auto.components.738')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.739')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.740')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">ROE</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.741')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.742')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.743')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.744')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.745')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.746')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.747')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.748')}</th>
                </tr>
              </thead>
              <tbody>
                {filteredBoardStocks.map((s) => (
                  <React.Fragment key={s.code}>
                    <tr
                      onClick={onSelectStock ? () => onSelectStock(s.code) : undefined}
                      className={`border-t border-border/40 ${onSelectStock ? 'cursor-pointer hover:bg-primary/10' : ''}`}
                    >
                      <td className="px-2 py-1.5 align-top">
                        <span
                          className={`inline-flex rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            s.boardCount >= 5
                              ? 'bg-red-500/15 text-red-400'
                              : s.boardCount >= 2
                                ? 'bg-amber-500/15 text-amber-400'
                                : 'bg-sky-500/15 text-sky-400'
                          }`}
                        >
                          {s.boardCount === 1 ? uiText('auto.components.729') : `${s.boardCount} 连板`}
                        </span>
                        {s.resealed ? (
                          <div className="mt-0.5">
                            <Tooltip content={uiText('auto.components.749')} className="text-[9px] text-amber-400">
                              {uiText('auto.components.731')}
                            </Tooltip>
                          </div>
                        ) : null}
                      </td>
                      <td className="px-2 py-1.5">
                        <div className="font-semibold text-foreground">{s.name}</div>
                        <div className="font-mono text-[9px] text-muted-text">{s.code}</div>
                      </td>
                      <td className="px-2 py-1.5">
                        <div className="max-w-[120px] truncate text-[10px] text-secondary-text">{s.industry || '--'}</div>
                        {s.sectorZtCount >= 2 ? (
                          <div className="text-[9px] text-muted-text">{uiText('auto.components.750')} {s.sectorZtCount} {uiText('auto.components.292')}</div>
                        ) : null}
                      </td>
                      <td className="px-2 py-1.5 text-right">
                        <Tooltip
                          content={s.promoteReasons?.join('；') || uiText('auto.components.239')}
                          className={`font-mono text-[12px] font-bold ${promoteClass(s.promoteLevel)}`}
                        >
                          {s.promoteScore.toFixed(0)}
                        </Tooltip>
                        <div className={`text-[9px] ${promoteClass(s.promoteLevel)}`}>{s.promoteLevel}</div>
                      </td>
                      <td className="px-2 py-1.5 text-right">
                        <JiayiScoreCard item={inlineScoreToItem(s, s.code, s.name)} compact className="items-end" />
                      </td>
                      <td className="px-2 py-1.5 text-right">
                        <JiayiRoeCell fundamentals={s.fundamentals} />
                      </td>
                      <td className="px-2 py-1.5 text-right">
                        {s.limitUpProb == null ? (
                          <span className="text-muted-text">--</span>
                        ) : (
                          <Tooltip
                            className="justify-end"
                            content={
                              <div className="space-y-1">
                                <div className="font-semibold">{uiText('auto.components.741')} {s.limitUpProb.toFixed(1)}%</div>
                                {s.limitUpProbFactors?.length ? (
                                  <div>
                                    {s.limitUpProbFactors.map((factor) => (
                                      <div key={factor.name}>
                                        · {factor.name} {factor.value} ×{factor.multiplier}
                                        {factor.source === 'fitted' ? uiText('auto.components.2512') : ''}
                                      </div>
                                    ))}
                                  </div>
                                ) : null}
                                {s.limitUpProbReasons?.length ? (
                                  <div className="text-muted-text">{s.limitUpProbReasons.join('；')}</div>
                                ) : null}
                              </div>
                            }
                          >
                            <span className={`font-mono font-semibold ${limitUpProbClass(s.limitUpProb)}`}>
                              {s.limitUpProb.toFixed(1)}%
                            </span>
                          </Tooltip>
                        )}
                        {s.fourPriceCheck?.level ? (
                          <Tooltip content={s.fourPriceCheck.note}>
                            <AlertTriangle
                              aria-label={uiText('auto.components.751')}
                              className={`ml-1 inline-block h-3 w-3 align-[-2px] ${
                                s.fourPriceCheck.level === 'conflict' ? 'text-danger' : 'text-amber-400'
                              }`}
                            />
                          </Tooltip>
                        ) : null}
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <JiayiPredictionLine prediction={s.prediction} compact showUpside boardMode />
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono text-danger">{fmt2(s.price)}</td>
                      <td className="px-2 py-1.5 text-right font-mono text-secondary-text">
                        {s.sealAmountYi != null ? `${s.sealAmountYi.toFixed(2)} 亿` : '--'}
                      </td>
                      <td className="px-2 py-1.5 text-center font-mono text-[10px] text-secondary-text">
                        <div>{s.firstSealTime || '--'}</div>
                        {s.lastSealTime && s.lastSealTime !== s.firstSealTime ? (
                          <div className="text-[9px] text-amber-400">{uiText('auto.components.752')} {s.lastSealTime}</div>
                        ) : null}
                      </td>
                      <td className="px-2 py-1.5 text-center font-mono text-[10px]">
                        <span className={s.brokenCount > 0 ? 'text-amber-400' : 'text-muted-text'}>
                          {s.brokenCount}
                        </span>
                      </td>
                      <td className="px-2 py-1.5 text-center font-mono text-[10px] text-secondary-text">
                        {s.limitStat || '--'}
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <button
                          type="button"
                          aria-label={`打板 ${s.name}`}
                          disabled={boardBusy}
                          onClick={(event) => {
                            event.stopPropagation();
                            setBoardNotice(null);
                            setBoardQty('100');
                            setBoardTarget(s);
                          }}
                          className="rounded border border-red-500/40 bg-red-500/10 px-2 py-0.5 text-[10px] font-semibold text-red-400 transition-colors hover:bg-red-500/20 disabled:cursor-not-allowed disabled:opacity-40"
                        >
                          {uiText('auto.components.753')}
                        </button>
                      </td>
                    </tr>
                    {boardTarget?.code === s.code ? (
                      <tr className="border-t border-border/40 bg-primary/5">
                        <td colSpan={13} className="px-2 py-2">
                          <div className="flex flex-wrap items-center gap-2 text-[11px]">
                            <span className="text-secondary-text">
                              {s.price && s.price > 0 ? (
                                <>
                                  {uiText('auto.components.754')} <b className="font-mono text-danger">{fmt2(s.price)}</b> {uiText('auto.components.721')}{' '}
                                </>
                              ) : (
                                <span className="text-amber-400">{uiText('auto.components.755')}{' '}</span>
                              )}
                              <b className="text-foreground">{s.name}</b>
                            </span>
                            <label className="flex items-center gap-1 text-secondary-text">
                              {uiText('auto.components.756')}
                              <input
                                type="number"
                                min="100"
                                step="100"
                                value={boardQty}
                                onChange={(event) => setBoardQty(event.target.value)}
                                aria-label={uiText('auto.components.757')}
                                className="h-7 w-20 rounded border border-border/60 bg-background px-1.5 text-center font-mono text-[11px] text-foreground outline-none focus:border-primary/50"
                              />
                              {uiText('auto.components.40')}
                            </label>
                            {s.price && s.price > 0 ? (
                              <span className="text-muted-text">
                                ≈ {fmt2((Number(boardQty) || 0) * s.price)} {uiText('auto.components.263')}
                              </span>
                            ) : null}
                            <button
                              type="button"
                              disabled={boardBusy}
                              onClick={() => void submitBoardOrder()}
                              className="rounded-lg border border-red-500/40 bg-red-500/15 px-2.5 py-1 text-[11px] font-semibold text-red-400 hover:bg-red-500/25 disabled:opacity-50"
                            >
                              {boardBusy ? uiText('auto.components.758') : uiText('auto.components.759')}
                            </button>
                            <button
                              type="button"
                              disabled={boardBusy}
                              onClick={() => setBoardTarget(null)}
                              className="rounded-lg border border-border/60 px-2.5 py-1 text-[11px] text-secondary-text hover:bg-hover"
                            >
                              {uiText('auto.components.295')}
                            </button>
                          </div>
                        </td>
                      </tr>
                    ) : null}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {boardLadder?.limitUpProbNote ? (
          <div className="mt-1.5 text-[10px] leading-relaxed text-muted-text">
            <span className="font-medium text-secondary-text">{uiText('auto.components.760')}</span>
            {boardLadder.limitUpProbNote}
          </div>
        ) : null}
      </div>

      {/* 今日成交明细（对齐量化模拟交易：无持仓时也展示今日已成交个股） */}
      <div className="mb-3">
        <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold text-foreground">
          <Receipt className="h-3.5 w-3.5 text-primary" />
          {uiText('auto.components.761')}
          <span className="text-[10px] font-normal text-muted-text">
            {uiText('auto.components.762')}
          </span>
        </div>
        {todayTrades.length === 0 ? (
          <div className="rounded-xl border border-border/50 bg-background/30 p-2.5 text-[11px] text-muted-text">
            {uiText('auto.components.763')}
          </div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-border/50">
            <table className="w-full min-w-[760px] border-collapse text-[11px]">
              <thead className="bg-background/50 text-muted-text">
                <tr>
                  <th className="px-2 py-1.5 text-left font-medium">{uiText('auto.components.702')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.703')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.764')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.765')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.126')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.696')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.697')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.15')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.766')}</th>
                </tr>
              </thead>
              <tbody>
                {todayTrades.map((t) => {
                  const filledQty = t.quantityFilled || t.quantity;
                  const price = t.avgFillPrice || t.referencePrice || t.limitPrice || 0;
                  const notional = price * filledQty;
                  const pnl = typeof t.realizedPnl === 'number' ? t.realizedPnl : 0;
                  const isBuy = t.side === 'buy';
                  return (
                    <tr
                      key={t.id}
                      onClick={onSelectStock ? () => onSelectStock(t.symbol) : undefined}
                      className={`border-t border-border/40 ${onSelectStock ? 'cursor-pointer hover:bg-primary/10' : ''}`}
                    >
                      <td className="px-2 py-1.5">
                        <div className="font-semibold text-foreground">{t.name || t.symbol}</div>
                        <div className="font-mono text-[9px] text-muted-text">{t.symbol}</div>
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <SourceTag source={sourceOf(t.source) ?? 'unknown'} />
                      </td>
                      <td className="px-2 py-1.5 text-center">
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                            isBuy
                              ? 'bg-red-500/15 text-red-400'
                              : 'bg-emerald-500/15 text-emerald-400'
                          }`}
                        >
                          {isBuy ? uiText('auto.components.721') : uiText('auto.components.722')}
                        </span>
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono">{fmt2(price)}</td>
                      <td className="px-2 py-1.5 text-right font-mono text-secondary-text">{fmtQty(filledQty)}</td>
                      <td className="px-2 py-1.5 text-right font-mono text-secondary-text">{fmt2(notional)}</td>
                      <td className={`px-2 py-1.5 text-right font-mono ${changeClass(pnl)}`}>
                        {pnl !== 0 ? (pnl > 0 ? '+' : '') + fmt2(pnl) : '--'}
                      </td>
                      <td className="px-2 py-1.5 text-center text-[10px] text-muted-text">
                        {t.status === 'filled' ? uiText('auto.components.767') : uiText('auto.components.768')}
                      </td>
                      <td className="px-2 py-1.5 text-center font-mono text-[10px] text-secondary-text">
                        {fmtTime(t.filledAt ?? t.createdAt)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 跟随交易清单：预设参数 → 明细确认弹窗 → 一键跟随 → 次日自动卖出 */}
      <SimFollowPanel accountId={accountId ?? null} onChanged={async () => { await reloadAccount(); }} />

      {/* 通道预留说明 */}
      <div className="mt-2 flex items-start gap-1.5 text-[10px] leading-relaxed text-muted-text">
        <Activity className="mt-0.5 h-3 w-3 shrink-0" />
        <span>
          {uiText('auto.components.769')}<span className="font-mono">/api/v1/sim</span>{uiText('auto.components.770')}<b>{uiText('auto.components.771')}</b>{uiText('auto.components.772')} {thsBridge.capabilities.supportsAutoWatch ? '✓' : '✗'}{uiText('auto.components.773')} {thsBridge.capabilities.supportsAutoTrade ? '✓' : '✗'}{uiText('auto.components.774')}
        </span>
      </div>

      {/* 需求 7：成交风控弹窗 */}
      <Modal
        open={!!riskAlert}
        title={riskAlert?.title ?? uiText('auto.components.2513')}
        width={560}
        onCancel={() => setRiskAlert(null)}
        footer={
          <button
            type="button"
            onClick={() => setRiskAlert(null)}
            className="rounded-lg border border-primary/40 bg-primary/15 px-3 py-1.5 text-xs font-semibold text-primary hover:bg-primary/25"
          >
            知道了
          </button>
        }
      >
        <div className="space-y-1.5 text-xs text-secondary-text">
          {(riskAlert?.lines ?? []).map((line, index) => (
            <div key={`${index}-${line}`} className="rounded-lg border border-border/50 bg-background/40 px-2.5 py-1.5 font-mono">
              {line}
            </div>
          ))}
          <div className="pt-1 text-[10px] text-muted-text">
            {uiText('auto.components.775')}
          </div>
        </div>
      </Modal>
    </div>
  );
};
