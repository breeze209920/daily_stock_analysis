import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Check,
  Loader2,
  Minus,
  Plus,
  Sparkles,
} from 'lucide-react';
import type { RealtimeQuote } from '../../api/kline';
import { simApi, type SimOrderAdvice } from '../../api/sim';
import type { SimPosition } from '../../types/sim';
import { cn } from '../../utils/cn';
import { StockAutocomplete } from '../StockAutocomplete/StockAutocomplete';
import { uiText } from '../../i18n/translate';

const LOT_SIZE = 100;
const ADVICE_DEBOUNCE_MS = 320;

export type SimTradeSide = 'buy' | 'sell';
export type SimOrderType = 'market' | 'limit';

export interface SimOrderTicketProps {
  accountId: number;
  symbol: string;
  onSymbolChange: (value: string) => void;
  side: SimTradeSide;
  onSideChange: (value: SimTradeSide) => void;
  orderType: SimOrderType;
  onOrderTypeChange: (value: SimOrderType) => void;
  quantity: string;
  onQuantityChange: (value: string) => void;
  limitPrice: string;
  onLimitPriceChange: (value: string) => void;
  reason: string;
  onReasonChange: (value: string) => void;
  positions: SimPosition[];
  availableCash: number;
  quote?: RealtimeQuote;
  fallbackPrice?: number;
  fallbackName?: string;
  fallbackChangePct?: number;
  busy?: boolean;
  disabled?: boolean;
  onSubmit: (advice: SimOrderAdvice | null) => void;
}

const fmtMoney = (value: number | null | undefined, digits = 2): string => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
};

const fmtPct = (value: number | null | undefined): string => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
};

const alignLot = (value: number): number =>
  Math.max(0, Math.floor(Math.max(0, value) / LOT_SIZE) * LOT_SIZE);

