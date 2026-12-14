import { useMemo, useState } from 'react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { SimOrderTicket, type SimOrderType, type SimTradeSide } from '../sim/SimOrderTicket';
import { simApi, type SimOrderAdvice } from '../../api/sim';
import type { SimPosition } from '../../types/sim';
import type { HoldingView } from '../../hooks/useHoldingsOverview';
import { cn } from '../../utils/cn';
import { fmtPrice, fmtQty } from './formatters';
import { uiText } from '../../i18n/translate';

const LOT_SIZE = 100;

export type TradeIntent = 'add' | 'reduce' | 'exit';

export interface TradeDialogProps {
  open: boolean;
  onClose: () => void;
  accountId: number | null;
  holding: HoldingView;
  positions: SimPosition[];
  intent: TradeIntent;
  availableCash?: number;
  onDone: () => void;
}

function alignLot(value: number): number {
  return Math.max(0, Math.floor(Math.max(0, value) / LOT_SIZE) * LOT_SIZE);
}

function defaultQuantity(intent: TradeIntent, holding: HoldingView, availableCash: number): number {
  if (intent === 'exit') return alignLot(holding.availableQuantity);
  if (intent === 'reduce') return alignLot(holding.availableQuantity / 2);
  const price = holding.price > 0 ? holding.price : holding.avgCost;
  const budget = (availableCash > 0 ? availableCash : 0) * 0.25;
  const byCash = price > 0 ? budget / price : LOT_SIZE;
  return Math.max(LOT_SIZE, alignLot(byCash));
}

/**
 * 加仓/减仓/一键卖出：直接复用交易台的 `SimOrderTicket`（含下单预览与校验），
 * 提交前再显示一次预览确认，避免误触直接成交。
 */
export function TradeDialog({
  open,
  onClose,
  accountId,
  holding,
  positions,
  intent,
  availableCash = 0,
  onDone,
}: TradeDialogProps) {
  // 弹窗按需挂载（父层只在需要时渲染），因此直接用 props 初始化，不需要 effect 回填
  const [side, setSide] = useState<SimTradeSide>(intent === 'add' ? 'buy' : 'sell');
  const [orderType, setOrderType] = useState<SimOrderType>('market');
  const [quantity, setQuantity] = useState(() => String(defaultQuantity(intent, holding, availableCash)));
  const [limitPrice, setLimitPrice] = useState('');
  const [reason, setReason] = useState(() => `持仓快捷${intent === 'add' ? '加仓' : intent === 'reduce' ? '减仓' : '一键卖出'}`);
  const [advice, setAdvice] = useState<SimOrderAdvice | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const intentLabel = intent === 'add' ? '加仓' : intent === 'reduce' ? '减仓' : '一键卖出';

  const quoteHint = useMemo(
    () => `现价 ${fmtPrice(holding.price)} · 可用 ${fmtQty(holding.availableQuantity)} 股`,
    [holding.price, holding.availableQuantity],
  );

  const submit = async () => {
    if (!accountId) {
      setError('账户未就绪，无法下单');
      return;
    }
    const qty = Number(quantity);
    if (!Number.isFinite(qty) || qty <= 0) {
      setError('请输入有效数量');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await simApi.createOrder(accountId, {
        symbol: holding.symbol,
        side,
        quantity: qty,
        orderType,
        limitPrice: orderType === 'limit' ? Number(limitPrice) : 0,
        name: holding.name,
        reason: reason.trim() || `持仓快捷${intentLabel}`,
      });
      onDone();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '下单失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={`${intentLabel} · ${holding.name}（${holding.code}）`}
      width={560}
      footer={
        <div className="flex items-center justify-between gap-2">
          <span className="text-labelToken text-muted-text">{quoteHint}</span>
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" onClick={onClose} disabled={busy}>
              取消
            </Button>
            <Button
              variant={side === 'buy' ? 'primary' : 'danger'}
              size="sm"
              onClick={() => void submit()}
              isLoading={busy}
              disabled={!advice || !advice.ok}
              title={advice?.ok ? '按预览结果提交委托' : '请先生成有效的下单预览'}
            >
              {advice?.ok ? `确认${intentLabel}` : '待预览'}
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-2">
        <SimOrderTicket
          accountId={accountId ?? 0}
          symbol={holding.symbol}
          onSymbolChange={() => undefined}
          side={side}
          onSideChange={(value) => {
            setSide(value);
            setAdvice(null);
          }}
          orderType={orderType}
          onOrderTypeChange={(value) => {
            setOrderType(value);
            setAdvice(null);
          }}
          quantity={quantity}
          onQuantityChange={(value) => {
            setQuantity(value);
            setAdvice(null);
          }}
          limitPrice={limitPrice}
          onLimitPriceChange={(value) => {
            setLimitPrice(value);
            setAdvice(null);
          }}
          reason={reason}
          onReasonChange={setReason}
          positions={positions}
          availableCash={availableCash}
          fallbackPrice={holding.price}
          fallbackName={holding.name}
          fallbackChangePct={holding.dayChangePct ?? undefined}
          busy={busy}
          disabled={!accountId}
          onSubmit={setAdvice}
        />
        {advice ? (
          <div
            className={cn(
              'rounded-lg border px-2.5 py-2 text-labelToken leading-5',
              advice.ok
                ? 'border-cyan/30 bg-cyan/5 text-secondary-text'
                : 'border-danger/30 bg-danger/10 text-danger',
            )}
          >
            <div className="font-medium text-foreground">{uiText('auto.components.2728')}</div>
            <div>
              {uiText('auto.components.2363')} {fmtPrice(advice.referencePrice)} {uiText('auto.components.2729')}{' '}
              {advice.estimatedNotional ? advice.estimatedNotional.toFixed(2) : '--'} {uiText('auto.components.2730')}{' '}
              {advice.estimatedFee ? advice.estimatedFee.toFixed(2) : '--'}
            </div>
            {advice.errors?.length ? (
              <ul className="mt-1 list-disc pl-4">
                {advice.errors.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            ) : null}
            {advice.warnings?.length ? (
              <ul className="mt-1 list-disc pl-4 text-warning">
                {advice.warnings.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : (
          <div className="text-labelToken text-muted-text">
            {uiText('auto.components.2731')}{side === 'buy' ? uiText('auto.components.721') : uiText('auto.components.722')}{uiText('auto.components.2732')}
          </div>
        )}
        {error ? <div className="text-labelToken text-danger">{error}</div> : null}
      </div>
    </Modal>
  );
}
