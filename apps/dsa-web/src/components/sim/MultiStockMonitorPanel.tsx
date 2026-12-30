import React, {
  useCallback,
  lazy,
  Suspense,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import useSWR from 'swr';
import { useNavigate } from 'react-router-dom';
import {
  ArrowDown,
  ArrowUp,
  Calculator,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Expand,
  GripVertical,
  Lock,
  Maximize2,
  Minimize2,
  MonitorUp,
  Plus,
  RefreshCw,
  Settings2,
  Shrink,
  SlidersHorizontal,
  Star,
  Table2,
  TrendingUp,
  Unlock,
  X,
} from 'lucide-react';
import {
  jiayiScoreApi,
  type JiayiDynamicForecast,
  type JiayiPrediction,
} from '../../api/jiayiScore';
import { klineApi, type KLineBar } from '../../api/kline';
import type { RealtimeQuote } from '../../api/kline';
import { cn } from '../../utils/cn';
import { AnchoredPortal } from '../common/AnchoredPortal';
import type { SimPosition } from '../../types/sim';
import { useRealtimeQuotesBatch } from '../../hooks';
import { useHoldingsOverview } from '../../hooks/useHoldingsOverview';
import { useMonitorAccumulation } from '../../hooks/useMonitorAccumulation';
import { HoldingBadge } from '../holdings/HoldingBadge';
import { AccumulationBuyPrepCard } from '../holdings/AccumulationBuyPrepCard';
import { PositionQuickActions } from '../holdings/PositionQuickActions';
import { fmtPrice as fmtHoldingPrice } from '../holdings/formatters';
import { useInViewport } from '../../hooks/useInViewport';
import { noteQuoteRendered } from '../../utils/renderLatency';
import {
  getRenderLatencyStats,
  subscribeRenderLatency,
  type RenderLatencyStats,
} from '../../utils/renderLatency';
import {
  MONITOR_HEIGHT_STEP,
  MONITOR_MAX_HEIGHT,
  MONITOR_MIN_HEIGHT,
  normalizeMonitorCode,
  useMultiStockMonitorStore,
  MONITOR_DISPLAY_FIELDS,
  type MultiStockMonitorItem,
  type MonitorDisplayField,
  type MonitorGroupMode,
  type MonitorChartPeriod,
  type MonitorLayoutMode,
  type MonitorSortKey,
  type MonitorViewMode,
} from '../../stores/multiStockMonitorStore';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import { useT0Store } from '../../stores/t0Store';
import { areStockCodesEquivalent } from '../../utils/stockCode';
import {
  evaluateMonitorAlerts,
  evaluateMonitorHlAlert,
  monitorCardRisk,
  type MonitorQuoteSnapshot,
  type MonitorTriggeredAlert,
} from '../../utils/multiStockMonitorAlerts';
import {
  buildAccumulationBuyPlan,
  type AccumulationBuyPlan,
} from '../../utils/accumulationBuyPlan';
import {
  buildMonitorAccumulationMap,
  evaluateAccumulationAlerts,
  type MonitorAccumulationAlert,
  type MonitorAccumulationSummary,
} from '../../utils/monitorAccumulation';
import { playBeep } from '../../utils/beep';
import { sendNotification } from '../../utils/notificationUtils';
import { StockAutocomplete } from '../StockAutocomplete';
import { Button } from '../common/Button';
import { InlineAlert } from '../common/InlineAlert';
import { MultiStockMarketBoard } from './MultiStockMarketBoard';
import { MultiStockMonitorSettings } from './MultiStockMonitorSettings';
import { pnlClass, SimMetricStrip, SimSection } from './shared';
import {
  buildMonitorGroups,
  computeMonitorForecastMetrics,
  MONITOR_FIELD_META,
  type MonitorForecastMetrics,
} from '../../utils/monitorMarketView';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

const CompactKronosChart = lazy(() =>
  import('./CompactKronosChart').then((module) => ({
    default: module.CompactKronosChart,
  })),
);

interface MultiStockMonitorPanelProps {
  accountId: number | null;
}

export function calculateMonitorColumnCount(containerWidth: number): number {
  const width = Number.isFinite(containerWidth) ? Math.max(0, containerWidth) : 0;
  if (width < 700) return 1;
  if (width < 1800) return 2;
  if (width < 2400) return 3;
  return 4;
}

export function calculateMonitorMaxColumnCount(containerWidth: number): number {
  const width = Number.isFinite(containerWidth) ? Math.max(0, containerWidth) : 0;
  if (width < 520) return 1;
  if (width < 780) return 2;
  if (width < 1100) return 3;
  if (width < 1450) return 4;
  if (width < 1900) return 5;
  return 6;
}

export function calculateSmartMonitorColumnCount(
  containerWidth: number,
  itemCount: number,
): number {
  const count = Math.max(0, Math.floor(Number(itemCount) || 0));
  if (count === 0) return 1;
  return Math.max(1, Math.min(calculateMonitorMaxColumnCount(containerWidth), count));
}

const fmtPrice = (value: number | null | undefined): string =>
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '--';

const fmtPct = (value: number | null | undefined): string =>
  typeof value === 'number' && Number.isFinite(value)
    ? `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
    : '--';

/**
 * 端到端渲染延迟徽标。
 *
 * 仅在 URL 带 `?perf=1` 时显示，日常使用不占空间；
 * 数值口径见 utils/renderLatency（行情到达 → 卡片绘制完成）。
 */
function MonitorLatencyBadge() {
  const enabled = useMemo(() => (
    typeof window !== 'undefined'
    && new URLSearchParams(window.location.search).get('perf') === '1'
  ), []);
  const [stats, setStats] = useState<RenderLatencyStats>(() => getRenderLatencyStats());

  useEffect(() => {
    if (!enabled) return undefined;
    return subscribeRenderLatency(setStats);
  }, [enabled]);

  if (!enabled) return null;
  const healthy = stats.count > 0 && stats.p95 <= 100;
  return (
    <span
      data-testid="monitor-latency-badge"
      data-tooltip="行情到达浏览器 → 卡片绘制完成，p95 目标 ≤100ms"
      className={`flex h-8 shrink-0 items-center gap-1 rounded-lg border px-2 font-mono text-caption ${
        healthy
          ? 'border-success/40 bg-success/10 text-success'
          : 'border-warning/40 bg-warning/10 text-warning'
      }`}
    >
      p95 {stats.p95}ms · n {stats.count}
    </span>
  );
}

const riskToneClass = {
  neutral: 'border-border/55 bg-background/45 text-muted-text',
  warning: 'border-warning/40 bg-warning/10 text-warning',
  critical: 'border-danger/40 bg-danger/10 text-danger',
  positive: 'border-success/40 bg-success/10 text-success',
} as const;

/** 吸筹徽标配色与预测台账 K 线区间标注一致：弱=天蓝 / 中=紫 / 强=品红 / 失效=灰。 */
const accumulationToneClass = {
  strong: 'border-fuchsia-400/45 bg-fuchsia-500/10 text-fuchsia-300',
  medium: 'border-violet-400/45 bg-violet-500/10 text-violet-300',
  weak: 'border-sky-400/45 bg-sky-500/10 text-sky-300',
  neutral: 'border-border/55 bg-background/45 text-muted-text',
} as const;

const MONITOR_CARD_ACCENTS = [
  { color: palette('cyan-10'), soft: 'rgba(34, 211, 238, 0.14)' },
  { color: palette('orange-05'), soft: 'rgba(245, 158, 11, 0.14)' },
  { color: palette('violet-06'), soft: 'rgba(167, 139, 250, 0.14)' },
  { color: palette('green-14'), soft: 'rgba(52, 211, 153, 0.14)' },
  { color: palette('red-18'), soft: 'rgba(251, 113, 133, 0.14)' },
  { color: palette('blue-31'), soft: 'rgba(96, 165, 250, 0.14)' },
] as const;

function monitorCardAccent(code: string) {
  const numericCode = Number.parseInt(code.replace(/\D/g, '').slice(-9), 10);
  const hash = Number.isFinite(numericCode)
    ? Math.imul(numericCode, 2654435761) >>> 0
    : Array.from(code).reduce(
      (value, char) => Math.imul(value ^ char.charCodeAt(0), 16777619) >>> 0,
      2166136261,
    );
  return MONITOR_CARD_ACCENTS[(hash >>> 29) % MONITOR_CARD_ACCENTS.length];
}

function BuyPriceEditor({
  item,
  positionCost,
  onCommit,
  onQuantity,
  onSync,
  calcOpen,
  onToggleCalc,
}: {
  item: MultiStockMonitorItem;
  positionCost?: number | null;
  onCommit: (value: number | null) => void;
  onQuantity: (value: number | null) => void;
  onSync: () => void;
  calcOpen: boolean;
  onToggleCalc: () => void;
}) {
  const [draft, setDraft] = useState(
    item.buyPrice == null ? '' : item.buyPrice.toFixed(2),
  );
  const [qtyDraft, setQtyDraft] = useState(
    item.quantity == null ? '' : String(item.quantity),
  );

  useEffect(() => {
    setDraft(item.buyPrice == null ? '' : item.buyPrice.toFixed(2));
  }, [item.buyPrice]);

  useEffect(() => {
    setQtyDraft(item.quantity == null ? '' : String(item.quantity));
  }, [item.quantity]);

  const commit = () => {
    const numeric = Number(draft);
    onCommit(Number.isFinite(numeric) && numeric > 0 ? numeric : null);
  };

  const commitQuantity = () => {
    const numeric = Number(qtyDraft);
    onQuantity(Number.isFinite(numeric) && numeric > 0 ? Math.floor(numeric) : null);
  };

  return (
    <div
      className="flex items-center gap-1"
      data-tooltip="成本 × 持股数量 → 自动算持仓市值与盈亏；点计算器可展开明细，还能一键同步持仓成本与数量"
      onClick={(event) => event.stopPropagation()}
    >
      <label className="flex min-w-0 items-center rounded-md border border-border/50 bg-background/55 px-1.5 py-1 focus-within:border-cyan/45">
        <span className="hidden shrink-0 pr-1 font-mono text-caption text-muted-text @[300px]:inline">¥</span>
        <input
          type="number"
          min="0"
          step="0.01"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={commit}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.currentTarget.blur();
            }
          }}
          placeholder={uiText('auto.components.706')}
          aria-label={`${item.name || item.code} 买入价`}
          className="h-6 w-14 min-w-0 bg-transparent px-0 font-mono text-xs text-foreground outline-none placeholder:text-muted-text/70 @[320px]:w-16"
        />
        {item.buyPriceSource ? (
          <span
            className={`ml-1 h-1.5 w-1.5 shrink-0 rounded-full ${
              item.buyPriceSource === 'position' ? 'bg-cyan' : 'bg-warning'
            }`}
            data-tooltip={item.buyPriceSource === 'position' ? '已同步持仓成本' : '手动录入'}
          />
        ) : null}
      </label>
      <span className="shrink-0 font-mono text-caption text-muted-text">×</span>
      <label className="flex min-w-0 items-center rounded-md border border-border/50 bg-background/55 px-1.5 py-1 focus-within:border-cyan/45">
        <input
          type="number"
          min="0"
          step="100"
          value={qtyDraft}
          onChange={(event) => setQtyDraft(event.target.value)}
          onBlur={commitQuantity}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.currentTarget.blur();
            }
          }}
          placeholder={uiText('auto.components.756')}
          aria-label={`${item.name || item.code} 持股数量`}
          className="h-6 w-12 min-w-0 bg-transparent px-0 font-mono text-xs text-foreground outline-none placeholder:text-muted-text/70 @[320px]:w-14"
        />
      </label>
      <button
        type="button"
        disabled={positionCost == null}
        onClick={onSync}
        data-tooltip={positionCost == null ? '当前没有持仓成本' : `同步持仓成本 ${positionCost.toFixed(2)} 与持股数量`}
        aria-label={`同步 ${item.name || item.code} 持仓成本`}
        className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-border/50 text-muted-text transition-colors hover:bg-hover hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
      >
        <RefreshCw className="h-3 w-3" />
      </button>
      <button
        type="button"
        aria-pressed={calcOpen}
        aria-label={`${calcOpen ? uiText('auto.components.102') : uiText('auto.components.1936')} ${item.name || item.code} 持仓计算器`}
        data-testid={`monitor-calc-toggle-${item.code}`}
        onClick={onToggleCalc}
        className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-md border transition-colors ${
          calcOpen
            ? 'border-cyan/45 bg-cyan/10 text-cyan'
            : 'border-border/50 text-muted-text hover:bg-hover hover:text-foreground'
        }`}
      >
        <Calculator className="h-3 w-3" />
      </button>
    </div>
  );
}

