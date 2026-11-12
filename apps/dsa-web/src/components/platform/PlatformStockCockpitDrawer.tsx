import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  BarChart3,
  Crosshair,
  Gauge,
  RefreshCw,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import {
  platformApi,
  type PlatformKLineBar,
  type PlatformMarket,
  type PlatformQuote,
} from '../../api/platform';
import { getParsedApiError } from '../../api/error';
import { Badge, Button, Drawer, EmptyState, InlineAlert, Loading } from '../common';
import { cn } from '../../utils/cn';
import { formatNumberGrouped } from '../../utils/format';
import { useHoldingsOverview, normalizeHoldingCode } from '../../hooks/useHoldingsOverview';
import { HoldingBadge } from '../holdings/HoldingBadge';
import { PositionQuickActions } from '../holdings/PositionQuickActions';
import { fmtPct, fmtPrice, fmtQty, pctToneClass } from '../holdings/formatters';
import {
  deriveTrendSwingSummary,
  PlatformTrendSwingChart,
} from './PlatformTrendSwingChart';
import { uiText } from '../../i18n/translate';

export interface PlatformStockTarget {
  market: PlatformMarket | string;
  symbol: string;
  name?: string;
}

interface PlatformSymbolButtonProps {
  target: PlatformStockTarget;
  onOpen: (target: PlatformStockTarget) => void;
  className?: string;
  showName?: boolean;
  label?: string;
}

const normalizeMarket = (market: string): PlatformMarket => {
  const normalized = (market || 'cn').toLowerCase();
  if (normalized === 'hk' || normalized === 'us') return normalized;
  return 'cn';
};

const numberText = (
  value: number | null | undefined,
  digits = 2,
): string => formatNumberGrouped(value, { digits, locale: 'zh-CN', empty: '--' });

const marketLabel = (market: string): string => {
  if (market === 'cn') return 'A 股';
  if (market === 'hk') return '港股';
  if (market === 'us') return '美股';
  return market.toUpperCase();
};

export const PlatformSymbolButton: React.FC<PlatformSymbolButtonProps> = ({
  target,
  onOpen,
  className,
  showName = false,
  label = '打开个股中控台',
}) => {
  const displayName = target.name?.trim();
  return (
    <button
      type="button"
      onClick={(event) => {
        event.stopPropagation();
        onOpen(target);
      }}
      className={cn(
        'group inline-flex max-w-full items-center gap-1 rounded-md border border-transparent px-1.5 py-0.5 font-mono text-xs font-medium text-foreground transition-colors hover:border-cyan/35 hover:bg-cyan/10 hover:text-cyan focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan/40',
        className,
      )}
      title={`${label}：${displayName ? `${displayName} ` : ''}${target.symbol}`}
      aria-label={`${label} ${displayName || target.symbol} ${target.symbol}`}
    >
      {showName && displayName ? (
        <span className="max-w-[120px] truncate font-sans text-secondary-text group-hover:text-cyan">
          {displayName}
        </span>
      ) : null}
      <span className="truncate">{target.symbol}</span>
      <Crosshair className="h-3 w-3 shrink-0 text-muted-text transition-colors group-hover:text-cyan" />
    </button>
  );
};

const PERIOD_OPTIONS = [
  { key: '1M', label: '1月', limit: 30 },
  { key: '3M', label: '3月', limit: 66 },
  { key: '6M', label: '6月', limit: 132 },
  { key: '1Y', label: '1年', limit: 250 },
  { key: 'ALL', label: '全部', limit: 500 },
] as const;

type PeriodKey = typeof PERIOD_OPTIONS[number]['key'];

interface PlatformStockCockpitDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  target: PlatformStockTarget | null;
}

type CockpitSnapshot = {
  quote: PlatformQuote;
  bars: PlatformKLineBar[];
  ts: number;
};