export const SimOrderTicket: React.FC<SimOrderTicketProps> = ({
  accountId,
  symbol,
  onSymbolChange,
  side,
  onSideChange,
  orderType,
  onOrderTypeChange,
  quantity,
  onQuantityChange,
  limitPrice,
  onLimitPriceChange,
  reason,
  onReasonChange,
  positions,
  availableCash,
  quote,
  fallbackPrice = 0,
  fallbackName = '',
  fallbackChangePct,
  busy = false,
  disabled = false,
  onSubmit,
}) => {
  const [advice, setAdvice] = useState<SimOrderAdvice | null>(null);
  const [adviceLoading, setAdviceLoading] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const requestSeq = useRef(0);

  const normalizedSymbol = symbol.trim().toUpperCase();
  const quantityNumber = Number(quantity);
  const limitNumber = Number(limitPrice);
  const position = useMemo(
    () => positions.find((item) => String(item.symbol).toUpperCase() === normalizedSymbol) ?? null,
    [normalizedSymbol, positions],
  );
  const referencePrice = useMemo(() => {
    if (quote?.price && quote.price > 0) return quote.price;
    if (position?.lastPrice && position.lastPrice > 0) return position.lastPrice;
    if (position?.avgCost && position.avgCost > 0) return position.avgCost;
    if (fallbackPrice > 0) return fallbackPrice;
    return advice?.referencePrice ?? 0;
  }, [advice?.referencePrice, fallbackPrice, position, quote?.price]);

  const displayPrice = quote?.price && quote.price > 0 ? quote.price : referencePrice;
  const displayChangePct =
    typeof quote?.changePct === 'number'
      ? quote.changePct
      : typeof fallbackChangePct === 'number'
        ? fallbackChangePct
        : 0;

  const effectivePrice = orderType === 'limit' && limitNumber > 0 ? limitNumber : referencePrice;
  const estimatedAmount =
    effectivePrice > 0 && quantityNumber > 0 ? effectivePrice * quantityNumber : 0;
  const estimatedFee =
    estimatedAmount > 0
      ? Math.max(5, advice?.estimatedFee && advice.estimatedFee > 0 ? advice.estimatedFee : estimatedAmount * 0.00035)
      : 0;
  const availableQuantity = Math.max(0, Number(position?.availableQuantity ?? 0));
  const maxBuyQuantity = useMemo(
    () =>
      referencePrice > 0 && availableCash > 0
        ? alignLot(Math.max(0, availableCash / referencePrice))
        : 0,
    [availableCash, referencePrice],
  );
  const maxQuantity = side === 'buy' ? maxBuyQuantity : availableQuantity;

  const updateLimitFromQuote = useCallback(() => {
    if (referencePrice > 0) onLimitPriceChange(referencePrice.toFixed(2));
  }, [onLimitPriceChange, referencePrice]);

  const handleSymbolChange = (value: string) => {
    const next = value.trim().toUpperCase();
    onSymbolChange(next);
    setLocalError(null);
    setAdvice(null);
  };

  const handleSymbolSubmit = (code: string, name?: string) => {
    const next = String(code || '').trim().toUpperCase();
    onSymbolChange(next);
    void name;
    setLocalError(null);
    setAdvice(null);
  };

  useEffect(() => {
    if (orderType !== 'limit' || limitNumber > 0 || !normalizedSymbol) return;
    updateLimitFromQuote();
  }, [limitNumber, normalizedSymbol, orderType, updateLimitFromQuote]);

  useEffect(() => {
    if (!accountId || !normalizedSymbol || !Number.isFinite(quantityNumber) || quantityNumber <= 0) {
      setAdvice(null);
      return;
    }
    const seq = requestSeq.current + 1;
    requestSeq.current = seq;
    setAdviceLoading(true);
    const timer = window.setTimeout(() => {
      void simApi
        .orderAdvice(accountId, {
          symbol: normalizedSymbol,
          side,
          quantity: quantityNumber,
          orderType,
          limitPrice: orderType === 'limit' && limitNumber > 0 ? limitNumber : null,
        })
        .then((result) => {
          if (requestSeq.current === seq) setAdvice(result);
        })
        .catch(() => {
          if (requestSeq.current === seq) setAdvice(null);
        })
        .finally(() => {
          if (requestSeq.current === seq) setAdviceLoading(false);
        });
    }, ADVICE_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [accountId, limitNumber, normalizedSymbol, orderType, quantityNumber, side]);

  const applyQuantity = (value: number) => {
    onQuantityChange(String(Math.max(0, Math.floor(value))));
    setLocalError(null);
  };

  const applyRatio = (ratio: number) => {
    if (!normalizedSymbol) {
      setLocalError('请先选择股票');
      return;
    }
    if (side === 'sell' && availableQuantity <= 0) {
      setLocalError('当前标的没有可卖数量');
      return;
    }
    if (side === 'buy' && (referencePrice <= 0 || availableCash <= 0)) {
      setLocalError('现价或可用资金尚未就绪');
      return;
    }
    const target = side === 'buy' ? maxBuyQuantity : availableQuantity;
    const sized = ratio >= 1 ? target : alignLot(target * ratio);
    applyQuantity(sized > 0 ? sized : side === 'sell' ? availableQuantity : 0);
  };

  const adjustQuantity = (delta: number) => {
    applyQuantity((Number(quantity) || 0) + delta);
  };

  const nudgeLimitPrice = (delta: number) => {
    const base =
      Number(limitPrice) > 0
        ? Number(limitPrice)
        : referencePrice > 0
          ? referencePrice
          : 0;
    if (base <= 0) return;
    const next = Math.max(0.01, base + delta);
    onLimitPriceChange(next.toFixed(2));
    setLocalError(null);
  };

  const submit = () => {
    if (!normalizedSymbol) {
      setLocalError('请填写或选择股票');
      return;
    }
    if (!Number.isFinite(quantityNumber) || quantityNumber <= 0) {
      setLocalError('委托数量必须大于 0');
      return;
    }
    if (quantityNumber % LOT_SIZE !== 0) {
      setLocalError(`委托数量需为 ${LOT_SIZE} 股的整数倍`);
      return;
    }
    if (side === 'sell' && quantityNumber > availableQuantity) {
      setLocalError(`可卖数量不足，当前可卖 ${availableQuantity} 股`);
      return;
    }
    if (orderType === 'limit' && (!Number.isFinite(limitNumber) || limitNumber <= 0)) {
      setLocalError('限价委托必须填写价格');
      return;
    }
    if (advice && !advice.ok) {
      setLocalError(advice.errors[0] ?? '当前委托参数不合法');
      return;
    }
    setLocalError(null);
    onSubmit(advice);
  };

  const displayError = localError ?? (advice && !advice.ok ? advice.errors[0] : null);
  const isBuy = side === 'buy';
  const strategyHint =
    advice?.recommendedOrderType && advice.recommendedOrderType !== orderType
      ? advice.recommendedOrderType
      : null;

  return (
    <section
      data-testid="sim-order-ticket"
      className="rounded-lg border border-border/70 bg-card/90"
      aria-label={uiText('auto.components.2357')}
    >
      <header className="flex items-center justify-between border-b border-border/60 px-3 py-2.5">
        <div>
          <h3 className="text-sm font-semibold text-foreground">{uiText('auto.components.2357')}</h3>
          <p className="mt-0.5 text-caption text-muted-text">{uiText('auto.components.2358')}</p>
        </div>
        <span className="rounded bg-background/70 px-2 py-1 font-mono text-caption text-muted-text">
          {uiText('auto.components.2359')} {LOT_SIZE} {uiText('auto.components.40')}
        </span>
      </header>

      <div className="space-y-3 p-3">
        <div className="grid grid-cols-2 gap-1 rounded-lg bg-background/70 p-1">
          <button
            type="button"
            aria-pressed={isBuy}
            onClick={() => onSideChange('buy')}
            className={cn(
              'flex h-10 items-center justify-center gap-1.5 rounded-md border text-sm font-semibold transition-colors',
              isBuy
                ? 'border-red-500/60 bg-red-500 text-white shadow-sm'
                : 'border-transparent text-secondary-text hover:bg-hover hover:text-foreground',
            )}
          >
            <ArrowUp className="h-4 w-4" />
            {uiText('auto.components.721')}
          </button>
          <button
            type="button"
            aria-pressed={!isBuy}
            onClick={() => onSideChange('sell')}
            className={cn(
              'flex h-10 items-center justify-center gap-1.5 rounded-md border text-sm font-semibold transition-colors',
              !isBuy
                ? 'border-emerald-500/60 bg-emerald-600 text-white shadow-sm'
                : 'border-transparent text-secondary-text hover:bg-hover hover:text-foreground',
            )}
          >
            <ArrowDown className="h-4 w-4" />
            {uiText('auto.components.722')}
          </button>
        </div>

        <div>
          <label className="mb-1 block text-labelToken font-medium text-secondary-text">{uiText('auto.components.1854')}</label>
          <StockAutocomplete
            value={symbol}
            onChange={handleSymbolChange}
            onSubmit={handleSymbolSubmit}
            disabled={disabled || busy}
            placeholder={uiText('auto.components.1620')}
            className="h-10 rounded-lg text-sm"
          />
        </div>

        {normalizedSymbol ? (
          <div className="rounded-lg border border-border/60 bg-background/45 px-3 py-2.5">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-baseline gap-2">
                  <span className="truncate text-sm font-semibold text-foreground">
                    {quote?.stockName || position?.name || fallbackName || normalizedSymbol}
                  </span>
                  <span className="shrink-0 font-mono text-labelToken text-muted-text">
                    {normalizedSymbol}
                  </span>
                </div>
                <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-caption text-muted-text">
                  <span>{uiText('auto.components.1730')} {fmtMoney(quote?.open)}</span>
                  <span>{uiText('auto.components.268')} {fmtMoney(quote?.high)}</span>
                  <span>{uiText('auto.components.269')} {fmtMoney(quote?.low)}</span>
                  <span>{uiText('auto.components.590')} {fmtMoney(quote?.prevClose)}</span>
                </div>
              </div>
              <div className="text-right">
                <div
                  className={cn(
                    'font-mono text-xl font-semibold tabular-nums',
                    displayChangePct > 0
                      ? 'text-danger'
                      : displayChangePct < 0
                        ? 'text-success'
                        : 'text-foreground',
                  )}
                >
                  {fmtMoney(displayPrice || undefined)}
                </div>
                <div
                  className={cn(
                    'font-mono text-labelToken',
                    displayChangePct > 0
                      ? 'text-danger'
                      : displayChangePct < 0
                        ? 'text-success'
                        : 'text-muted-text',
                  )}
                >
                  {fmtPct(displayChangePct)}
                </div>
              </div>
            </div>
            <div className="mt-2 flex items-center justify-between gap-2 border-t border-border/40 pt-2 text-caption">
              <span className="text-muted-text">
                {isBuy ? `可买 ${maxBuyQuantity} 股` : `可卖 ${availableQuantity} 股`}
              </span>
              <span className="text-muted-text">
                {isBuy ? `可用 ${fmtMoney(availableCash)} 元` : `持仓 ${position?.quantity ?? 0} 股`}
              </span>
            </div>
          </div>
        ) : (
          <div className="rounded-lg border border-dashed border-border/60 px-3 py-5 text-center text-xs text-muted-text">
            {uiText('auto.components.2360')}
          </div>
        )}

        <div className="grid grid-cols-[1fr_1fr] gap-2">
          <div>
            <label className="mb-1 block text-labelToken font-medium text-secondary-text">{uiText('auto.components.2361')}</label>
            <div className="grid grid-cols-2 gap-1 rounded-lg border border-border/60 bg-background/45 p-1">
              {(['market', 'limit'] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={orderType === value}
                  onClick={() => {
                    onOrderTypeChange(value);
                    if (value === 'limit' && (!limitPrice || Number(limitPrice) <= 0)) {
                      updateLimitFromQuote();
                    }
                  }}
                  className={cn(
                    'h-8 rounded-md text-xs font-medium transition-colors',
                    orderType === value
                      ? 'bg-card text-foreground shadow-sm ring-1 ring-border/70'
                      : 'text-muted-text hover:text-foreground',
                  )}
                >
                  {value === 'market' ? uiText('auto.components.2342') : uiText('auto.components.2341')}
                </button>
              ))}
            </div>
          </div>
          <div>
            <label className="mb-1 block text-labelToken font-medium text-secondary-text">
              {orderType === 'limit' ? uiText('auto.components.2362') : uiText('auto.components.2363')}
            </label>
            {orderType === 'limit' ? (
              <div className="flex h-10 overflow-hidden rounded-lg border border-border/60 bg-background/45">
                <button
                  type="button"
                  aria-label={uiText('auto.components.2364')}
                  onClick={() => nudgeLimitPrice(-0.01)}
                  className="flex w-9 shrink-0 items-center justify-center text-muted-text hover:bg-hover hover:text-foreground"
                >
                  <Minus className="h-3.5 w-3.5" />
                </button>
                <input
                  aria-label={uiText('auto.components.2341')}
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={limitPrice}
                  onChange={(event) => {
                    onLimitPriceChange(event.target.value);
                    setLocalError(null);
                  }}
                  className="min-w-0 flex-1 bg-transparent px-1 text-center font-mono text-sm text-foreground outline-none"
                />
                <button
                  type="button"
                  aria-label={uiText('auto.components.2365')}
                  onClick={() => nudgeLimitPrice(0.01)}
                  className="flex w-9 shrink-0 items-center justify-center text-muted-text hover:bg-hover hover:text-foreground"
                >
                  <Plus className="h-3.5 w-3.5" />
                </button>
              </div>
            ) : (
              <div className="flex h-10 items-center justify-center rounded-lg border border-border/60 bg-background/45 font-mono text-sm text-foreground">
                {fmtMoney(referencePrice || undefined)}
              </div>
            )}
          </div>
        </div>

        <div>
          <div className="mb-1 flex items-center justify-between">
            <label htmlFor="sim-order-quantity" className="text-labelToken font-medium text-secondary-text">
              {uiText('auto.components.2366')}
            </label>
            <span className="font-mono text-caption text-muted-text">{uiText('auto.components.2367')} {maxQuantity} {uiText('auto.components.40')}</span>
          </div>
          <div className="flex h-10 overflow-hidden rounded-lg border border-border/60 bg-background/45">
            <button
              type="button"
              aria-label={uiText('auto.components.2368')}
              onClick={() => adjustQuantity(-LOT_SIZE)}
              className="flex w-10 shrink-0 items-center justify-center text-muted-text hover:bg-hover hover:text-foreground"
            >
              <Minus className="h-4 w-4" />
            </button>
            <input
              id="sim-order-quantity"
              type="number"
              min="0"
              step={LOT_SIZE}
              value={quantity}
              onChange={(event) => {
                onQuantityChange(event.target.value);
                setLocalError(null);
              }}
              className="min-w-0 flex-1 bg-transparent text-center font-mono text-sm font-semibold text-foreground outline-none"
            />
            <button
              type="button"
              aria-label={uiText('auto.components.2369')}
              onClick={() => adjustQuantity(LOT_SIZE)}
              className="flex w-10 shrink-0 items-center justify-center text-muted-text hover:bg-hover hover:text-foreground"
            >
              <Plus className="h-4 w-4" />
            </button>
          </div>
          <div className="mt-1.5 grid grid-cols-4 gap-1">
            {[
              { label: '1/4', ratio: 0.25 },
              { label: '1/3', ratio: 1 / 3 },
              { label: '1/2', ratio: 0.5 },
              { label: '全部', ratio: 1 },
            ].map((item) => (
              <button
                key={item.label}
                type="button"
                onClick={() => applyRatio(item.ratio)}
                className="h-7 rounded-md border border-border/50 bg-background/30 text-caption font-medium text-secondary-text transition-colors hover:border-primary/30 hover:text-foreground"
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        <div>
          <label htmlFor="sim-order-reason" className="mb-1 block text-labelToken font-medium text-secondary-text">
            {uiText('auto.components.1699')}
          </label>
          <input
            id="sim-order-reason"
            type="text"
            value={reason}
            onChange={(event) => onReasonChange(event.target.value)}
            placeholder={uiText('auto.components.2370')}
            className="h-9 w-full rounded-lg border border-border/60 bg-background/45 px-2.5 text-xs text-foreground outline-none placeholder:text-muted-text focus:border-primary/50"
          />
        </div>

        <div className="rounded-lg border border-border/50 bg-background/35 px-3 py-2 text-labelToken">
          <div className="flex items-center justify-between">
            <span className="text-muted-text">{uiText('auto.components.2371')}</span>
            <span className="font-mono font-semibold text-foreground">{fmtMoney(estimatedAmount)}</span>
          </div>
          <div className="mt-1 flex items-center justify-between">
            <span className="text-muted-text">{uiText('auto.components.2372')}</span>
            <span className="font-mono text-secondary-text">{fmtMoney(estimatedFee)}</span>
          </div>
          {strategyHint ? (
            <button
              type="button"
              onClick={() => onOrderTypeChange(strategyHint as SimOrderType)}
              className="mt-2 flex w-full items-center justify-center gap-1 rounded-md border border-primary/30 bg-primary/10 px-2 py-1 text-caption font-medium text-primary transition-colors hover:bg-primary/15"
              title={advice?.reasons.join('；')}
            >
              <Sparkles className="h-3 w-3" />
              {uiText('auto.components.2373')}{strategyHint === 'limit' ? uiText('auto.components.2341') : uiText('auto.components.2342')}
            </button>
          ) : null}
        </div>

        {displayError ? (
          <div
            role="alert"
            className="flex items-start gap-1.5 rounded-md border border-danger/30 bg-danger/10 px-2 py-1.5 text-labelToken text-danger"
          >
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{displayError}</span>
          </div>
        ) : advice?.ok ? (
          <div className="flex items-center gap-1 text-caption text-success">
            <Check className="h-3 w-3" />
            {uiText('auto.components.2374')}
            {adviceLoading ? <Loader2 className="h-3 w-3 animate-spin" /> : null}
          </div>
        ) : null}

        {advice?.warnings?.length ? (
          <div className="space-y-1 rounded-md border border-warning/30 bg-warning/10 px-2 py-1.5 text-caption text-warning">
            {advice.warnings.slice(0, 2).map((warning) => (
              <div key={warning} className="flex items-start gap-1.5">
                <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                <span>{warning}</span>
              </div>
            ))}
          </div>
        ) : null}

        <button
          type="button"
          onClick={submit}
          disabled={disabled || busy || !normalizedSymbol}
          className={cn(
            'flex h-11 w-full items-center justify-center gap-2 rounded-lg text-sm font-bold text-white shadow-sm transition-all',
            isBuy
              ? 'bg-red-600 hover:bg-red-500 disabled:bg-red-600/40'
              : 'bg-emerald-600 hover:bg-emerald-500 disabled:bg-emerald-600/40',
            'disabled:cursor-not-allowed disabled:opacity-70',
          )}
        >
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
          {busy ? uiText('auto.components.1892') : `${isBuy ? uiText('auto.components.721') : uiText('auto.components.722')} ${normalizedSymbol || ''}`.trim()}
        </button>
      </div>
    </section>
  );
};

export default SimOrderTicket;