const MonitorCard = React.memo(function MonitorCard({
  item,
  quote,
  prediction,
  intradayForecast,
  scoreName,
  position,
  accumulation,
  index,
  total,
  gridColumns,
  layoutLocked,
  onRemove,
  onMove,
  onMoveBefore,
  onSetHeight,
  onToggleWide,
  onSetPeriod,
  onBuyPrice,
  onQuantity,
  onSyncCost,
  onPrepBuy,
}: {
  item: MultiStockMonitorItem;
  quote?: RealtimeQuote;
  prediction?: JiayiPrediction | null;
  intradayForecast?: JiayiDynamicForecast | null;
  scoreName?: string;
  position?: SimPosition;
  /** 与个股中控台同源的主力吸筹摘要；null 时卡片布局完全不变 */
  accumulation?: MonitorAccumulationSummary | null;
  index: number;
  total: number;
  gridColumns: number;
  layoutLocked: boolean;
  // 回调统一按 code 传参：父级可直接传 store action（引用稳定），
  // 避免每次行情刷新为 50 张卡片生成新闭包导致 React.memo 完全失效。
  onRemove: (code: string) => void;
  onMove: (code: string, direction: -1 | 1) => void;
  onMoveBefore: (sourceCode: string, targetCode: string) => void;
  onSetHeight: (code: string, height: number) => void;
  onToggleWide: (code: string) => void;
  onSetPeriod: (code: string, period: MonitorChartPeriod) => void;
  onBuyPrice: (code: string, value: number | null) => void;
  onQuantity: (code: string, quantity: number | null) => void;
  onSyncCost: (code: string, position?: SimPosition) => void;
  onPrepBuy: (code: string) => void;
}) {
  const { data, error, isLoading } = useSWR(
    ['multi-monitor-kline', item.code, item.chartPeriod],
    () =>
      klineApi.getMultiPeriodKLine(item.code, {
        periods: [item.chartPeriod],
        withAnnotations: false,
        fast: true,
      }),
    {
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      dedupingInterval: 60_000,
      // 没拿到 K 线（上游分钟线偶发失败）时缩短重试间隔，恢复后自动补图，
      // 不用用户手动刷新；有数据后回到常规节奏。
      refreshInterval: (latest) => {
        const list = latest?.periods?.find((entry) => entry.period === item.chartPeriod)?.bars;
        if (!list || list.length === 0) return 15_000;
        return item.chartPeriod === '1min' ? 60_000 : 300_000;
      },
    },
  );

  const periodData = data?.periods?.find((entry) => entry.period === item.chartPeriod);
  const bars: KLineBar[] = periodData?.bars || [];
  // 后端逐周期返回 error（如分钟线数据源失败），直接透出比"暂无可用 K 线"更有信息量
  const chartError = error instanceof Error
    ? error.message
    : (periodData?.error
      ? `${item.chartPeriod === '1min' ? '分时' : '日线'}数据获取失败，正在自动重试`
      : null);

  // 图表延迟挂载：只有接近视口才创建 canvas，50 只股票首屏不再一次建 50 张图
  const [chartHostRef, chartInView] = useInViewport<HTMLDivElement>();

  // 预取另一周期：切换分时/日线时直接命中内存缓存，无需等待网络
  useEffect(() => {
    if (!chartInView) return;
    const otherPeriod: MonitorChartPeriod = item.chartPeriod === '1min' ? 'day' : '1min';
    klineApi.prefetchMultiPeriodKLine(item.code, {
      periods: [otherPeriod],
      withAnnotations: false,
      fast: true,
    });
  }, [chartInView, item.code, item.chartPeriod]);

  // 行情更新后等一帧再结算，确保算到的是「已绘制」而不是「已 setState」
  useEffect(() => {
    if (!quote?.updatedAt) return;
    const frame = requestAnimationFrame(() => {
      noteQuoteRendered(item.code);
    });
    return () => cancelAnimationFrame(frame);
  }, [item.code, quote?.updatedAt]);
  const lastBar = bars.at(-1);
  const price =
    typeof quote?.price === 'number'
      ? quote.price
      : typeof lastBar?.close === 'number'
        ? lastBar.close
        : null;
  const changePct =
    typeof quote?.changePct === 'number'
      ? quote.changePct
      : typeof lastBar?.pctChg === 'number'
        ? lastBar.pctChg
        : null;
  const pnlPct =
    item.buyPrice != null && price != null && item.buyPrice > 0
      ? (price / item.buyPrice - 1) * 100
      : null;
  /** 持仓盈亏金额：成本 × 数量 都存在时才算，否则只显示百分比 */
  const pnlAmount =
    item.buyPrice != null && item.quantity != null && price != null
      ? (price - item.buyPrice) * item.quantity
      : null;
  /** 预测四价价值指标：开→收 / 低→收，与「价值排序」同源 */
  const forecastMetrics = computeMonitorForecastMetrics(prediction);
  const [calcOpen, setCalcOpen] = useState(false);
  const risk = monitorCardRisk(item, quote);
  const name = item.name || scoreName || quote?.stockName || item.code;
  const isLive = typeof quote?.price === 'number';
  const accent = monitorCardAccent(item.code);
  // 以「固定预测四价」为阈值依据（生成后不变），实时价只作为对照值
  const hlAlert = evaluateMonitorHlAlert(price, prediction);
  const hlAlertState = hlAlert ? `${hlAlert.hit ? 'hit' : 'near'}-${hlAlert.tone}` : 'idle';
  const hlAlertLabel = hlAlert
    ? `${hlAlert.hit ? '触及' : '接近'} ${hlAlert.tone === 'high' ? 'H' : 'L'} ${fmtPrice(hlAlert.target)}`
    : null;
  const hlCardStyle = hlAlert
    ? {
      borderColor: `hsl(var(--${hlAlert.tone === 'high' ? 'danger' : 'success'})${hlAlert.hit ? '' : ' / 0.8'})`,
      animation: `${hlAlert.hit
        ? (hlAlert.tone === 'high' ? 'monitorHlHitHigh' : 'monitorHlHitLow')
        : (hlAlert.tone === 'high' ? 'monitorHlNearHigh' : 'monitorHlNearLow')} ${hlAlert.hit ? '0.9s' : '1.8s'} ease-in-out infinite`,
    }
    : null;
  const navigate = useNavigate();
  const openConsole = React.useCallback(() => {
    const store = useStockPoolStore.getState();
    const existing = store.stockBarItems.find(
      (stock) =>
        stock.stockCode
        && stock.reportType !== 'market_review'
        && areStockCodesEquivalent(stock.stockCode, item.code),
    );
    store.markConsoleNav();
    if (existing && existing.id > 0) {
      void store.selectHistoryItem(existing.id);
    } else {
      void store.submitAnalysis({
        stockCode: item.code,
        stockName: name,
        selectionSource: 'manual',
      });
    }
    navigate('/');
  }, [item.code, name, navigate]);
  const abnormalBadges = [
    changePct != null && changePct >= 3 ? '快速上涨' : null,
    changePct != null && changePct <= -3 ? '快速回落' : null,
    typeof quote?.volumeRatio === 'number' && quote.volumeRatio >= 2 ? '放量' : null,
  ]
    .filter((badge): badge is string => Boolean(badge))
    .filter((badge) => {
      if (badge === '快速上涨' || badge === '快速回落') {
        return risk.label !== '快速拉升' && risk.label !== '快速回落';
      }
      if (badge === '放量') return risk.label !== '成交放量' && risk.label !== '量比放大';
      return true;
    })
    .slice(0, 1);

  return (
    <article
      role="button"
      tabIndex={0}
      aria-label={`${name} ${item.code} 点击进入中控台`}
      onClick={openConsole}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          openConsole();
        }
      }}
      className="@container group min-w-0 cursor-pointer overflow-hidden rounded-lg border border-border/60 bg-card/78 transition-colors hover:border-cyan/45 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan/55"
      style={{
        gridColumn: item.wide && gridColumns > 1 ? 'span 2' : undefined,
        ...(hlCardStyle ?? {}),
      }}
      data-testid={`monitor-card-${item.code}`}
      data-hl-alert={hlAlertState}
      onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => {
        event.preventDefault();
        const sourceCode = event.dataTransfer.getData('text/monitor-stock');
        if (sourceCode && !layoutLocked) onMoveBefore(sourceCode, item.code);
      }}
    >
      <header
        className="flex min-w-0 items-center gap-1.5 overflow-hidden border-b border-l-[3px] border-border/45 px-2 py-1.5"
        style={{
          borderLeftColor: accent.color,
          background: `linear-gradient(90deg, ${accent.soft}, transparent 42%)`,
        }}
      >
        <button
          type="button"
          draggable={!layoutLocked}
          onClick={(event) => event.stopPropagation()}
          onDragStart={(event) => {
            event.dataTransfer.effectAllowed = 'move';
            event.dataTransfer.setData('text/monitor-stock', item.code);
          }}
          data-tooltip="拖动调整顺序"
          aria-label={`拖动 ${name} 调整顺序`}
          disabled={layoutLocked}
          className="cursor-grab text-muted-text transition-colors hover:text-foreground active:cursor-grabbing disabled:cursor-not-allowed disabled:opacity-35"
        >
          <GripVertical className="h-3.5 w-3.5" />
        </button>
        <span className="flex min-w-0 flex-1 items-center gap-1.5 overflow-hidden">
          <span
            className="h-2 w-2 shrink-0 rounded-full"
            style={{ backgroundColor: accent.color, boxShadow: `0 0 7px ${accent.color}90` }}
            aria-hidden="true"
          />
          <span className="truncate text-sm font-semibold text-foreground">{name}</span>
          <span className="hidden shrink-0 font-mono text-caption text-muted-text @[260px]:inline">
            {item.code}
          </span>
        </span>
        <span className={`inline-flex shrink-0 items-center justify-center whitespace-nowrap rounded border px-1.5 py-0.5 text-microToken font-medium @[420px]:min-w-[4.5rem] @[420px]:px-2 ${riskToneClass[risk.tone]}`}>
          {risk.label}
        </span>
        {abnormalBadges.map((badge) => (
          <span
            key={badge}
            className={`hidden shrink-0 items-center justify-center whitespace-nowrap rounded border px-1.5 py-0.5 text-microToken @[380px]:inline-flex @[420px]:min-w-[4.5rem] @[420px]:px-2 ${
              badge === '快速回落'
                ? 'border-danger/35 bg-danger/10 text-danger'
                : 'border-cyan/30 bg-cyan/10 text-cyan'
            }`}
          >
            {badge}
          </span>
        ))}
        <span className="ml-auto flex shrink-0 items-center gap-0.5">
          <span
            role="status"
            aria-label={isLive ? uiText('auto.components.2589') : uiText('auto.components.2590')}
            className={`inline-flex h-7 w-5 items-center justify-center ${
              isLive ? 'text-success' : 'text-muted-text'
            }`}
          >
            <span className={`h-1.5 w-1.5 rounded-full ${isLive ? 'animate-pulse bg-success' : 'bg-muted-text'}`} />
          </span>
          <button
            type="button"
            onClick={(event) => {
              event.stopPropagation();
              onRemove(item.code);
            }}
            aria-label={`移除 ${name} 盯盘`}
            data-tooltip="移除盯盘"
            className="flex h-7 w-7 items-center justify-center rounded-md text-muted-text transition-colors hover:bg-danger/10 hover:text-danger"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </span>
      </header>

      {/* 价格行：现价 + 涨跌幅 + 持仓盈亏单行不换行，盈亏按剩余宽度截断（悬停看全量） */}
      <div className="flex min-w-0 items-center gap-x-2 px-2 pt-1.5">
        <span className={`shrink-0 font-mono text-2xl font-extrabold leading-none tabular-nums ${pnlClass(changePct)}`}>
          {fmtPrice(price)}
        </span>
        <span className={`shrink-0 font-mono text-sm font-bold tabular-nums ${pnlClass(changePct)}`}>
          {fmtPct(changePct)}
        </span>
        <span
          className={`ml-auto min-w-0 truncate text-right font-mono text-labelToken tabular-nums ${pnlClass(pnlPct)}`}
          data-tooltip={pnlPct == null
            ? '填写持仓成本后显示盈亏'
            : `持仓 ${fmtPct(pnlPct)}${pnlAmount != null ? `（${pnlAmount > 0 ? '+' : ''}${pnlAmount.toFixed(2)}）` : ''}`}
        >
          {pnlPct == null
            ? uiText('auto.components.2072')
            : (
              <>
                {uiText('auto.components.1197')} {fmtPct(pnlPct)}
                {pnlAmount != null
                  ? `（${pnlAmount > 0 ? '+' : ''}${pnlAmount.toFixed(2)}）`
                  : ''}
              </>
            )}
        </span>
      </div>
      {/* 成本 / 数量 / 同步 / 计算器独立一行，避免与价格行互相挤压换行 */}
      <div className="mt-1 flex min-w-0 items-center justify-end gap-2 px-2">
        <BuyPriceEditor
          item={item}
          positionCost={position?.avgCost}
          onCommit={(value) => onBuyPrice(item.code, value)}
          onQuantity={(value) => onQuantity(item.code, value)}
          onSync={() => onSyncCost(item.code, position)}
          calcOpen={calcOpen}
          onToggleCalc={() => setCalcOpen((value) => !value)}
        />
      </div>

      {/* 持仓计算器：填了成本与数量后展开，给出成本额 / 市值 / 盈亏（含比例） */}
      {calcOpen ? (
        <div
          className="mx-2 mt-1 flex min-w-0 items-center gap-x-2 overflow-hidden rounded-md border border-cyan/25 bg-cyan/[0.06] px-2 py-1 font-mono text-caption tabular-nums text-muted-text"
          data-testid={`monitor-calc-panel-${item.code}`}
        >
          <span className="shrink-0">
            {uiText('auto.components.2073')}{' '}
            <b className="font-bold text-foreground">
              {item.buyPrice != null && item.quantity != null
                ? (item.buyPrice * item.quantity).toFixed(2)
                : '--'}
            </b>
          </span>
          <span className="shrink-0">
            {uiText('auto.components.707')}{' '}
            <b className="font-bold text-foreground">
              {price != null && item.quantity != null
                ? (price * item.quantity).toFixed(2)
                : '--'}
            </b>
          </span>
          <span className="shrink-0">
            {uiText('auto.components.1512')}{' '}
            <b className={`font-bold ${pnlClass(pnlAmount)}`}>
              {pnlAmount == null ? '--' : `${pnlAmount > 0 ? '+' : ''}${pnlAmount.toFixed(2)}`}
            </b>
          </span>
          <span className="ml-auto hidden min-w-0 truncate text-microToken text-muted-text/80 @[360px]:inline">
            {item.buyPrice == null || item.quantity == null
              ? uiText('auto.components.2074')
              : `${item.quantity} 股 × ${item.buyPrice.toFixed(2)}`}
          </span>
        </div>
      ) : null}

      {prediction ? (
        <div
          className={`mx-2 mt-1 shrink-0 rounded-md border px-1.5 py-0.5 text-nanoToken text-muted-text ${
            hlAlert
              ? hlAlert.tone === 'high'
                ? 'border-danger/45 bg-danger/10'
                : 'border-success/45 bg-success/10'
              : 'border-cyan/20 bg-cyan/5'
          }`}
          data-testid={`monitor-hl-strip-${item.code}`}
          data-hl-state={hlAlertState}
          data-tooltip={`Kronos 固定预测四价${prediction.targetDate ? `（目标日 ${String(prediction.targetDate).slice(0, 10)}）` : ''}，生成后不变；H/L 常驻整行展示，实时价触及或接近阈值时整个卡片边框闪烁`}
        >
          <div className="flex min-w-0 flex-nowrap items-center gap-x-1.5 overflow-hidden">
            <span className="hidden shrink-0 whitespace-nowrap font-medium text-cyan @[420px]:inline">
              {uiText('auto.components.2075')}
            </span>
            <span className="shrink-0 whitespace-nowrap">
              H <b className="font-mono text-danger">{fmtPrice(prediction.high)}</b>
            </span>
            <span className="shrink-0 whitespace-nowrap">
              L <b className="font-mono text-success">{fmtPrice(prediction.low)}</b>
            </span>
            <span className="hidden shrink-0 whitespace-nowrap @[300px]:inline">
              O <b className="font-mono text-foreground">{fmtPrice(prediction.open)}</b>
            </span>
            <span className="hidden shrink-0 whitespace-nowrap @[300px]:inline">
              C <b className="font-mono text-cyan">{fmtPrice(prediction.close)}</b>
            </span>
            <span
              className="hidden shrink-0 whitespace-nowrap @[380px]:inline"
              data-testid={`monitor-value-open-close-${item.code}`}
              data-tooltip="预测 开→收：开盘买入、收盘卖出的日内理论收益，价值排序主口径（权重 0.7）"
            >
              {uiText('auto.components.2076')}{' '}
              <b className={`font-mono ${pnlClass(forecastMetrics.openToClose)}`}>
                {fmtPct(forecastMetrics.openToClose)}
              </b>
            </span>
            <span
              className="hidden shrink-0 whitespace-nowrap @[380px]:inline"
              data-testid={`monitor-value-low-close-${item.code}`}
              data-tooltip="预测 低→收：最低点买入、收盘卖出的弹性空间，价值排序辅口径（权重 0.3）"
            >
              {uiText('auto.components.2077')}{' '}
              <b className={`font-mono ${pnlClass(forecastMetrics.lowToClose)}`}>
                {fmtPct(forecastMetrics.lowToClose)}
              </b>
            </span>
            {hlAlert && hlAlertLabel ? (
              <span
                className={`shrink-0 whitespace-nowrap rounded border px-1 font-bold ${
                  hlAlert.tone === 'high'
                    ? 'border-danger/50 bg-danger/15 text-danger'
                    : 'border-success/50 bg-success/15 text-success'
                }`}
              >
                {hlAlertLabel}
              </span>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* 主力吸筹 × Kronos 四价：与个股中控台同源的吸筹区间，只加一行不复制数据。
          位置判定口径与「四价动态预测 vs 吸筹区间」一致；准备买入复用模拟盘手动确认闭环。 */}
      {accumulation ? (
        <div
          className={`mx-2 mt-1 flex min-w-0 flex-nowrap items-center gap-x-1.5 overflow-hidden rounded-md border px-1.5 py-0.5 text-microToken ${
            accumulation.position === 'below'
              ? 'border-danger/35 bg-danger/[0.06]'
              : 'border-fuchsia-400/25 bg-fuchsia-500/[0.05]'
          }`}
          data-testid={`monitor-accum-strip-${item.code}`}
          data-accum-status={accumulation.status}
          data-accum-position={accumulation.position}
          data-tooltip={accumulation.detail}
        >
          <span
            className={`shrink-0 whitespace-nowrap rounded border px-1 font-semibold ${accumulationToneClass[accumulation.tone]}`}
          >
            {accumulation.label}
          </span>
          {accumulation.zone ? (
            <span className="shrink-0 whitespace-nowrap font-mono text-muted-text">
              {fmtPrice(accumulation.low)}–{fmtPrice(accumulation.high)}
            </span>
          ) : null}
          <span
            className={`hidden min-w-0 truncate @[360px]:inline ${
              accumulation.position === 'below' ? 'text-danger' : 'text-secondary-text'
            }`}
          >
            {accumulation.verdict}
          </span>
          {accumulation.canPrep ? (
            <button
              type="button"
              onClick={(event) => {
                event.stopPropagation();
                onPrepBuy(item.code);
              }}
              aria-label={`${name} 主力吸筹准备买入`}
              title="打开模拟盘买入预案（需手动确认下单，绝不自动委托）"
              className="ml-auto shrink-0 rounded border border-fuchsia-400/45 bg-fuchsia-500/10 px-1.5 py-0.5 font-semibold text-fuchsia-300 transition-colors hover:bg-fuchsia-500/20"
              data-testid={`monitor-accum-prep-${item.code}`}
            >
              准备买入
            </button>
          ) : null}
        </div>
      ) : null}

      <div ref={chartHostRef} className="px-2 py-1.5">
        {chartInView ? (
          <Suspense
            fallback={(
              <div
                className="flex items-center justify-center rounded-md border border-border/45 bg-background/30 text-xs text-muted-text"
                style={{ height: item.height }}
              >
                K 线模块加载中…
              </div>
            )}
          >
            <CompactKronosChart
              stockCode={item.code}
              bars={bars}
              prediction={prediction}
              intradayForecast={intradayForecast}
              liveQuote={quote ?? null}
              period={item.chartPeriod}
              height={item.height}
              loading={isLoading}
              error={chartError}
            />
          </Suspense>
        ) : (
          <div
            className="flex items-center justify-center rounded-md border border-border/45 bg-background/25 text-caption text-muted-text"
            style={{ height: item.height }}
            data-testid={`monitor-chart-placeholder-${item.code}`}
          >
            {uiText('auto.components.2078')}
          </div>
        )}
      </div>

      <footer className="flex min-w-0 items-center gap-1 overflow-hidden border-t border-border/40 px-2 py-1">
        <span className="min-w-0 flex-1 truncate text-microToken text-muted-text" data-tooltip={risk.detail}>
          {risk.detail}
        </span>
        <span className="flex shrink-0 items-center gap-0.5">
          <span className="flex overflow-hidden rounded border border-border/50 bg-background/40 p-0.5">
            {([
              { value: '1min' as const, label: '分时' },
              { value: 'day' as const, label: '日线' },
            ]).map((entry) => (
              <button
                key={entry.value}
                type="button"
                onClick={(event) => {
                  event.stopPropagation();
                  onSetPeriod(item.code, entry.value);
                }}
                aria-pressed={item.chartPeriod === entry.value}
                className={`h-5 rounded px-1.5 text-microToken transition-colors ${
                  item.chartPeriod === entry.value
                    ? 'bg-cyan/10 text-cyan'
                    : 'text-muted-text hover:text-foreground'
                }`}
              >
                {entry.label}
              </button>
            ))}
          </span>
          <button
            type="button"
            disabled={layoutLocked || index === 0}
            onClick={(event) => {
              event.stopPropagation();
              onMove(item.code, -1);
            }}
            aria-label={`${name} 向前排列`}
            className="hidden h-6 w-6 items-center justify-center rounded text-muted-text hover:bg-hover hover:text-foreground disabled:opacity-30 @[360px]:flex"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            disabled={layoutLocked || index === total - 1}
            onClick={(event) => {
              event.stopPropagation();
              onMove(item.code, 1);
            }}
            aria-label={`${name} 向后排列`}
            className="hidden h-6 w-6 items-center justify-center rounded text-muted-text hover:bg-hover hover:text-foreground disabled:opacity-30 @[360px]:flex"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={(event) => {
              event.stopPropagation();
              onToggleWide(item.code);
            }}
            disabled={layoutLocked}
            aria-label={item.wide ? `恢复 ${name} 单列宽度` : `加宽 ${name}`}
            data-tooltip={item.wide ? '恢复单列' : '横跨两列'}
            className={`hidden h-6 w-6 items-center justify-center rounded hover:bg-hover @[420px]:flex ${
              item.wide ? 'text-cyan' : 'text-muted-text hover:text-foreground'
            }`}
          >
            <Columns2 className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            disabled={layoutLocked || item.height <= MONITOR_MIN_HEIGHT}
            onClick={(event) => {
              event.stopPropagation();
              onSetHeight(item.code, item.height - MONITOR_HEIGHT_STEP);
            }}
            aria-label={`缩小 ${name} 图表`}
            className="flex h-6 w-6 items-center justify-center rounded text-muted-text hover:bg-hover hover:text-foreground disabled:opacity-30"
          >
            <Minimize2 className="h-3.5 w-3.5" />
          </button>
          <span className="hidden w-8 text-center font-mono text-microToken text-muted-text @[320px]:inline-block">
            {item.height}
          </span>
          <button
            type="button"
            disabled={layoutLocked || item.height >= MONITOR_MAX_HEIGHT}
            onClick={(event) => {
              event.stopPropagation();
              onSetHeight(item.code, item.height + MONITOR_HEIGHT_STEP);
            }}
            aria-label={`放大 ${name} 图表`}
            className="flex h-6 w-6 items-center justify-center rounded text-muted-text hover:bg-hover hover:text-foreground disabled:opacity-30"
          >
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
        </span>
      </footer>
    </article>
  );
});

