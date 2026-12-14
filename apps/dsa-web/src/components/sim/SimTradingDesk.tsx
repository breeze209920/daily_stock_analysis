import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import useSWR from 'swr';
import {
  Activity,
  ArrowRight,
  Bot,
  Briefcase,
  ChevronRight,
  CircleDollarSign,
  ClipboardList,
  Flame,
  LineChart,
  ListChecks,
  Maximize2,
  RefreshCw,
  ReceiptText,
  ShieldAlert,
  Sparkles,
  Target,
  TrendingDown,
  TrendingUp,
  WalletCards,
} from 'lucide-react';
import type { RealtimeQuote } from '../../api/kline';
import { simApi, type SimOrderAdvice } from '../../api/sim';
import { shortTermReviewApi, type BoardStock } from '../../api/shortTermReview';
import { useRealtimeQuotesBatch } from '../../hooks';
import { useCapitalStrategy } from '../../hooks/useCapitalStrategy';
import type { SimAutoCandidate, SimOrder, SimPosition, SimTrade } from '../../types/sim';
import { formatDateTime } from '../../utils/format';
import { cn } from '../../utils/cn';
import {
  calcT0WatchlistSignal,
  type T0CardAction,
  type T0CardSignal,
} from '../../utils/t0WatchlistSignal';
import { Button } from '../common/Button';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { InlineAlert } from '../common/InlineAlert';
import { Modal } from '../common/Modal';
import { SimFollowPanel } from './SimFollowPanel';
import { SimOrderReceipt } from './SimOrderReceipt';
import { SimOrderTicket, type SimOrderType, type SimTradeSide } from './SimOrderTicket';
import {
  Cell,
  DataTable,
  OrderStatusTag,
  Row,
  SimSegmentedControl,
  SourceTag,
  pnlClass,
  type SimSegmentItem,
} from './shared';
import { uiText } from '../../i18n/translate';

export interface SimTradingDeskProps {
  mode?: 'home' | 'page';
  visible?: boolean;
  className?: string;
  onSelectStock?: (code: string) => void;
  onOpenFullDesk?: () => void;
}

type DeskPanel = 'positions' | 'orders' | 'trades' | 'opportunities' | 'follow';
type OpportunityMode = 'auto' | 'limit-up';

interface LivePosition extends SimPosition {
  livePrice: number;
  changePct: number;
  liveMarketValue: number;
  liveUnrealizedPnl: number;
  livePnlPct: number;
  signal: T0CardSignal | null;
}

interface OrderDraft {
  symbol: string;
  name: string;
  side: SimTradeSide;
  orderType: SimOrderType;
  quantity: number;
  limitPrice: number;
  reason: string;
}

const LOT_SIZE = 100;
const ACTIONABLE_ACTIONS: T0CardAction[] = ['BUY_T', 'SELL_T', 'FORCE_SELL_T', 'BACK_VWAP'];

const money = (value: number | null | undefined, digits = 2): string => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
};

const pct = (value: number | null | undefined): string => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
};

const qty = (value: number | null | undefined): string =>
  typeof value === 'number' && Number.isFinite(value) ? String(Math.max(0, Math.floor(value))) : '--';

const alignLot = (value: number): number =>
  Math.max(0, Math.floor(Math.max(0, value) / LOT_SIZE) * LOT_SIZE);

const safeRecordList = <T extends object>(value: unknown): T[] =>
  Array.isArray(value)
    ? value.filter((item): item is T => item !== null && typeof item === 'object')
    : [];

const isToday = (iso?: string | null): boolean => {
  if (!iso) return false;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return false;
  const now = new Date();
  return (
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate()
  );
};

const sideLabel = (side: string): string => (side === 'buy' ? '买入' : '卖出');

const marketPhaseLabel = (phase?: RealtimeQuote['marketPhase']): string => {
  if (phase === 'intraday') return '交易中';
  if (phase === 'lunch_break') return '午间休市';
  if (phase === 'premarket') return '盘前';
  if (phase === 'postmarket') return '已收盘';
  if (phase === 'non_trading') return '休市';
  return '行情就绪';
};

const signalTone = (action: T0CardAction): string => {
  if (action === 'BUY_T') return 'border-red-500/30 bg-red-500/10 text-red-500';
  if (action === 'SELL_T' || action === 'FORCE_SELL_T') return 'border-emerald-500/30 bg-emerald-500/10 text-emerald-500';
  if (action === 'BACK_VWAP') return 'border-sky-500/30 bg-sky-500/10 text-sky-500';
  return 'border-border/50 bg-background/40 text-muted-text';
};

const sourceLabel = (source: string): string => {
  if (source === 'auto') return '自动';
  if (source === 'follow') return '跟随';
  if (source === 'manual') return '人工';
  return source || '未知';
};

const SourceBadge: React.FC<{ source: string }> = ({ source }) => {
  if (source === 'auto') return <SourceTag source="auto" />;
  if (source === 'manual') return <SourceTag source="manual" />;
  return (
    <span
      className={cn(
        'inline-flex items-center rounded border px-1.5 py-0.5 text-caption font-semibold',
        source === 'follow'
          ? 'border-cyan/30 bg-cyan/10 text-cyan'
          : 'border-border/50 bg-background/50 text-muted-text',
      )}
    >
      {sourceLabel(source)}
    </span>
  );
};

const MetricCell: React.FC<{
  label: string;
  value: string;
  hint?: React.ReactNode;
  tone?: string;
  loading?: boolean;
}> = ({ label, value, hint, tone = 'text-foreground', loading = false }) => (
  <div className="min-w-0 bg-background/24 px-3 py-2.5">
    <div className="truncate text-caption text-muted-text">{label}</div>
    <div className={cn('mt-1 truncate font-mono text-sm font-semibold tabular-nums', tone)}>
      {loading ? <span className="inline-block h-4 w-20 animate-pulse rounded bg-muted/60" /> : value}
    </div>
    {hint ? <div className="mt-0.5 truncate text-caption text-muted-text">{hint}</div> : null}
  </div>
);