// 模块级快照缓存：同一标的 + 周期的数据在短时间内重复打开时直接复用，
// 避免中控台每次打开都重新等待行情与 K 线返回。
const COCKPIT_SNAPSHOT_TTL_MS = 30_000;
const cockpitSnapshotCache = new Map<string, CockpitSnapshot>();

const cockpitCacheKey = (market: string, symbol: string, period: string) =>
  `${market}:${symbol}:${period}`;

export const PlatformStockCockpitDrawer: React.FC<PlatformStockCockpitDrawerProps> = ({
  isOpen,
  onClose,
  target,
}) => {
  const [period, setPeriod] = useState<PeriodKey>('3M');
  const [quote, setQuote] = useState<PlatformQuote | null>(null);
  const [bars, setBars] = useState<PlatformKLineBar[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);
  // 记录当前加载完成的标的，用于切换标的时清空旧数据，而切周期时保留旧图避免闪烁。
  const loadedSymbolRef = useRef<string | null>(null);

  // 周期重置放在关闭时执行：若在打开瞬间重置，period 变化会立刻再触发一次数据请求，
  // 导致同一标的连续拉两遍 K 线（第一次结果直接被丢弃）。
  useEffect(() => {
    if (isOpen) return;
    setPeriod('3M');
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen || !target) {
      setQuote(null);
      setBars([]);
      setError(null);
      loadedSymbolRef.current = null;
      return;
    }
    let active = true;
    const market = normalizeMarket(target.market);
    const option = PERIOD_OPTIONS.find((item) => item.key === period) ?? PERIOD_OPTIONS[1];
    const cacheKey = cockpitCacheKey(market, target.symbol, period);
    const cached = cockpitSnapshotCache.get(cacheKey);
    const cacheFresh = !!cached && Date.now() - cached.ts < COCKPIT_SNAPSHOT_TTL_MS;
    if (cached) {
      setQuote(cached.quote);
      setBars(cached.bars);
      setError(null);
      loadedSymbolRef.current = target.symbol;
    } else if (loadedSymbolRef.current !== target.symbol) {
      // 换标的时先清空，避免短暂显示上一只股票的行情。
      setQuote(null);
      setBars([]);
    }
    if (cacheFresh) {
      setLoading(false);
      return;
    }
    setLoading(!cached);
    setError(null);
    void Promise.all([
      platformApi.quote(market, target.symbol),
      platformApi.kline(market, target.symbol, '1D', option.limit),
    ])
      .then(([quoteResult, klineResult]) => {
        if (!active) return;
        setQuote(quoteResult);
        setBars(klineResult.bars);
        loadedSymbolRef.current = target.symbol;
        cockpitSnapshotCache.set(cacheKey, {
          quote: quoteResult,
          bars: klineResult.bars,
          ts: Date.now(),
        });
      })
      .catch((loadError) => {
        if (!active) return;
        if (!cached) {
          setQuote(null);
          setBars([]);
        }
        setError(getParsedApiError(loadError).message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [isOpen, period, refreshToken, target]);

  const summary = useMemo(() => deriveTrendSwingSummary(bars), [bars]);
  const market = target ? normalizeMarket(target.market) : 'cn';
  const holdingsOverview = useHoldingsOverview();
  const holding = target
    ? holdingsOverview.byCode.get(normalizeHoldingCode(target.symbol)) ?? null
    : null;
  const titleName = target?.name?.trim() || target?.symbol || '--';
  const changePercent = quote?.change_percent ?? null;
  const swingHint = summary?.swingPositionPct == null
    ? '等待更多行情数据后生成波段位置。'
    : summary.swingPositionPct >= 80
      ? '价格靠近波段上轨，追高风险抬升，优先等待回踩或放量突破确认。'
      : summary.swingPositionPct <= 20
        ? '价格靠近波段下轨，需先确认支撑有效，再考虑分批观察。'
        : '价格位于波段中部，按趋势方向和量价确认滚动管理仓位。';
  const riskHint = summary?.riskReward == null
    ? '支撑与压力距离不足，暂不计算赔率。'
    : summary.riskReward >= 1.5
      ? '上方空间相对下方风险更充足，可等待回踩支撑后分批执行。'
      : '当前位置盈亏比一般，避免在区间中部追单。';

  return (
    <Drawer
      isOpen={isOpen}
      onClose={onClose}
      title={target ? `${titleName} (${target.symbol}) 个股中控台` : uiText('auto.components.2573')}
      width="max-w-5xl"
    >
      {!target ? null : (
        <div className="space-y-4">
          {/* 持仓卡：成本/数量/浮盈/今日 + 止盈止损状态 + 一键操作，和强弱榜/多股盯盘同一份持仓快照 */}
          {holding ? (
            <section
              className={cn(
                'rounded-2xl border bg-card/75 p-4',
                holding.alertState === 'breach'
                  ? 'border-danger/50'
                  : holding.alertState === 'near'
                    ? 'border-warning/40'
                    : 'border-cyan/30',
              )}
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded bg-cyan/10 px-1.5 py-0.5 text-[10px] font-bold text-cyan">我的持仓</span>
                  <HoldingBadge holding={holding} />
                </div>
                {holding.source === 'sim' && holdingsOverview.accountId != null ? (
                  <PositionQuickActions
                    holding={holding}
                    accountId={holdingsOverview.accountId}
                    positions={holdingsOverview.positions}
                    availableCash={holdingsOverview.account?.cashAvailable ?? 0}
                    onChanged={() => void holdingsOverview.refresh()}
                  />
                ) : null}
              </div>
              <div className="mt-3 grid grid-cols-2 gap-3 text-xs sm:grid-cols-3 xl:grid-cols-6">
                <div>
                  <div className="text-muted-text">成本价</div>
                  <div className="mt-1 font-mono text-foreground">{fmtPrice(holding.avgCost)}</div>
                </div>
                <div>
                  <div className="text-muted-text">持仓数量（可用）</div>
                  <div className="mt-1 font-mono text-foreground">
                    {fmtQty(holding.quantity)}
                    <span className="ml-1 text-[10px] text-muted-text">({fmtQty(holding.availableQuantity)})</span>
                  </div>
                </div>
                <div>
                  <div className="text-muted-text">现价 / 今日</div>
                  <div className="mt-1 font-mono text-foreground">
                    {fmtPrice(holding.price)}
                    <span className={cn('ml-1', pctToneClass(holding.dayChangePct))}>{fmtPct(holding.dayChangePct)}</span>
                  </div>
                </div>
                <div>
                  <div className="text-muted-text">浮动盈亏</div>
                  <div className={cn('mt-1 font-mono', pctToneClass(holding.pnlPct))}>{fmtPct(holding.pnlPct)}</div>
                </div>
                <div>
                  <div className="text-muted-text">止损（跌破提醒）</div>
                  <div
                    className={cn(
                      'mt-1 font-mono',
                      holding.stopState === 'breach'
                        ? 'text-danger'
                        : holding.stopState === 'near'
                          ? 'text-warning'
                          : 'text-foreground',
                    )}
                  >
                    {fmtPrice(holding.stopLoss)}
                    {holding.stopState === 'breach' ? ' · 已触发' : holding.stopState === 'near' ? ' · 接近' : ''}
                  </div>
                </div>
                <div>
                  <div className="text-muted-text">止盈（突破提醒）</div>
                  <div
                    className={cn(
                      'mt-1 font-mono',
                      holding.takeState === 'breach'
                        ? 'text-danger'
                        : holding.takeState === 'near'
                          ? 'text-warning'
                          : 'text-foreground',
                    )}
                  >
                    {fmtPrice(holding.takeProfit)}
                    {holding.takeState === 'breach' ? ' · 已触发' : holding.takeState === 'near' ? ' · 接近' : ''}
                  </div>
                </div>
              </div>
              {holding.alertState !== 'normal' ? (
                <div
                  className={cn(
                    'mt-3 rounded-lg border px-3 py-2 text-xs',
                    holding.alertState === 'breach'
                      ? 'border-danger/40 bg-danger/10 text-danger'
                      : 'border-warning/40 bg-warning/10 text-warning',
                  )}
                >
                  {holding.alertState === 'breach'
                    ? '当前价格已触发预设止盈/止损阈值，请确认是否手动卖出。'
                    : '当前价格已接近预设阈值（3% 以内），留意盘中变化。'}
                </div>
              ) : null}
            </section>
          ) : null}
          <section className="overflow-hidden rounded-2xl border border-border/60 bg-card/75">
            <div className="flex flex-wrap items-start justify-between gap-4 p-5">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="info">{marketLabel(market)}</Badge>
                  <span className="font-mono text-xs text-secondary-text">{target.symbol}</span>
                  {bars.length > 0 ? (
                    <span className="text-xs text-muted-text">
                      {uiText('auto.components.245')} {bars[bars.length - 1]?.trade_date}
                    </span>
                  ) : null}
                </div>
                <h3 className="mt-3 text-xl font-semibold text-foreground">{titleName}</h3>
                <div className="mt-2 flex flex-wrap items-end gap-3">
                  <span className="font-mono text-3xl font-semibold text-foreground">
                    {numberText(quote?.price, 4)}
                  </span>
                  <span
                    className={cn(
                      'pb-1 font-mono text-sm font-semibold',
                      (changePercent ?? 0) >= 0 ? 'text-danger' : 'text-success',
                    )}
                  >
                    {quote?.change == null ? '--' : `${quote.change >= 0 ? '+' : ''}${numberText(quote.change, 4)}`}
                    {' / '}
                    {changePercent == null ? '--' : `${changePercent >= 0 ? '+' : ''}${numberText(changePercent, 2)}%`}
                  </span>
                </div>
              </div>
              <div className="grid grid-cols-2 gap-x-6 gap-y-2 text-xs sm:grid-cols-4">
                <div>
                  <div className="text-muted-text">{uiText('auto.components.1730')}</div>
                  <div className="mt-1 font-mono text-foreground">{numberText(quote?.open, 4)}</div>
                </div>
                <div>
                  <div className="text-muted-text">{uiText('auto.components.268')}</div>
                  <div className="mt-1 font-mono text-foreground">{numberText(quote?.high, 4)}</div>
                </div>
                <div>
                  <div className="text-muted-text">{uiText('auto.components.269')}</div>
                  <div className="mt-1 font-mono text-foreground">{numberText(quote?.low, 4)}</div>
                </div>
                <div>
                  <div className="text-muted-text">{uiText('auto.components.590')}</div>
                  <div className="mt-1 font-mono text-foreground">{numberText(quote?.previous_close, 4)}</div>
                </div>
              </div>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/50 bg-background/25 px-5 py-3">
              <div className="flex items-center gap-2 text-xs text-muted-text">
                <Activity className="h-3.5 w-3.5" />
                {uiText('auto.components.1731')} {quote?.source || '--'}
                {quote?.currency ? ` · ${quote.currency}` : ''}
              </div>
              <Button
                size="sm"
                variant="ghost"
                isLoading={loading}
                onClick={() => setRefreshToken((value) => value + 1)}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                {uiText('auto.components.1732')}
              </Button>
            </div>
          </section>

          {error ? <InlineAlert variant="danger" title={uiText('auto.components.1733')} message={error} /> : null}

          <section className="rounded-2xl border border-border/60 bg-card/75 p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <BarChart3 className="h-4 w-4 text-cyan" />
                  <h3 className="text-base font-semibold text-foreground">{uiText('auto.components.1734')}</h3>
                  {summary ? (
                    <Badge
                      variant={
                        summary.trendTone === 'up'
                          ? 'danger'
                          : summary.trendTone === 'down'
                            ? 'success'
                            : 'warning'
                      }
                    >
                      {summary.trendLabel}
                    </Badge>
                  ) : null}
                </div>
                <p className="mt-1 text-xs text-secondary-text">
                  {uiText('auto.components.1735')}
                </p>
              </div>
              <div className="flex flex-wrap rounded-lg border border-border/60 bg-background/45 p-1">
                {PERIOD_OPTIONS.map((option) => (
                  <button
                    key={option.key}
                    type="button"
                    onClick={() => setPeriod(option.key)}
                    className={cn(
                      'rounded-md px-2.5 py-1 text-xs font-medium transition-colors',
                      period === option.key
                        ? 'bg-cyan/15 text-cyan'
                        : 'text-secondary-text hover:bg-hover hover:text-foreground',
                    )}
                    aria-pressed={period === option.key}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            </div>
            <div className="mt-3">
              {loading && bars.length === 0 ? (
                <div className="flex h-[340px] items-center justify-center">
                  <Loading />
                </div>
              ) : bars.length > 0 ? (
                <PlatformTrendSwingChart
                  bars={bars}
                  market={market}
                  symbol={target.symbol}
                  height={340}
                />
              ) : (
                <EmptyState
                  title={uiText('auto.components.1736')}
                  description={uiText('auto.components.1737')}
                />
              )}
            </div>
          </section>

          {summary ? (
            <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <div className="rounded-xl border border-border/60 bg-card/70 p-4">
                <div className="flex items-center gap-2 text-xs text-muted-text">
                  <TrendingUp className="h-3.5 w-3.5" />
                  {uiText('auto.components.1738')}
                </div>
                <div className="mt-2 text-base font-semibold text-foreground">{summary.trendLabel}</div>
                <p className="mt-1 text-xs leading-relaxed text-secondary-text">
                  {summary.trendDescription}
                </p>
              </div>
              <div className="rounded-xl border border-border/60 bg-card/70 p-4">
                <div className="flex items-center gap-2 text-xs text-muted-text">
                  <Gauge className="h-3.5 w-3.5" />
                  {uiText('auto.components.1739')}
                </div>
                <div className="mt-2 font-mono text-base font-semibold text-foreground">
                  {summary.swingPositionPct == null
                    ? '--'
                    : `${numberText(summary.swingPositionPct, 1)}%`}
                </div>
                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted/50">
                  <div
                    className="h-full rounded-full bg-cyan"
                    style={{ width: `${summary.swingPositionPct ?? 0}%` }}
                  />
                </div>
                <p className="mt-2 text-xs leading-relaxed text-secondary-text">{swingHint}</p>
              </div>
              <div className="rounded-xl border border-border/60 bg-card/70 p-4">
                <div className="flex items-center gap-2 text-xs text-muted-text">
                  <ShieldAlert className="h-3.5 w-3.5" />
                  {uiText('auto.components.1740')}
                </div>
                <div className="mt-2 flex items-baseline gap-2 font-mono text-base font-semibold">
                  <span className="text-success">{numberText(summary.support, 4)}</span>
                  <span className="text-muted-text">/</span>
                  <span className="text-danger">{numberText(summary.resistance, 4)}</span>
                </div>
                <p className="mt-2 text-xs leading-relaxed text-secondary-text">
                  {uiText('auto.components.1741')}
                </p>
              </div>
              <div className="rounded-xl border border-border/60 bg-card/70 p-4">
                <div className="flex items-center gap-2 text-xs text-muted-text">
                  {summary.trendTone === 'down'
                    ? <TrendingDown className="h-3.5 w-3.5" />
                    : <Crosshair className="h-3.5 w-3.5" />}
                  {uiText('auto.components.1386')}
                </div>
                <div className="mt-2 font-mono text-base font-semibold text-foreground">
                  {summary.riskReward == null ? '--' : `${numberText(summary.riskReward, 2)} : 1`}
                </div>
                <p className="mt-2 text-xs leading-relaxed text-secondary-text">{riskHint}</p>
              </div>
            </section>
          ) : null}
        </div>
      )}
    </Drawer>
  );
};

export default PlatformStockCockpitDrawer;