export const MultiStockMonitorPanel: React.FC<MultiStockMonitorPanelProps> = ({ accountId }) => {
  const [fieldsMenuOpen, setFieldsMenuOpen] = useState(false);
  const fieldsSummaryRef = useRef<HTMLButtonElement | null>(null);
  const items = useMultiStockMonitorStore((state) => state.items);
  const layoutLocked = useMultiStockMonitorStore((state) => state.layoutLocked);
  const layoutMode = useMultiStockMonitorStore((state) => state.layoutMode);
  const wideMode = useMultiStockMonitorStore((state) => state.wideMode);
  const viewMode = useMultiStockMonitorStore((state) => state.viewMode);
  const displayFields = useMultiStockMonitorStore((state) => state.displayFields);
  const sortKey = useMultiStockMonitorStore((state) => state.sortKey);
  const sortDirection = useMultiStockMonitorStore((state) => state.sortDirection);
  const groupMode = useMultiStockMonitorStore((state) => state.groupMode);
  const channels = useMultiStockMonitorStore((state) => state.notificationChannels);
  const showAccumulation = useMultiStockMonitorStore((state) => state.showAccumulation);
  const toggleAccumulation = useMultiStockMonitorStore((state) => state.toggleAccumulation);
  const addStock = useMultiStockMonitorStore((state) => state.addStock);
  const addStocks = useMultiStockMonitorStore((state) => state.addStocks);
  const removeStock = useMultiStockMonitorStore((state) => state.removeStock);
  const moveStock = useMultiStockMonitorStore((state) => state.moveStock);
  const moveStockBefore = useMultiStockMonitorStore((state) => state.moveStockBefore);
  const setHeight = useMultiStockMonitorStore((state) => state.setHeight);
  const toggleWide = useMultiStockMonitorStore((state) => state.toggleWide);
  const setChartPeriod = useMultiStockMonitorStore((state) => state.setChartPeriod);
  const toggleLayoutLock = useMultiStockMonitorStore((state) => state.toggleLayoutLock);
  const setLayoutMode = useMultiStockMonitorStore((state) => state.setLayoutMode);
  const toggleWideMode = useMultiStockMonitorStore((state) => state.toggleWideMode);
  const setViewMode = useMultiStockMonitorStore((state) => state.setViewMode);
  const toggleDisplayField = useMultiStockMonitorStore((state) => state.toggleDisplayField);
  const setSortKey = useMultiStockMonitorStore((state) => state.setSortKey);
  const toggleSortDirection = useMultiStockMonitorStore((state) => state.toggleSortDirection);
  const setGroupMode = useMultiStockMonitorStore((state) => state.setGroupMode);
  const togglePinned = useMultiStockMonitorStore((state) => state.togglePinned);
  const setCustomGroup = useMultiStockMonitorStore((state) => state.setCustomGroup);
  const setBuyPrice = useMultiStockMonitorStore((state) => state.setBuyPrice);
  const setQuantity = useMultiStockMonitorStore((state) => state.setQuantity);
  const syncBuyPricesFromPositions = useMultiStockMonitorStore(
    (state) => state.syncBuyPricesFromPositions,
  );

  // 这两个动作需要额外参数，用稳定引用包一层，避免破坏卡片的 memo
  const handleBuyPrice = useCallback((code: string, value: number | null) => {
    setBuyPrice(code, value, 'manual');
  }, [setBuyPrice]);
  const handleQuantity = useCallback((code: string, quantity: number | null) => {
    setQuantity(code, quantity);
  }, [setQuantity]);
  const handleSyncCost = useCallback((_code: string, position?: SimPosition) => {
    if (position) syncBuyPricesFromPositions([position], true);
  }, [syncBuyPricesFromPositions]);

  const [query, setQuery] = useState('');
  const [notice, setNotice] = useState('');
  const [latestAlert, setLatestAlert] = useState<
    MonitorTriggeredAlert | MonitorAccumulationAlert | null
  >(null);
  const [activeAlertCount, setActiveAlertCount] = useState(0);
  const [activeAlertCodes, setActiveAlertCodes] = useState<ReadonlySet<string>>(new Set());
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsCode, setSettingsCode] = useState<string | null>(null);
  /** 当前打开「准备买入」预案的盯盘代码；null 表示弹窗关闭（关闭即卸载，表单不串味） */
  const [prepCode, setPrepCode] = useState<string | null>(null);
  const [gridWidth, setGridWidth] = useState(0);
  const activeKeysRef = useRef<Set<string>>(new Set());
  const t0Watchlist = useT0Store((state) => state.t0Watchlist);
  const gridRef = useRef<HTMLDivElement | null>(null);
  const navigate = useNavigate();

  const codes = useMemo(() => items.map((item) => item.code), [items]);
  const codesKey = codes.join(',');
  const { quotes, isLoading: quotesLoading, refresh: refreshQuotes } = useRealtimeQuotesBatch(
    codes,
    { keepQuotesWhenDisabled: true },
  );
  const { data: scoreLookup } = useSWR(
    codesKey ? ['multi-monitor-scores', codesKey] : null,
    () => jiayiScoreApi.getStocks(codes),
    {
      refreshInterval: 60_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );
  const { data: liveMonitorLookup } = useSWR(
    codesKey ? ['multi-monitor-live', codesKey] : null,
    () => jiayiScoreApi.getLiveMonitor(codes),
    {
      refreshInterval: 15_000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );
  // 主力吸筹：与个股中控台共用后端识别引擎与进程内缓存，单 SWR 批量取、单只失败静默降级。
  const { byCode: accumulationByCode } = useMonitorAccumulation(codes, showAccumulation);
  // 持仓走全站统一的 useHoldingsOverview（与四价榜 / T+0 / 中控台同一份 SWR 快照）：
  // 下单或改阈值后各面板同步刷新，不再各自轮询造成口径分裂。
  const holdingsOverview = useHoldingsOverview(accountId);
  const positions = holdingsOverview.positions;
  const holdingsByCode = holdingsOverview.byCode;
  const availableCash = holdingsOverview.account?.cashAvailable ?? 0;

  const positionsByCode = useMemo(
    () => new Map(positions.map((position) => [normalizeMonitorCode(position.symbol), position])),
    [positions],
  );
  const liveForecastByCode = useMemo(
    () => new Map(
      (liveMonitorLookup?.items || []).map((item) => [
        normalizeMonitorCode(item.stockCode),
        item.monitor.dynamicForecast || null,
      ]),
    ),
    [liveMonitorLookup],
  );

  /**
   * 吸筹摘要：现价 / 动态收盘 / 固定收盘全部取盯盘页已在用的同源数据
   * （useRealtimeQuotesBatch / getLiveMonitor / getStocks），不新开行情口径。
   */
  const accumulationInputs = useMemo(() => items.map((item) => ({
    code: item.code,
    analysis: accumulationByCode.get(item.code) ?? null,
    currentPrice: quotes.get(item.code)?.price ?? null,
    dynamicClose: liveForecastByCode.get(item.code)?.close ?? null,
    fixedClose: scoreLookup?.items?.[item.code]?.prediction?.close ?? null,
  })), [accumulationByCode, items, liveForecastByCode, quotes, scoreLookup]);

  const accumulationSummaries = useMemo(
    () => (showAccumulation ? buildMonitorAccumulationMap(accumulationInputs) : new Map<string, MonitorAccumulationSummary>()),
    [accumulationInputs, showAccumulation],
  );

  /** 当前弹窗的买入预案：复用个股中控台同一份 buildAccumulationBuyPlan（含结构失效一票否决）。 */
  const prepInput = prepCode
    ? accumulationInputs.find((input) => input.code === prepCode)
    : null;
  const prepZone = prepCode ? accumulationSummaries.get(prepCode)?.zone : null;
  const prepPlan: AccumulationBuyPlan | null = prepInput && prepZone
    ? buildAccumulationBuyPlan({
      zone: prepZone,
      currentPrice: prepInput.currentPrice,
      dynamicClose: prepInput.dynamicClose,
      fixedClose: prepInput.fixedClose,
      availableCash,
      held: Boolean(holdingsByCode.get(prepInput.code)),
    })
    : null;

  useEffect(() => {
    if (positions.length > 0) {
      syncBuyPricesFromPositions(positions);
    }
  }, [positions, syncBuyPricesFromPositions]);

  useEffect(() => {
    const quoteSnapshots = new Map<string, MonitorQuoteSnapshot>();
    quotes.forEach((quote, code) => {
      quoteSnapshots.set(code, {
        price: quote.price,
        changePct: quote.changePct,
        turnoverRate: quote.turnoverRate,
        volumeRatio: quote.volumeRatio,
        updatedAt: quote.updatedAt,
      });
    });
    const result = evaluateMonitorAlerts(items, quoteSnapshots, activeKeysRef.current);
    // 吸筹预警并入同一套 activeKeys/newAlerts 契约与通知渠道，不另造一套弹窗逻辑。
    const accumResult = showAccumulation
      ? evaluateAccumulationAlerts(items, accumulationSummaries, activeKeysRef.current)
      : { activeKeys: new Set<string>(), newAlerts: [] as MonitorAccumulationAlert[] };
    const activeKeys = new Set<string>([...result.activeKeys, ...accumResult.activeKeys]);
    activeKeysRef.current = activeKeys;
    setActiveAlertCount(activeKeys.size);
    setActiveAlertCodes(new Set(
      Array.from(activeKeys, (key) => key.split(':', 1)[0]).filter(Boolean),
    ));
    const newAlerts: Array<MonitorTriggeredAlert | MonitorAccumulationAlert> = [
      ...result.newAlerts,
      ...accumResult.newAlerts,
    ];
    if (newAlerts.length === 0) return;
    const first = newAlerts[0];
    if (channels.message) {
      setLatestAlert(first);
    }
    if (channels.sound) {
      playBeep(
        first.severity === 'critical'
          ? { frequency: 660, endFrequency: 330, duration: 0.38 }
          : { frequency: 880, endFrequency: 1320, duration: 0.24 },
      );
    }
    if (channels.desktop) {
      sendNotification(first.title, `${first.message}\n${first.advice}`);
    }
  }, [accumulationSummaries, channels, items, quotes, showAccumulation]);

  useEffect(() => {
    const node = gridRef.current;
    if (!node) return undefined;
    const updateColumns = () => {
      const width = node.getBoundingClientRect().width || window.innerWidth;
      setGridWidth((current) => (current === width ? current : width));
    };
    updateColumns();
    const observer = typeof ResizeObserver === 'undefined'
      ? null
      : new ResizeObserver(updateColumns);
    observer?.observe(node);
    window.addEventListener('resize', updateColumns);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', updateColumns);
    };
  }, [items.length]);

  const handleAdd = (code: string, name?: string) => {
    const cleanCode = normalizeMonitorCode(code);
    if (!cleanCode) return;
    addStock(cleanCode, name);
    setQuery('');
    setNotice(`${name || cleanCode} 已加入盯盘`);
  };

  const handleAddT0MonitorStocks = () => {
    if (t0Watchlist.length === 0) {
      setNotice('T+0 监控列表为空，请先在 T+0 监控中加入个股');
      return;
    }
    addStocks(t0Watchlist);
    setNotice(`已同步 ${t0Watchlist.length} 只 T+0 监控个股`);
  };

  const liveCount = quotes.size;
  const risingCount = Array.from(quotes.values()).filter(
    (quote) => typeof quote.changePct === 'number' && quote.changePct > 0,
  ).length;
  const fallingCount = Array.from(quotes.values()).filter(
    (quote) => typeof quote.changePct === 'number' && quote.changePct < 0,
  ).length;
  const maxColumns = calculateMonitorMaxColumnCount(gridWidth || window.innerWidth);
  const effectiveColumns = layoutMode === 'auto'
    ? calculateSmartMonitorColumnCount(gridWidth || window.innerWidth, items.length)
    : Math.min(layoutMode, maxColumns);
  // 预测四价指标（开→收 / 低→收 / 综合价值）：供「价值排序」与卡片指标条共用
  const forecastMetricsByCode = useMemo(() => {
    const map = new Map<string, MonitorForecastMetrics>();
    Object.entries(scoreLookup?.items ?? {}).forEach(([code, entry]) => {
      map.set(code, computeMonitorForecastMetrics(entry?.prediction));
    });
    return map;
  }, [scoreLookup]);
  const forecastOf = useCallback(
    (code: string) => forecastMetricsByCode.get(code) ?? null,
    [forecastMetricsByCode],
  );
  const orderedCardItems = useMemo(
    () => buildMonitorGroups({
      items,
      quotes,
      groupMode,
      sortKey,
      sortDirection,
      forecastOf,
    }).flatMap((group) => group.items),
    [forecastOf, groupMode, items, quotes, sortDirection, sortKey],
  );
  const pinnedCount = useMemo(() => items.filter((item) => item.pinned).length, [items]);
  const openBoardConsole = useCallback((item: MultiStockMonitorItem) => {
    const store = useStockPoolStore.getState();
    const existing = store.stockBarItems.find(
      (stock) =>
        stock.stockCode
        && stock.reportType !== 'market_review'
        && areStockCodesEquivalent(stock.stockCode, item.code),
    );
    store.markConsoleNav();
    if (existing && existing.id > 0) {
      void store.selectHistoryItem(existing.id);
    } else {
      void store.submitAnalysis({
        stockCode: item.code,
        stockName: item.name || item.code,
        selectionSource: 'manual',
      });
    }
    navigate('/');
  }, [navigate]);

  return (
    <div
      className={`space-y-3 text-foreground ${
        wideMode
          ? 'relative left-1/2 w-[calc(100vw-1rem)] max-w-none -translate-x-1/2 px-1 sm:px-2'
          : ''
      }`}
      data-testid="multi-stock-monitor"
    >
      <SimMetricStrip
        metrics={[
          { label: '盯盘个股', value: `${items.length} 只`, tone: 'primary', hint: '数量不设上限' },
          { label: '实时覆盖', value: `${liveCount} / ${items.length}`, hint: quotesLoading ? '行情同步中' : '批量订阅' },
          { label: '上涨 / 下跌', value: `${risingCount} / ${fallingCount}` },
          {
            label: '预警触发',
            value: `${activeAlertCount} 项`,
            tone: activeAlertCount > 0 ? 'warning' : 'default',
            hint: channels.message ? '站内消息已开启' : '通知渠道可在设置中调整',
          },
        ]}
      />

      {latestAlert ? (
        <InlineAlert
          variant={latestAlert.severity === 'critical' ? 'danger' : latestAlert.severity === 'warning' ? 'warning' : 'info'}
          title={latestAlert.title}
          message={`${latestAlert.message} ${latestAlert.advice}`}
          action={(
            <Button size="xsm" variant="ghost" onClick={() => setLatestAlert(null)} aria-label="关闭预警消息">
              <X className="h-3.5 w-3.5" />
            </Button>
          )}
        />
      ) : null}

      {notice ? (
        <InlineAlert
          variant="success"
          message={notice}
          action={(
            <Button size="xsm" variant="ghost" onClick={() => setNotice('')}>
              关闭
            </Button>
          )}
        />
      ) : null}

      <SimSection
        title={uiText('auto.components.2079')}
        subtitle={uiText('auto.components.2080')}
        icon={MonitorUp}
        actions={(
          // 首屏只放"加股票 + 常用动作"：搜索/添加在最左（移动端独占一行），
          // 同步 T+0、预警设置、刷新行情紧随其后；视图类开关下移到面板工具栏。
          <div className="flex w-full flex-wrap items-center gap-1.5 lg:w-auto lg:flex-nowrap">
            <MonitorLatencyBadge />
            <div className="flex w-full min-w-0 items-center gap-1.5 sm:w-[250px] xl:w-[300px]">
              <div className="min-w-0 flex-1">
                <StockAutocomplete
                  value={query}
                  onChange={setQuery}
                  onSubmit={(code, name) => handleAdd(code, name)}
                  placeholder="输入代码或名称"
                  className="!h-8 !rounded-lg !px-2.5 !text-xs"
                />
              </div>
              <Button
                size="xsm"
                variant="primary"
                className="shrink-0"
                disabled={!normalizeMonitorCode(query)}
                onClick={() => handleAdd(query)}
                aria-label="添加个股"
              >
                <Plus className="h-3.5 w-3.5" />
                <span className="ml-1 hidden sm:inline">添加</span>
              </Button>
            </div>
            <div className="flex w-full items-center gap-1.5 sm:w-auto">
              <Button
                size="sm"
                variant="outline"
                className="min-w-0 flex-1 justify-center sm:flex-none"
                onClick={handleAddT0MonitorStocks}
                aria-label="同步 T+0 监控个股"
                title="把 T+0 监控里的个股一次性加入盯盘"
              >
                <Star className="h-3.5 w-3.5 sm:mr-1" />
                <span className="hidden truncate sm:inline">同步 T+0</span>
              </Button>
              <Button
                size="sm"
                variant="secondary"
                className="min-w-0 flex-1 justify-center sm:flex-none"
                onClick={() => {
                  setSettingsCode(items[0]?.code || null);
                  setSettingsOpen(true);
                }}
                aria-label="预警设置"
                title="配置上涨/下跌/止盈止损等预警阈值"
              >
                <Settings2 className="h-3.5 w-3.5 sm:mr-1" />
                <span className="hidden truncate sm:inline">预警设置</span>
              </Button>
              <Button
                size="sm"
                variant="ghost"
                className="min-w-0 flex-1 justify-center sm:flex-none"
                onClick={refreshQuotes}
                aria-label="刷新行情"
                title="立即拉取最新行情（平时由 WebSocket 推送自动更新）"
              >
                <RefreshCw className={`h-3.5 w-3.5 sm:mr-1 ${quotesLoading ? 'animate-spin' : ''}`} />
                <span className="hidden truncate sm:inline">刷新行情</span>
              </Button>
            </div>
          </div>
        )}
      >
        {items.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/60 bg-background/25 px-4 py-12 text-center">
            <MonitorUp className="mx-auto h-7 w-7 text-muted-text/70" />
            <div className="mt-2 text-sm font-semibold text-foreground">{uiText('auto.components.2081')}</div>
            <p className="mt-1 text-xs text-muted-text">{uiText('auto.components.2082')}</p>
            <Button
              size="sm"
              variant="outline"
              className="mt-3"
              onClick={handleAddT0MonitorStocks}
            >
              <span className="sm:hidden" aria-hidden="true">⭐</span>
              <Star className="mr-1 hidden h-3.5 w-3.5 sm:block" />
              <span className="hidden sm:inline">{uiText('auto.components.2083')}</span>
            </Button>
          </div>
        ) : (
          <div ref={gridRef} className="space-y-2">
            {/* 工具栏拆两层：上层「视图/布局」在移动端横向滚动（不换行、不重叠），
                下层「排序/分组/字段」允许换行（字段浮层不能被滚动容器裁切）。 */}
            <div className="space-y-1.5 rounded-lg border border-border/50 bg-background/30 p-1.5">
              <div className="flex items-center gap-1.5 overflow-x-auto overscroll-x-contain pb-0.5 sm:flex-wrap sm:overflow-visible sm:pb-0">
                <span className="shrink-0 text-microToken font-bold tracking-wide text-muted-text">{uiText('auto.components.1018')}</span>
                <div
                  role="group"
                  aria-label={uiText('auto.components.2084')}
                  className="flex shrink-0 overflow-hidden rounded-md border border-border/50 bg-background/45 p-0.5"
                >
                  {([
                    { value: 'matrix' as const, label: '矩阵', icon: Table2 },
                    { value: 'cards' as const, label: '卡片', icon: MonitorUp },
                  ]).map((option) => {
                    const Icon = option.icon;
                    return (
                      <button
                        key={option.value}
                        type="button"
                        disabled={layoutLocked}
                        aria-pressed={viewMode === option.value}
                        onClick={() => setViewMode(option.value as MonitorViewMode)}
                        className={`flex h-7 items-center gap-1 rounded px-2 text-caption font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-35 ${
                          viewMode === option.value
                            ? 'bg-cyan/10 text-cyan ring-1 ring-cyan/25'
                            : 'text-muted-text hover:text-foreground'
                        }`}
                      >
                        <Icon className="h-3.5 w-3.5 shrink-0" />
                        <span className="whitespace-nowrap">{option.label}</span>
                      </button>
                    );
                  })}
                </div>
                <span className="h-4 w-px shrink-0 bg-border/60" aria-hidden="true" />
                <span className="shrink-0 text-microToken font-bold tracking-wide text-muted-text">{uiText('auto.components.2085')}</span>
                <div
                  role="group"
                  aria-label={uiText('auto.components.2086')}
                  className="flex shrink-0 items-center overflow-hidden rounded-md border border-border/60 bg-background/40 p-0.5"
                >
                  {([
                    { value: 'auto' as const, label: '智能', icon: SlidersHorizontal },
                    { value: 2 as const, label: '2 列' },
                    { value: 3 as const, label: '3 列' },
                    { value: 4 as const, label: '4 列' },
                  ]).map((option) => (
                    <button
                      key={String(option.value)}
                      type="button"
                      onClick={() => setLayoutMode(option.value as MonitorLayoutMode)}
                      disabled={layoutLocked}
                      aria-pressed={layoutMode === option.value}
                      aria-label={option.label}
                      className={`flex h-7 min-w-7 items-center justify-center gap-1 rounded px-1.5 text-caption whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-35 ${
                        layoutMode === option.value
                          ? 'bg-cyan/10 text-cyan ring-1 ring-cyan/25'
                          : 'text-muted-text hover:bg-hover hover:text-foreground'
                      }`}
                    >
                      {'icon' in option && option.value === 'auto'
                        ? <SlidersHorizontal className="h-3 w-3 shrink-0" />
                        : null}
                      <span>{option.label}</span>
                    </button>
                  ))}
                </div>
                <Button
                  size="sm"
                  variant={wideMode ? 'primary' : 'secondary'}
                  className="shrink-0"
                  disabled={layoutLocked}
                  onClick={toggleWideMode}
                  aria-label={wideMode ? uiText('auto.components.2591') : uiText('auto.components.2088')}
                  title={wideMode ? uiText('auto.components.2591') : uiText('auto.components.2592')}
                >
                  {wideMode ? <Shrink className="h-3.5 w-3.5 sm:mr-1" /> : <Expand className="h-3.5 w-3.5 sm:mr-1" />}
                  <span className="hidden whitespace-nowrap sm:inline">{wideMode ? uiText('auto.components.2087') : uiText('auto.components.2088')}</span>
                </Button>
                <Button
                  size="sm"
                  variant={layoutLocked ? 'primary' : 'secondary'}
                  className="shrink-0"
                  onClick={toggleLayoutLock}
                  title={layoutLocked ? uiText('auto.components.2593') : uiText('auto.components.2594')}
                  aria-label={layoutLocked ? uiText('auto.components.2595') : uiText('auto.components.2089')}
                >
                  {layoutLocked ? <Lock className="h-3.5 w-3.5 sm:mr-1" /> : <Unlock className="h-3.5 w-3.5 sm:mr-1" />}
                  <span className="hidden whitespace-nowrap sm:inline">{layoutLocked ? uiText('auto.components.1655') : uiText('auto.components.2089')}</span>
                </Button>
                <Button
                  size="sm"
                  variant={showAccumulation ? 'primary' : 'secondary'}
                  className="shrink-0"
                  onClick={toggleAccumulation}
                  aria-pressed={showAccumulation}
                  aria-label="主力吸筹盯盘开关"
                  title="开启后按盯盘个股批量读取主力吸筹区间（与个股中控台同源），卡片/矩阵显示状态并可打开准备买入预案；关闭则零请求"
                  data-testid="monitor-accum-toggle"
                >
                  <TrendingUp className="h-3.5 w-3.5 sm:mr-1" />
                  <span className="hidden whitespace-nowrap sm:inline">
                    吸筹{showAccumulation && accumulationSummaries.size > 0 ? ` ${accumulationSummaries.size}` : ''}
                  </span>
                </Button>
              </div>

              <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
                <label className="flex shrink-0 items-center gap-1 text-microToken text-muted-text">
                  {uiText('auto.components.1465')}
                  <select
                    aria-label={uiText('auto.components.2090')}
                    value={sortKey}
                    disabled={layoutLocked}
                    onChange={(event) => setSortKey(event.target.value as MonitorSortKey)}
                    className="h-7 rounded border border-border/50 bg-background px-1.5 text-caption text-foreground outline-none focus:border-cyan/45 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <option value="predValue">{uiText('auto.components.2091')}</option>
                    <option value="predOpenClose">{uiText('auto.components.2092')}</option>
                    <option value="predLowClose">{uiText('auto.components.2093')}</option>
                    <option value="changePct">{uiText('auto.components.704')}</option>
                    <option value="turnoverRate">{uiText('auto.components.2094')}</option>
                    <option value="volumeRatio">{uiText('auto.components.136')}</option>
                    <option value="manual">{uiText('auto.components.2095')}</option>
                  </select>
                </label>
                <button
                  type="button"
                  disabled={layoutLocked}
                  onClick={toggleSortDirection}
                  aria-label={sortDirection === 'desc' ? uiText('auto.components.2596') : uiText('auto.components.2597')}
                  className="flex h-7 w-7 shrink-0 items-center justify-center rounded border border-border/50 text-muted-text hover:bg-hover hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
                >
                  {sortDirection === 'desc'
                    ? <ArrowDown className="h-3.5 w-3.5" />
                    : <ArrowUp className="h-3.5 w-3.5" />}
                </button>
                <label className="flex shrink-0 items-center gap-1 text-microToken text-muted-text">
                  {uiText('auto.components.2096')}
                  <select
                    aria-label={uiText('auto.components.2097')}
                    value={groupMode}
                    disabled={layoutLocked}
                    onChange={(event) => setGroupMode(event.target.value as MonitorGroupMode)}
                    className="h-7 rounded border border-border/50 bg-background px-1.5 text-caption text-foreground outline-none focus:border-cyan/45 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <option value="none">{uiText('auto.components.2098')}</option>
                    <option value="movement">{uiText('auto.components.2099')}</option>
                    <option value="custom">{uiText('auto.components.2100')}</option>
                  </select>
                </label>
                <div className="relative shrink-0">
                  <button
                    ref={fieldsSummaryRef}
                    type="button"
                    aria-haspopup="menu"
                    aria-expanded={fieldsMenuOpen}
                    onClick={() => setFieldsMenuOpen((open) => !open)}
                    className="flex h-7 cursor-pointer list-none items-center gap-1 rounded border border-border/50 px-2 text-caption text-muted-text hover:bg-hover hover:text-foreground"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5" />
                    {uiText('auto.components.2101')}
                  </button>
                  {/* portal 到 body：卡片 overflow:hidden 会裁剪绝对定位菜单 */}
                  <AnchoredPortal
                    open={fieldsMenuOpen}
                    anchorRef={fieldsSummaryRef}
                    align="right"
                    offset={4}
                    className="z-dropdown w-40 rounded-lg border border-border/60 bg-elevated p-2 shadow-xl"
                  >
                    {MONITOR_DISPLAY_FIELDS.map((field) => (
                      <label key={field} className="flex items-center gap-2 rounded px-1 py-1 text-caption text-secondary-text hover:bg-hover">
                        <input
                          type="checkbox"
                          checked={displayFields.includes(field)}
                          onChange={() => toggleDisplayField(field as MonitorDisplayField)}
                          className="accent-cyan"
                        />
                        {MONITOR_FIELD_META[field].label}
                      </label>
                    ))}
                  </AnchoredPortal>
                </div>
                <span className="ml-auto text-microToken text-muted-text">
                  {items.length} {uiText('auto.components.2102')} {pinnedCount}
                  {groupMode === 'custom' ? ' ' + uiText('auto.components.2103') : ''}
                </span>
              </div>
            </div>

            {viewMode === 'matrix' ? (
              <MultiStockMarketBoard
                items={items}
                quotes={quotes}
                displayFields={displayFields}
                sortKey={sortKey}
                sortDirection={sortDirection}
                groupMode={groupMode}
                activeCodes={activeAlertCodes}
                forecastOf={forecastOf}
                accumulationByCode={showAccumulation ? accumulationSummaries : undefined}
                onOpenConsole={openBoardConsole}
                onRemove={removeStock}
                onTogglePinned={togglePinned}
                onSetPeriod={setChartPeriod}
                onSetGroup={setCustomGroup}
              />
            ) : (
              <div
                className="grid gap-2.5"
                style={{
                  gridTemplateColumns: `repeat(${Math.max(1, effectiveColumns)}, minmax(0, 1fr))`,
                }}
              >
                {orderedCardItems.map((item, index) => {
                  const quote = quotes.get(item.code);
                  const score = scoreLookup?.items?.[item.code];
                  const position = positionsByCode.get(item.code);
                  const holding = holdingsByCode.get(item.code) ?? null;
                  const intradayForecast = liveForecastByCode.get(item.code) || null;
                  return (
                    <div
                      key={item.code}
                      className={cn(
                        'group min-w-0 rounded-xl transition-shadow',
                        holding?.alertState === 'breach'
                          ? 'ring-1 ring-danger/60'
                          : holding?.alertState === 'near'
                            ? 'ring-1 ring-warning/45'
                            : '',
                      )}
                    >
                      <MonitorCard
                        item={item}
                        quote={quote}
                        prediction={score?.prediction}
                        intradayForecast={intradayForecast}
                        scoreName={score?.name}
                        position={position}
                        accumulation={accumulationSummaries.get(item.code) ?? null}
                        index={index}
                        total={orderedCardItems.length}
                        gridColumns={effectiveColumns}
                        layoutLocked={layoutLocked}
                        onRemove={removeStock}
                        onMove={moveStock}
                        onMoveBefore={moveStockBefore}
                        onSetHeight={setHeight}
                        onToggleWide={toggleWide}
                        onSetPeriod={setChartPeriod}
                        onBuyPrice={handleBuyPrice}
                        onQuantity={handleQuantity}
                        onSyncCost={handleSyncCost}
                        onPrepBuy={setPrepCode}
                      />
                      {/* 持仓条：数量/浮盈/今日 + 止损止盈状态 + 一键操作（加仓/减仓/止盈止损/卖出） */}
                      {holding ? (
                        <div className="mt-1 flex flex-wrap items-center gap-1 rounded-lg border border-cyan/25 bg-card/70 px-1.5 py-1">
                          <HoldingBadge holding={holding} compact />
                          <span
                            className={cn(
                              'rounded border px-1 py-0.5 text-caption tabular-nums',
                              holding.stopState === 'breach'
                                ? 'border-danger/50 text-danger'
                                : holding.stopState === 'near'
                                  ? 'border-warning/50 text-warning'
                                  : 'border-border/60 text-muted-text',
                            )}
                          >
                            {uiText('auto.components.832')} {fmtHoldingPrice(holding.stopLoss)}
                            {holding.stopState === 'breach' ? ' ' + uiText('auto.components.2706') : holding.stopState === 'near' ? ' ' + uiText('auto.components.2707') : ''}
                          </span>
                          <span
                            className={cn(
                              'rounded border px-1 py-0.5 text-caption tabular-nums',
                              holding.takeState === 'breach'
                                ? 'border-danger/50 text-danger'
                                : holding.takeState === 'near'
                                  ? 'border-warning/50 text-warning'
                                  : 'border-border/60 text-muted-text',
                            )}
                          >
                            {uiText('auto.components.155')} {fmtHoldingPrice(holding.takeProfit)}
                            {holding.takeState === 'breach' ? ' ' + uiText('auto.components.2706') : holding.takeState === 'near' ? ' ' + uiText('auto.components.2707') : ''}
                          </span>
                          {accountId && holding.source === 'sim' ? (
                            <PositionQuickActions
                              compact
                              className="ml-auto flex flex-wrap items-center gap-1"
                              holding={holding}
                              accountId={accountId}
                              positions={positions}
                              availableCash={availableCash}
                              onChanged={() => void holdingsOverview.refresh()}
                            />
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </SimSection>

      <MultiStockMonitorSettings
        open={settingsOpen}
        focusCode={settingsCode}
        onClose={() => setSettingsOpen(false)}
      />

      {/* 与个股中控台完全相同的「准备买入」闭环：预填模拟盘委托，必须手动确认才 createOrder */}
      {prepCode && prepZone && prepPlan ? (
        <AccumulationBuyPrepCard
          open
          onClose={() => setPrepCode(null)}
          stockCode={prepCode}
          stockName={
            items.find((entry) => entry.code === prepCode)?.name
            || scoreLookup?.items?.[prepCode]?.name
            || quotes.get(prepCode)?.stockName
            || prepCode
          }
          accountId={accountId}
          positions={positions}
          availableCash={availableCash}
          plan={prepPlan}
          quote={quotes.get(prepCode) ?? null}
          onDone={(message) => {
            setNotice(message);
            void holdingsOverview.refresh();
          }}
        />
      ) : null}
    </div>
  );
};

export default MultiStockMonitorPanel;