const PanelTitle: React.FC<{
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
}> = ({ title, subtitle, actions }) => (
  <header className="flex flex-col gap-2 border-b border-border/50 px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between">
    <div className="min-w-0">
      <h3 className="text-sm font-semibold text-foreground">{title}</h3>
      {subtitle ? <p className="mt-0.5 text-caption leading-4 text-muted-text">{subtitle}</p> : null}
    </div>
    {actions ? <div className="flex shrink-0 flex-wrap items-center gap-1.5">{actions}</div> : null}
  </header>
);

const EmptyPanel: React.FC<{ title: string; description: string; action?: React.ReactNode }> = ({
  title,
  description,
  action,
}) => (
  <div className="flex min-h-[180px] flex-col items-center justify-center px-4 py-8 text-center">
    <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-muted/40 text-muted-text">
      <Briefcase className="h-5 w-5" />
    </div>
    <div className="mt-2 text-sm font-medium text-foreground">{title}</div>
    <div className="mt-1 max-w-sm text-xs leading-5 text-muted-text">{description}</div>
    {action ? <div className="mt-3">{action}</div> : null}
  </div>
);

export const SimTradingDesk: React.FC<SimTradingDeskProps> = ({
  mode = 'page',
  visible = true,
  className = '',
  onSelectStock,
  onOpenFullDesk,
}) => {
  const { strategy } = useCapitalStrategy();
  const [activePanel, setActivePanel] = useState<DeskPanel>('positions');
  const [opportunityMode, setOpportunityMode] = useState<OpportunityMode>('auto');
  const [symbol, setSymbol] = useState('');
  const [side, setSide] = useState<SimTradeSide>('buy');
  const [orderType, setOrderType] = useState<SimOrderType>('market');
  const [quantity, setQuantity] = useState('100');
  const [limitPrice, setLimitPrice] = useState('');
  const [reason, setReason] = useState('');
  const [pendingDraft, setPendingDraft] = useState<OrderDraft | null>(null);
  const [pendingAdvice, setPendingAdvice] = useState<SimOrderAdvice | null>(null);
  const [receipt, setReceipt] = useState<SimOrder | null>(null);
  const [cancelTarget, setCancelTarget] = useState<SimOrder | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const ticketRef = useRef<HTMLDivElement | null>(null);
  const seededRef = useRef(false);

  const {
    data: account,
    error: accountError,
    isLoading: accountLoading,
    isValidating: accountValidating,
    mutate: mutateAccount,
  } = useSWR('sim-account', () => simApi.getAccount(), {
    refreshInterval: 15_000,
    revalidateOnFocus: false,
  });

  const accountId = account?.id;

  const {
    data: positionsRaw,
    mutate: mutatePositions,
  } = useSWR(
    accountId ? ['sim-positions', accountId] : null,
    () => simApi.listPositions(accountId as number),
    { refreshInterval: 8_000, revalidateOnFocus: false },
  );

  const {
    data: ordersRaw,
    mutate: mutateOrders,
  } = useSWR(
    accountId ? ['sim-orders', accountId] : null,
    () => simApi.listOrders(accountId as number),
    { refreshInterval: 5_000, revalidateOnFocus: false },
  );

  const {
    data: tradesRaw,
    mutate: mutateTrades,
  } = useSWR(
    accountId ? ['sim-trades', accountId] : null,
    () => simApi.listTrades(accountId as number, 300),
    { refreshInterval: 8_000, revalidateOnFocus: false },
  );

  const {
    data: autoStatus,
    mutate: mutateAutoStatus,
  } = useSWR(
    accountId ? ['sim-auto-status', accountId] : null,
    () => simApi.getAutoStatus(),
    { refreshInterval: 15_000, revalidateOnFocus: false },
  );

  const {
    data: boardLadder,
    mutate: mutateBoardLadder,
    isValidating: boardLoading,
  } = useSWR(
    accountId && activePanel === 'opportunities' && opportunityMode === 'limit-up'
      ? 'short-term-limit-up-ladder'
      : null,
    () => shortTermReviewApi.getLimitUpLadder(),
    { refreshInterval: 5 * 60_000, revalidateOnFocus: false, dedupingInterval: 60_000 },
  );

  const positions = useMemo(() => safeRecordList<SimPosition>(positionsRaw), [positionsRaw]);
  const orders = useMemo(() => safeRecordList<SimOrder>(ordersRaw), [ordersRaw]);
  const trades = useMemo(() => safeRecordList<SimTrade>(tradesRaw), [tradesRaw]);
  const candidates = useMemo(
    () => safeRecordList<SimAutoCandidate>(autoStatus?.candidates),
    [autoStatus?.candidates],
  );
  const boardStocks = useMemo(
    () => safeRecordList<BoardStock>(boardLadder?.boardStocks),
    [boardLadder?.boardStocks],
  );

  const quoteCodes = useMemo(() => {
    const codes = new Set<string>();
    positions.forEach((item) => {
      if (item.symbol) codes.add(item.symbol);
    });
    if (symbol) codes.add(symbol);
    return Array.from(codes);
  }, [positions, symbol]);
  const { quotes, refresh: refreshQuotes, isLoading: quotesLoading } = useRealtimeQuotesBatch(
    quoteCodes,
    { enabled: visible, keepQuotesWhenDisabled: true },
  );
  const selectedQuote = quotes.get(symbol);
  const selectedCandidate = candidates.find((item) => item.code === symbol);
  const selectedBoardStock = boardStocks.find((item) => item.code === symbol);
  const fallbackPrice = selectedCandidate?.close ?? selectedBoardStock?.price ?? 0;
  const fallbackName = selectedCandidate?.name ?? selectedBoardStock?.name ?? '';
  const fallbackChangePct = selectedCandidate?.changePct ?? selectedBoardStock?.pctChg ?? undefined;
  const draftExecutionPrice = pendingDraft
    ? pendingDraft.orderType === 'limit'
      ? pendingDraft.limitPrice
      : pendingAdvice?.referencePrice || fallbackPrice || 0
    : 0;
  const draftEstimatedAmount =
    pendingAdvice?.estimatedNotional && pendingAdvice.estimatedNotional > 0
      ? pendingAdvice.estimatedNotional
      : draftExecutionPrice * (pendingDraft?.quantity ?? 0);
  const draftEstimatedFee =
    draftEstimatedAmount > 0 ? Math.max(5, pendingAdvice?.estimatedFee ?? 0) : 0;

  useEffect(() => {
    if (seededRef.current || symbol) return;
    const firstHeld = positions[0]?.symbol;
    const firstCandidate = candidates[0]?.code;
    const next = firstHeld || firstCandidate || '';
    if (next) {
      seededRef.current = true;
      setSymbol(next);
      const position = positions.find((item) => item.symbol === next);
      if (Number(position?.availableQuantity ?? 0) > 0) setSide('sell');
    }
  }, [candidates, positions, symbol]);

  useEffect(() => {
    if (!selectedQuote?.price || orderType !== 'limit' || Number(limitPrice) > 0) return;
    setLimitPrice(selectedQuote.price.toFixed(2));
  }, [limitPrice, orderType, selectedQuote?.price]);

  const livePositions = useMemo<LivePosition[]>(
    () =>
      positions.map((position) => {
        const quote = quotes.get(position.symbol);
        const livePrice =
          quote?.price && quote.price > 0
            ? quote.price
            : position.lastPrice > 0
              ? position.lastPrice
              : position.avgCost;
        const costValue = position.avgCost * position.quantity;
        const liveMarketValue = livePrice * position.quantity;
        const liveUnrealizedPnl = liveMarketValue - costValue;
        return {
          ...position,
          livePrice,
          changePct: quote?.changePct ?? 0,
          liveMarketValue,
          liveUnrealizedPnl,
          livePnlPct: costValue > 0 ? (liveUnrealizedPnl / costValue) * 100 : 0,
          signal: quote ? calcT0WatchlistSignal(quote, [], strategy) : null,
        };
      }),
    [positions, quotes, strategy],
  );

  const signals = useMemo(
    () => livePositions.filter((item) => item.signal && ACTIONABLE_ACTIONS.includes(item.signal.action)),
    [livePositions],
  );

  const pendingOrders = useMemo(
    () => orders.filter((item) => item.status === 'pending' || item.status === 'partially_filled'),
    [orders],
  );

  const todayOrders = useMemo(
    () =>
      orders.filter(
        (item) =>
          (item.status === 'filled' || item.status === 'partially_filled') &&
          (item.quantityFilled ?? 0) > 0 &&
          isToday(item.filledAt ?? item.createdAt),
      ),
    [orders],
  );

  const todayTrades = useMemo(
    () => trades.filter((item) => isToday(item.createdAt)),
    [trades],
  );

  const equity = account?.equity;
  const liveMarketValue = livePositions.reduce((sum, item) => sum + item.liveMarketValue, 0);
  const liveUnrealizedPnl = livePositions.reduce((sum, item) => sum + item.liveUnrealizedPnl, 0);
  const cashAvailable = equity?.cashAvailable ?? account?.cashAvailable ?? 0;
  const totalEquity = equity?.equity ?? cashAvailable + liveMarketValue;
  const todayRealizedPnl = todayOrders.reduce((sum, item) => sum + (item.realizedPnl || 0), 0);
  const todayNotional = todayTrades.reduce((sum, item) => sum + (item.notional || item.price * item.quantity), 0);
  const autoRunning = Boolean(autoStatus?.enabled);

  const hasUndoWindow = orders.some(
    (item) =>
      item.source === 'manual' &&
      item.side === 'buy' &&
      item.status === 'filled' &&
      item.manualUndoEligible === true,
  );
  useEffect(() => {
    if (!hasUndoWindow) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(timer);
  }, [hasUndoWindow]);

  const manualUndoRemaining = (order: SimOrder): number | null => {
    if (
      order.source !== 'manual' ||
      order.side !== 'buy' ||
      order.status !== 'filled' ||
      order.manualUndoEligible !== true
    ) {
      return null;
    }
    const deadline = order.manualUndoDeadline ? Date.parse(order.manualUndoDeadline) : NaN;
    if (!Number.isFinite(deadline)) return null;
    const remaining = Math.floor((deadline - now) / 1_000);
    return remaining > 0 ? remaining : null;
  };

  useEffect(() => {
    if (!receipt) return;
    const latest = orders.find((item) => item.id === receipt.id);
    if (
      latest &&
      (latest.status !== receipt.status ||
        latest.quantityFilled !== receipt.quantityFilled ||
        latest.avgFillPrice !== receipt.avgFillPrice)
    ) {
      setReceipt(latest);
    }
  }, [orders, receipt]);

  const refreshAll = useCallback(async () => {
    await Promise.all([
      mutateAccount(),
      mutatePositions(),
      mutateOrders(),
      mutateTrades(),
      mutateAutoStatus(),
    ]);
  }, [mutateAccount, mutateAutoStatus, mutateOrders, mutatePositions, mutateTrades]);

  const handleRefresh = useCallback(() => {
    setNotice(null);
    setError(null);
    refreshQuotes();
    void refreshAll();
  }, [refreshAll, refreshQuotes]);

  const openTicket = useCallback(
    (
      code: string,
      nextSide: SimTradeSide,
      options?: { quantity?: number; limitPrice?: number; reason?: string; name?: string },
    ) => {
      const position = positions.find((item) => item.symbol === code);
      setSymbol(code);
      setSide(nextSide);
      setOrderType(options?.limitPrice && options.limitPrice > 0 ? 'limit' : 'market');
      setLimitPrice(options?.limitPrice && options.limitPrice > 0 ? options.limitPrice.toFixed(2) : '');
      setQuantity(String(Math.max(LOT_SIZE, alignLot(options?.quantity ?? LOT_SIZE))));
      setReason(options?.reason ?? (position?.name ? `${nextSide === 'buy' ? '加仓' : '减仓'} ${position.name}` : ''));
      setNotice(null);
      setError(null);
      window.requestAnimationFrame(() => {
        ticketRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      });
    },
    [positions],
  );

  const submitDraft = async () => {
    if (!accountId || !pendingDraft) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const order = await simApi.createOrder(accountId, {
        symbol: pendingDraft.symbol,
        side: pendingDraft.side,
        quantity: pendingDraft.quantity,
        orderType: pendingDraft.orderType,
        limitPrice: pendingDraft.limitPrice,
        name: pendingDraft.name,
        reason: pendingDraft.reason,
        note: '交易工作台人工下单',
      });
      setPendingDraft(null);
      setPendingAdvice(null);
      setReceipt(order);
      setNotice(
        order.status === 'filled'
          ? `${order.name || order.symbol} ${sideLabel(order.side)} ${order.quantityFilled} 股已成交`
          : `${order.name || order.symbol} 委托已提交，当前状态：${order.status === 'pending' ? '等待撮合' : order.status}`,
      );
      await refreshAll();
      window.setTimeout(() => void refreshAll(), 1_800);
    } catch (err) {
      setError(err instanceof Error ? err.message : '委托提交失败');
      setPendingDraft(null);
      setPendingAdvice(null);
    } finally {
      setBusy(false);
    }
  };

  const confirmCancel = async () => {
    if (!accountId || !cancelTarget) return;
    setBusy(true);
    setError(null);
    try {
      await simApi.cancelOrder(accountId, cancelTarget.id);
      const isUndo = cancelTarget.status === 'filled' && cancelTarget.side === 'buy';
      setNotice(
        isUndo
          ? `${cancelTarget.name || cancelTarget.symbol} 的人工建仓已撤销`
          : `${cancelTarget.name || cancelTarget.symbol} 的委托已撤销`,
      );
      setCancelTarget(null);
      await refreshAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : '撤单失败');
    } finally {
      setBusy(false);
    }
  };

  const handleTicketSubmit = (advice: SimOrderAdvice | null) => {
    const position = positions.find((item) => item.symbol === symbol);
    setPendingAdvice(advice);
    setPendingDraft({
      symbol,
      name: selectedQuote?.stockName || position?.name || symbol,
      side,
      orderType,
      quantity: Number(quantity),
      limitPrice: orderType === 'limit' ? Number(limitPrice) : 0,
      reason: reason.trim() || '交易工作台人工下单',
    });
  };

  const tabItems: SimSegmentItem<DeskPanel>[] = [
    { value: 'positions', label: '持仓', count: livePositions.length, icon: WalletCards },
    { value: 'orders', label: '委托', count: pendingOrders.length, icon: ClipboardList },
    { value: 'trades', label: '成交', count: todayOrders.length, icon: ReceiptText },
    {
      value: 'opportunities',
      label: '机会',
      count: candidates.length + boardStocks.length,
      icon: Sparkles,
    },
    { value: 'follow', label: '跟随计划', icon: ListChecks },
  ];

  const renderPositions = () => (
    <div className="rounded-lg border border-border/60 bg-card/70">
      <PanelTitle
        title={uiText('auto.components.2419')}
        subtitle={uiText('auto.components.2420')}
        actions={
          <>
            {signals.length > 0 ? (
              <span className="inline-flex items-center gap-1 rounded border border-warning/30 bg-warning/10 px-2 py-1 text-caption font-medium text-warning">
                <ShieldAlert className="h-3 w-3" />
                {signals.length} 条交易信号
              </span>
            ) : null}
            <Button size="sm" variant="ghost" onClick={() => void refreshAll()} disabled={busy}>
              <RefreshCw className="h-3.5 w-3.5" />
              刷新
            </Button>
          </>
        }
      />
      {livePositions.length === 0 ? (
        <EmptyPanel
          title={uiText('auto.components.2421')}
          description={uiText('auto.components.2422')}
          action={
            <Button size="sm" variant="secondary" onClick={() => openTicket(symbol || candidates[0]?.code || '', 'buy')}>
              开始买入
            </Button>
          }
        />
      ) : (
        <DataTable
          head={['股票', '现价', '涨跌', '持仓 / 可用', '成本', '市值', '浮动盈亏', '盈亏率', '信号', '操作']}
          minWidthClass="min-w-[980px]"
          className="rounded-none border-0"
        >
          {livePositions.map((position) => (
            <Row
              key={position.id}
              className="cursor-pointer"
            >
              <Cell>
                <button
                  type="button"
                  onClick={() => openTicket(position.symbol, 'buy')}
                  className="text-left"
                >
                  <span className="block text-xs font-semibold text-foreground">{position.name || position.symbol}</span>
                  <span className="mt-0.5 block font-mono text-caption text-muted-text">{position.symbol}</span>
                </button>
              </Cell>
              <Cell className="font-mono font-semibold">{money(position.livePrice)}</Cell>
              <Cell className={cn('font-mono', pnlClass(position.changePct))}>{pct(position.changePct)}</Cell>
              <Cell className="font-mono text-secondary-text">
                {qty(position.quantity)} / {qty(position.availableQuantity)}
              </Cell>
              <Cell className="font-mono">{money(position.avgCost)}</Cell>
              <Cell className="font-mono">{money(position.liveMarketValue)}</Cell>
              <Cell className={cn('font-mono font-semibold', pnlClass(position.liveUnrealizedPnl))}>
                {position.liveUnrealizedPnl > 0 ? '+' : ''}
                {money(position.liveUnrealizedPnl)}
              </Cell>
              <Cell className={cn('font-mono', pnlClass(position.livePnlPct))}>
                {pct(position.livePnlPct)}
              </Cell>
              <Cell>
                {position.signal && ACTIONABLE_ACTIONS.includes(position.signal.action) ? (
                  <span
                    data-tooltip={position.signal.reason}
                    className={cn(
                      'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption font-semibold',
                      signalTone(position.signal.action),
                    )}
                  >
                    {position.signal.action === 'BUY_T' ? (
                      <TrendingUp className="h-3 w-3" />
                    ) : (
                      <TrendingDown className="h-3 w-3" />
                    )}
                    {position.signal.label}
                  </span>
                ) : (
                  <span className="text-caption text-muted-text">{uiText('auto.components.1491')}</span>
                )}
              </Cell>
              <Cell>
                <div className="flex items-center justify-end gap-1">
                  <Button
                    size="xsm"
                    variant="danger-subtle"
                    onClick={() => openTicket(position.symbol, 'buy', { quantity: LOT_SIZE, name: position.name })}
                  >
                    {uiText('auto.components.1524')}
                  </Button>
                  <Button
                    size="xsm"
                    variant="secondary"
                    disabled={position.availableQuantity <= 0}
                    onClick={() =>
                      openTicket(position.symbol, 'sell', {
                        quantity: position.availableQuantity,
                        name: position.name,
                      })
                    }
                  >
                    {uiText('auto.components.1525')}
                  </Button>
                  {onSelectStock ? (
                    <Button
                      size="xsm"
                      variant="ghost"
                      aria-label={`查看 ${position.name || position.symbol} 走势`}
                      onClick={() => onSelectStock(position.symbol)}
                    >
                      <LineChart className="h-3.5 w-3.5" />
                    </Button>
                  ) : null}
                </div>
              </Cell>
            </Row>
          ))}
        </DataTable>
      )}
    </div>
  );

  const renderOrders = () => (
    <div className="rounded-lg border border-border/60 bg-card/70">
      <PanelTitle
        title={uiText('auto.components.2423')}
        subtitle={uiText('auto.components.2424')}
        actions={
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={() => {
              if (!accountId) return;
              setBusy(true);
              void simApi
                .settleOrders(accountId)
                .then((result) => setNotice(result.filledCount ? `撮合成交 ${result.filledCount} 笔` : '当前没有可成交挂单'))
                .catch((err) => setError(err instanceof Error ? err.message : '撮合失败'))
                .finally(() => {
                  setBusy(false);
                  void refreshAll();
                });
            }}
          >
            <Activity className="h-3.5 w-3.5" />
            撮合挂单
          </Button>
        }
      />
      <DataTable
        head={['时间', '股票', '方向', '类型 / 价格', '数量 / 已成交', '成交均价', '手续费', '来源', '状态', '操作']}
        isEmpty={orders.length === 0}
        empty="暂无委托记录。提交买入或卖出后，会自动出现在这里。"
        minWidthClass="min-w-[1040px]"
        className="rounded-none border-0"
      >
        {orders.map((order) => {
          const undoRemaining = manualUndoRemaining(order);
          const canCancel = order.status === 'pending' || order.status === 'partially_filled';
          return (
            <Row key={order.id}>
              <Cell className="text-labelToken text-secondary-text">{formatDateTime(order.createdAt)}</Cell>
              <Cell>
                <span className="block text-xs font-semibold text-foreground">{order.name || order.symbol}</span>
                <span className="mt-0.5 block font-mono text-caption text-muted-text">{order.symbol}</span>
              </Cell>
              <Cell>
                <span
                  className={cn(
                    'inline-flex rounded px-1.5 py-0.5 text-caption font-semibold',
                    order.side === 'buy' ? 'bg-red-500/10 text-red-500' : 'bg-emerald-500/10 text-emerald-500',
                  )}
                >
                  {sideLabel(order.side)}
                </span>
              </Cell>
              <Cell className="font-mono text-labelToken">
                {order.orderType === 'limit' ? `限价 ${money(order.limitPrice)}` : uiText('auto.components.2342')}
              </Cell>
              <Cell className="font-mono text-labelToken">
                {qty(order.quantity)} / {qty(order.quantityFilled)}
              </Cell>
              <Cell className="font-mono">{order.quantityFilled > 0 ? money(order.avgFillPrice) : '--'}</Cell>
              <Cell className="font-mono text-secondary-text">{money(order.fee)}</Cell>
              <Cell><SourceBadge source={order.source} /></Cell>
              <Cell>
                <div className="flex items-center gap-1.5">
                  <OrderStatusTag status={order.status} />
                  {order.undoReverted ? <span className="text-caption text-warning">{uiText('auto.components.2425')}</span> : null}
                </div>
              </Cell>
              <Cell>
                <div className="flex items-center justify-end gap-1">
                  {canCancel ? (
                    <Button size="xsm" variant="danger-subtle" onClick={() => setCancelTarget(order)}>
                      {uiText('auto.components.2426')}
                    </Button>
                  ) : undoRemaining !== null ? (
                    <>
                      <Button size="xsm" variant="ghost" onClick={() => setCancelTarget(order)}>
                        {uiText('auto.components.2427')}
                      </Button>
                      <span className="font-mono text-caption text-muted-text">
                        {Math.floor(undoRemaining / 60)}:{String(undoRemaining % 60).padStart(2, '0')}
                      </span>
                    </>
                  ) : (
                    <span className="text-caption text-muted-text">--</span>
                  )}
                </div>
              </Cell>
            </Row>
          );
        })}
      </DataTable>
    </div>
  );

  const renderTrades = () => (
    <div className="rounded-lg border border-border/60 bg-card/70">
      <PanelTitle
        title={uiText('auto.components.2428')}
        subtitle={uiText('auto.components.2429')}
        actions={
          <span className="font-mono text-caption text-muted-text">
            今日 {todayTrades.length} 笔 · 成交额 {money(todayNotional)}
          </span>
        }
      />
      <DataTable
        head={['成交时间', '股票', '方向', '成交价', '数量', '成交额', '费用', '已实现盈亏', '来源']}
        isEmpty={trades.length === 0}
        empty="暂无成交记录。委托撮合成功后，这里会保留完整成交信息。"
        minWidthClass="min-w-[920px]"
        className="rounded-none border-0"
      >
        {trades.map((trade) => (
          <Row key={trade.id}>
            <Cell className="text-labelToken text-secondary-text">{formatDateTime(trade.createdAt)}</Cell>
            <Cell>
              <span className="block text-xs font-semibold text-foreground">{trade.name || trade.symbol}</span>
              <span className="mt-0.5 block font-mono text-caption text-muted-text">{trade.symbol}</span>
            </Cell>
            <Cell>
              <span
                className={cn(
                  'inline-flex rounded px-1.5 py-0.5 text-caption font-semibold',
                  trade.side === 'buy' ? 'bg-red-500/10 text-red-500' : 'bg-emerald-500/10 text-emerald-500',
                )}
              >
                {sideLabel(trade.side)}
              </span>
            </Cell>
            <Cell className="font-mono font-semibold">{money(trade.price)}</Cell>
            <Cell className="font-mono">{qty(trade.quantity)}</Cell>
            <Cell className="font-mono">{money(trade.notional || trade.price * trade.quantity)}</Cell>
            <Cell className="font-mono text-secondary-text">{money(trade.fee)}</Cell>
            <Cell className={cn('font-mono font-semibold', pnlClass(trade.realizedPnl))}>
              {trade.realizedPnl ? `${trade.realizedPnl > 0 ? '+' : ''}${money(trade.realizedPnl)}` : '--'}
            </Cell>
            <Cell><SourceBadge source={trade.source} /></Cell>
          </Row>
        ))}
      </DataTable>
    </div>
  );

  const renderOpportunities = () => (
    <div className="rounded-lg border border-border/60 bg-card/70">
      <PanelTitle
        title={uiText('auto.components.2430')}
        subtitle={uiText('auto.components.2431')}
        actions={
          <div className="flex items-center gap-1.5">
            <div className="flex rounded-md border border-border/60 bg-background/40 p-0.5">
              {([
                { value: 'auto', label: '自动选股', icon: Sparkles },
                { value: 'limit-up', label: '涨停梯队', icon: Flame },
              ] as const).map((item) => {
                const Icon = item.icon;
                const selected = opportunityMode === item.value;
                return (
                  <button
                    key={item.value}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => setOpportunityMode(item.value)}
                    className={cn(
                      'inline-flex h-7 items-center gap-1 rounded px-2 text-caption font-medium transition-colors',
                      selected ? 'bg-card text-foreground shadow-sm' : 'text-muted-text hover:text-foreground',
                    )}
                  >
                    <Icon className="h-3 w-3" />
                    {item.label}
                  </button>
                );
              })}
            </div>
            {opportunityMode === 'limit-up' ? (
              <Button
                size="xsm"
                variant="ghost"
                isLoading={boardLoading}
                onClick={() => void mutateBoardLadder()}
              >
                <RefreshCw className="h-3 w-3" />
                刷新
              </Button>
            ) : null}
          </div>
        }
      />
      {opportunityMode === 'auto' ? (
        <DataTable
          head={['股票', '现价', '涨跌', '评分', '上涨概率', '买点', '仓位依据', '操作']}
          isEmpty={candidates.length === 0}
          empty="自动选股候选尚未就绪。启动自动操盘或等待量化快照生成后，这里会显示候选。"
          minWidthClass="min-w-[880px]"
          className="rounded-none border-0"
        >
          {candidates.map((candidate) => (
            <Row key={candidate.code}>
              <Cell>
                <span className="block text-xs font-semibold text-foreground">{candidate.name || candidate.code}</span>
                <span className="mt-0.5 block font-mono text-caption text-muted-text">{candidate.code}</span>
              </Cell>
              <Cell className="font-mono font-semibold">{money(candidate.close)}</Cell>
              <Cell className={cn('font-mono', pnlClass(candidate.changePct))}>{pct(candidate.changePct)}</Cell>
              <Cell className="font-mono">{money(candidate.score, 1)}</Cell>
              <Cell className="font-mono">{money(candidate.probabilityPct, 1)}%</Cell>
              <Cell>
                <span className="text-labelToken text-secondary-text">{candidate.entryLabel || '--'}</span>
                <span className="ml-1 font-mono text-caption text-muted-text">{money(candidate.entryScore, 0)}</span>
              </Cell>
              <Cell className="max-w-[260px] truncate text-caption text-muted-text">
                <span className="block truncate" data-tooltip={candidate.reason}>
                  {candidate.reason || candidate.fourPrice?.engineTier || uiText('auto.components.2432')}
                </span>
              </Cell>
              <Cell>
                <div className="flex items-center justify-end gap-1">
                  <Button
                    size="xsm"
                    variant="danger-subtle"
                    onClick={() =>
                      openTicket(candidate.code, 'buy', {
                        quantity: LOT_SIZE,
                        reason: candidate.entryLabel || '自动选股候选',
                        name: candidate.name,
                      })
                    }
                  >
                    {uiText('auto.components.721')}
                  </Button>
                  {onSelectStock ? (
                    <Button
                      size="xsm"
                      variant="ghost"
                      aria-label={`查看 ${candidate.name || candidate.code} 走势`}
                      onClick={() => onSelectStock(candidate.code)}
                    >
                      <LineChart className="h-3.5 w-3.5" />
                    </Button>
                  ) : null}
                </div>
              </Cell>
            </Row>
          ))}
        </DataTable>
      ) : (
        <DataTable
          head={['股票', '梯队', '涨停价', '板块', '综合分', '上涨概率', '封板资金', '操作']}
          isEmpty={boardStocks.length === 0}
          empty={boardLoading ? '正在加载涨停梯队...' : '当前没有可展示的涨停梯队数据。'}
          minWidthClass="min-w-[860px]"
          className="rounded-none border-0"
        >
          {boardStocks.slice(0, 20).map((stock: BoardStock) => (
            <Row key={stock.code}>
              <Cell>
                <span className="block text-xs font-semibold text-foreground">{stock.name || stock.code}</span>
                <span className="mt-0.5 block font-mono text-caption text-muted-text">{stock.code}</span>
              </Cell>
              <Cell>
                <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-caption font-semibold text-amber-500">
                  {stock.boardCount > 1 ? `${stock.boardCount} 连板` : uiText('auto.components.729')}
                </span>
              </Cell>
              <Cell className="font-mono font-semibold text-danger">{money(stock.price)}</Cell>
              <Cell className="max-w-[150px] truncate text-labelToken text-secondary-text">{stock.industry || '--'}</Cell>
              <Cell className="font-mono">{money(stock.compositeScore ?? stock.promoteScore, 1)}</Cell>
              <Cell className="font-mono">
                {stock.limitUpProb == null ? '--' : `${stock.limitUpProb.toFixed(1)}%`}
              </Cell>
              <Cell className="font-mono text-secondary-text">
                {stock.sealAmountYi == null ? '--' : `${money(stock.sealAmountYi)} 亿`}
              </Cell>
              <Cell>
                <div className="flex items-center justify-end gap-1">
                  <Button
                    size="xsm"
                    variant="danger-subtle"
                    disabled={!stock.price || stock.price <= 0}
                    onClick={() =>
                      openTicket(stock.code, 'buy', {
                        quantity: LOT_SIZE,
                        limitPrice: stock.price ?? 0,
                        reason: `打板 ${stock.boardCount} 连板 ${stock.limitStat}`,
                        name: stock.name,
                      })
                    }
                  >
                    {uiText('auto.components.753')}
                  </Button>
                  {onSelectStock ? (
                    <Button
                      size="xsm"
                      variant="ghost"
                      aria-label={`查看 ${stock.name || stock.code} 走势`}
                      onClick={() => onSelectStock(stock.code)}
                    >
                      <LineChart className="h-3.5 w-3.5" />
                    </Button>
                  ) : null}
                </div>
              </Cell>
            </Row>
          ))}
        </DataTable>
      )}
    </div>
  );

  const activeContent =
    activePanel === 'positions'
      ? renderPositions()
      : activePanel === 'orders'
        ? renderOrders()
        : activePanel === 'trades'
          ? renderTrades()
          : activePanel === 'opportunities'
            ? renderOpportunities()
            : accountId
              ? <SimFollowPanel accountId={accountId} onChanged={refreshAll} />
              : (
                <EmptyPanel
                  title={uiText('auto.components.2433')}
                  description={uiText('auto.components.2434')}
                />
              );

  return (
    <div
      data-testid="sim-trading-desk"
      data-mode={mode}
      className={cn('flex min-w-0 flex-col gap-3', className)}
    >
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 items-center gap-2">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-cyan/10 text-cyan ring-1 ring-cyan/20">
            <CircleDollarSign className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <h2 className="text-sm font-semibold text-foreground sm:text-base">
                {uiText('auto.components.2435')}
              </h2>
              <span className="inline-flex items-center gap-1 rounded border border-border/60 bg-background/45 px-1.5 py-0.5 text-caption text-muted-text">
                <span className={cn('h-1.5 w-1.5 rounded-full', account ? 'bg-success' : 'bg-warning')} />
                {account?.name || (accountLoading ? uiText('auto.components.2436') : uiText('auto.components.2437'))}
              </span>
              <span className="inline-flex items-center gap-1 rounded border border-border/60 bg-background/45 px-1.5 py-0.5 text-caption text-muted-text">
                <Bot className={cn('h-3 w-3', autoRunning ? 'text-success' : 'text-muted-text')} />
                {uiText('auto.components.672')} {autoRunning ? uiText('auto.components.673') : uiText('auto.components.674')}
              </span>
              <span className="inline-flex items-center gap-1 rounded border border-border/60 bg-background/45 px-1.5 py-0.5 text-caption text-muted-text">
                <Activity className={cn('h-3 w-3', quotesLoading || accountValidating ? 'animate-pulse text-primary' : 'text-success')} />
                {selectedQuote ? marketPhaseLabel(selectedQuote.marketPhase) : uiText('auto.components.2438')}
              </span>
            </div>
            <p className="mt-0.5 text-caption text-muted-text">
              {uiText('auto.components.2439')}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <Button
            size="sm"
            variant="ghost"
            onClick={handleRefresh}
            isLoading={accountValidating}
            loadingText={uiText('auto.components.677')}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            {uiText('auto.components.547')}
          </Button>
          {mode === 'home' && onOpenFullDesk ? (
            <Button size="sm" variant="secondary" onClick={onOpenFullDesk}>
              <Maximize2 className="h-3.5 w-3.5" />
              {uiText('auto.components.2440')}
            </Button>
          ) : null}
        </div>
      </div>

      {accountError ? (
        <InlineAlert
          variant="danger"
          message={accountError instanceof Error ? accountError.message : '模拟账户加载失败'}
          action={<Button size="sm" variant="outline" onClick={() => void mutateAccount()}>重试</Button>}
        />
      ) : null}
      {error ? <InlineAlert variant="danger" message={error} /> : null}
      {notice ? <InlineAlert variant="success" message={notice} /> : null}

      <div className="grid grid-cols-2 overflow-hidden rounded-lg border border-border/60 bg-card/72 sm:grid-cols-3 xl:grid-cols-5">
        <MetricCell
          label={uiText('auto.components.679')}
          value={money(totalEquity)}
          hint={equity ? `收益率 ${pct(equity.totalReturnPct)}` : uiText('auto.components.2607')}
          tone="text-cyan"
          loading={accountLoading}
        />
        <MetricCell
          label={uiText('auto.components.680')}
          value={money(cashAvailable)}
          hint={`冻结 ${money(equity?.cashFrozen ?? account?.cashFrozen ?? 0)}`}
          loading={accountLoading}
        />
        <MetricCell
          label={uiText('auto.components.681')}
          value={money(liveMarketValue)}
          hint={`${livePositions.length} 只持仓`}
          loading={accountLoading}
        />
        <MetricCell
          label={uiText('auto.components.682')}
          value={`${liveUnrealizedPnl > 0 ? '+' : ''}${money(liveUnrealizedPnl)}`}
          hint={uiText('auto.components.2441')}
          tone={pnlClass(liveUnrealizedPnl)}
          loading={accountLoading}
        />
        <MetricCell
          label={uiText('auto.components.683')}
          value={`${todayOrders.length} 笔`}
          hint={`已实现 ${todayRealizedPnl > 0 ? '+' : ''}${money(todayRealizedPnl)}`}
          tone={pnlClass(todayRealizedPnl)}
          loading={accountLoading}
        />
      </div>

      {signals.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-labelToken text-warning">
          <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
          <span className="font-medium">{uiText('auto.components.2442')} {signals.length} {uiText('auto.components.2443')}</span>
          {signals.slice(0, 2).map((position) => (
            <button
              key={position.symbol}
              type="button"
              onClick={() => openTicket(position.symbol, position.signal?.action === 'BUY_T' ? 'buy' : 'sell', {
                quantity: position.signal?.action === 'BUY_T'
                  ? LOT_SIZE
                  : Math.max(LOT_SIZE, alignLot(position.availableQuantity / 2)),
                reason: position.signal?.reason,
                name: position.name,
              })}
              className="rounded border border-warning/30 bg-background/30 px-1.5 py-0.5 text-caption hover:bg-warning/15"
            >
              {position.name || position.symbol} · {position.signal?.label}
            </button>
          ))}
          <button
            type="button"
            onClick={() => setActivePanel('positions')}
            className="ml-auto inline-flex items-center gap-0.5 text-caption font-medium hover:underline"
          >
            {uiText('auto.components.2444')}
            <ChevronRight className="h-3 w-3" />
          </button>
        </div>
      ) : null}

      <div className="grid min-w-0 gap-3 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="order-2 min-w-0 xl:order-1">
          <div className="mb-2 flex min-w-0 flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <SimSegmentedControl<DeskPanel>
              label={uiText('auto.components.2445')}
              value={activePanel}
              onChange={setActivePanel}
              items={tabItems}
              className="min-w-0"
            />
            {activePanel === 'opportunities' ? (
              <span className="inline-flex items-center gap-1 text-caption text-muted-text">
                <Target className="h-3 w-3" />
                {uiText('auto.components.2446')} {candidates.length} {uiText('auto.components.292')}
              </span>
            ) : null}
          </div>
          {activeContent}
        </div>

        <div ref={ticketRef} className="order-1 min-w-0 xl:order-2">
          <div className="xl:sticky xl:top-2">
            <SimOrderTicket
              accountId={accountId ?? 0}
              symbol={symbol}
              onSymbolChange={setSymbol}
              side={side}
              onSideChange={setSide}
              orderType={orderType}
              onOrderTypeChange={setOrderType}
              quantity={quantity}
              onQuantityChange={setQuantity}
              limitPrice={limitPrice}
              onLimitPriceChange={setLimitPrice}
              reason={reason}
              onReasonChange={setReason}
              positions={positions}
              availableCash={cashAvailable}
              quote={selectedQuote}
              fallbackPrice={fallbackPrice ?? 0}
              fallbackName={fallbackName}
              fallbackChangePct={fallbackChangePct ?? undefined}
              busy={busy}
              disabled={!accountId || Boolean(accountError)}
              onSubmit={handleTicketSubmit}
            />
            {mode === 'page' ? (
              <div className="mt-2 flex items-start gap-1.5 rounded-lg border border-border/50 bg-background/30 px-2.5 py-2 text-caption leading-4 text-muted-text">
                <ArrowRight className="mt-0.5 h-3 w-3 shrink-0" />
                <span>
                  {uiText('auto.components.2447')}
                </span>
              </div>
            ) : null}
          </div>
        </div>
      </div>

      <Modal
        open={Boolean(pendingDraft)}
        title={uiText('auto.components.2448')}
        width={540}
        onCancel={() => {
          if (busy) return;
          setPendingDraft(null);
          setPendingAdvice(null);
        }}
        footer={
          <>
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => {
                setPendingDraft(null);
                setPendingAdvice(null);
              }}
            >
              取消
            </Button>
            <Button
              variant={pendingDraft?.side === 'buy' ? 'danger' : 'secondary'}
              isLoading={busy}
              onClick={() => void submitDraft()}
              className={pendingDraft?.side === 'buy' ? 'bg-red-600 hover:bg-red-500' : 'bg-emerald-600 text-white hover:bg-emerald-500'}
            >
              确认{ pendingDraft?.side === 'buy' ? '买入' : '卖出' }
            </Button>
          </>
        }
      >
        {pendingDraft ? (
          <div className="space-y-3">
            <div className="rounded-lg border border-border/60 bg-background/35 px-3 py-3">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                <span className="text-base font-semibold text-foreground">{pendingDraft.name}</span>
                <span className="font-mono text-xs text-muted-text">{pendingDraft.symbol}</span>
                <span
                  className={cn(
                    'ml-auto rounded px-1.5 py-0.5 text-caption font-semibold',
                    pendingDraft.side === 'buy'
                      ? 'bg-red-500/10 text-red-500'
                      : 'bg-emerald-500/10 text-emerald-500',
                  )}
                >
                  {pendingDraft.side === 'buy' ? uiText('auto.components.721') : uiText('auto.components.722')}
                </span>
              </div>
              <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-xs text-secondary-text">
                <span>{uiText('auto.components.2449')}{pendingDraft.orderType === 'limit' ? uiText('auto.components.2341') : uiText('auto.components.2342')}</span>
                <span>{uiText('auto.components.2450')}{pendingDraft.orderType === 'limit' ? money(pendingDraft.limitPrice) : uiText('auto.components.884')}</span>
                <span>{uiText('auto.components.2451')}{qty(pendingDraft.quantity)} {uiText('auto.components.40')}</span>
                <span>
                  {uiText('auto.components.2452')}
                  {money(draftEstimatedAmount)}
                </span>
                <span>
                  {uiText('auto.components.2453')}{money(draftEstimatedFee)}
                </span>
              </div>
            </div>
            {pendingAdvice?.warnings?.length ? (
              <div className="rounded-md border border-warning/30 bg-warning/10 px-2.5 py-2 text-labelToken text-warning">
                {pendingAdvice.warnings.slice(0, 3).map((warning) => (
                  <div key={warning}>· {warning}</div>
                ))}
              </div>
            ) : null}
            <p className="text-labelToken leading-5 text-muted-text">
              {uiText('auto.components.2454')}
            </p>
          </div>
        ) : null}
      </Modal>

      <ConfirmDialog
        isOpen={Boolean(cancelTarget)}
        title={cancelTarget?.status === 'filled' ? uiText('auto.components.2427') : uiText('auto.components.2608')}
        message={
          cancelTarget?.status === 'filled'
            ? `确认撤销 ${cancelTarget?.name || cancelTarget?.symbol} 的人工买入建仓？系统会按当前可回滚数量处理。`
            : `确认撤销 ${cancelTarget?.name || cancelTarget?.symbol} 的未成交委托？`
        }
        confirmText={busy ? uiText('auto.components.296') : cancelTarget?.status === 'filled' ? uiText('auto.components.2609') : uiText('auto.components.2610')}
        isDanger
        confirmDisabled={busy}
        onCancel={() => {
          if (!busy) setCancelTarget(null);
        }}
        onConfirm={() => void confirmCancel()}
      />

      <SimOrderReceipt
        order={receipt}
        onClose={() => setReceipt(null)}
        onViewOrders={() => {
          setReceipt(null);
          setActivePanel('orders');
          window.requestAnimationFrame(() => {
            ticketRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
          });
        }}
        onContinue={() => {
          setReceipt(null);
          setNotice(null);
          window.requestAnimationFrame(() => {
            ticketRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
          });
        }}
      />
    </div>
  );
};

export default SimTradingDesk;
