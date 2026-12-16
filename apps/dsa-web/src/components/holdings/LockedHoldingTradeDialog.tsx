import { useEffect, useState } from 'react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { Input } from '../common/Input';
import { lockedStocksApi } from '../../api/lockedStocks';
import { toApiErrorMessage } from '../../api/error';
import type { HoldingView } from '../../hooks/useHoldingsOverview';

export type LockedTradeMode = 'close' | 't0' | 'add';

export interface LockedHoldingTradeDialogProps {
  open: boolean;
  /** 必须来自 lockedStocks 持仓（pendingImport 或同时有 lockedStockId） */
  holding: HoldingView | null;
  mode: LockedTradeMode;
  onClose: () => void;
  onDone: () => void;
}

function toPositive(value: string): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/**
 * lockedStocks（标记买入/盯盘）账本的真实交易登记。
 *
 * 背景：真实持仓卡 = portfolio 持仓 ∪ lockedStocks(active)。
 * 之前只在 lockedStocks 的卡（pendingImport）只有「导入」按钮，
 * 导致「只增不减、卡片消不掉」。本弹窗补齐该账本的原生能力：
 * - 平仓：unlockStock(id, 结算价) → status=unlocked，退出 active，卡片消失；
 * - 做T：addTransaction(sell) + addTransaction(buy)，先卖后买同数量；
 * - 增仓：addTransaction(buy)。
 *
 * 与 RealHoldingTradeDialog(portfolio 账本) 分工：按卡片来源选账本，
 * 均为手工记账、只预警不下单，不接券商与资金账户。
 */
export function LockedHoldingTradeDialog({
  open,
  holding,
  mode,
  onClose,
  onDone,
}: LockedHoldingTradeDialogProps) {
  const title = mode === 'close' ? '平仓' : mode === 't0' ? '做T' : '增仓';
  const [quantity, setQuantity] = useState('');
  const [price, setPrice] = useState('');
  const [buyPrice, setBuyPrice] = useState('');
  const [fee, setFee] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setBusy(false);
    const fallback = holding?.price ?? holding?.avgCost ?? 0;
    setQuantity(mode === 'close' ? String(holding?.availableQuantity ?? holding?.quantity ?? '') : '');
    setPrice(fallback > 0 ? String(fallback) : '');
    setBuyPrice(fallback > 0 ? String(fallback) : '');
    setFee('');
  }, [open, mode, holding]);

  const submit = async () => {
    const lockedId = holding?.lockedStockId;
    if (!lockedId) {
      setError('该持仓无关联的盯盘记录，无法在此账本交易');
      return;
    }
    const qty = toPositive(quantity);
    if (qty <= 0) {
      setError('请输入有效数量（大于 0）');
      return;
    }
    const sellP = toPositive(price);
    const feeVal = toPositive(fee);
    const tradeDate = new Date().toISOString();

    setBusy(true);
    setError(null);
    try {
      if (mode === 'close') {
        if (sellP <= 0) {
          setError('请输入有效结算价');
          setBusy(false);
          return;
        }
        await lockedStocksApi.unlockStock(lockedId, sellP);
      } else if (mode === 't0') {
        const bp = toPositive(buyPrice);
        if (sellP <= 0 || bp <= 0) {
          setError('请输入卖出价与买回价');
          setBusy(false);
          return;
        }
        await lockedStocksApi.addTransaction(lockedId, {
          transaction_type: 'sell', trade_date: tradeDate,
          price: sellP, volume: qty, fee: feeVal, notes: '做T-卖出',
        });
        try {
          await lockedStocksApi.addTransaction(lockedId, {
            transaction_type: 'buy', trade_date: tradeDate,
            price: bp, volume: qty, notes: '做T-买回',
          });
        } catch (buyErr) {
          setError(`卖出已登记成功，但买回失败：${toApiErrorMessage(buyErr)}`);
          onDone();
          setBusy(false);
          return;
        }
      } else {
        if (sellP <= 0) {
          setError('请输入有效增仓价');
          setBusy(false);
          return;
        }
        await lockedStocksApi.addTransaction(lockedId, {
          transaction_type: 'buy', trade_date: tradeDate,
          price: sellP, volume: qty, fee: feeVal, notes: '增仓',
        });
      }
      onDone();
      onClose();
    } catch (err) {
      setError(toApiErrorMessage(err, `${title}登记失败`));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={`${title}${holding ? ` · ${holding.name}（${holding.code}）` : ''} · 盯盘账本`}
      width={460}
      footer={
        <div className="flex items-center justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={onClose} disabled={busy}>取消</Button>
          <Button variant={mode === 'close' ? 'danger' : 'primary'} size="sm" onClick={() => void submit()} isLoading={busy}>
            确认{title}
          </Button>
        </div>
      }
    >
      <div className="space-y-3">
        <div className="rounded-lg border border-border/60 bg-muted/20 px-3 py-2 text-labelToken leading-5 text-muted-text">
          该持仓来自盯盘（标记买入）账本，交易直接登记到盯盘记录，不写入 portfolio 账户。
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Input
            label={mode === 'close' ? '结算数量（默认全仓）' : mode === 't0' ? '做T数量' : '增仓数量（股）'}
            type="number" inputMode="decimal" value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
            placeholder={String(holding?.availableQuantity ?? holding?.quantity ?? '')}
          />
          <Input
            label={mode === 'close' ? '结算价' : mode === 't0' ? '卖出价' : '增仓价'}
            type="number" inputMode="decimal" value={price}
            onChange={(e) => setPrice(e.target.value)}
          />
        </div>
        {mode === 't0' ? (
          <Input label="买回价" type="number" inputMode="decimal" value={buyPrice} onChange={(e) => setBuyPrice(e.target.value)} />
        ) : null}
        {mode !== 'close' ? (
          <Input label="费用（可选）" type="number" inputMode="decimal" value={fee} onChange={(e) => setFee(e.target.value)} placeholder="0" />
        ) : null}
        {holding ? (
          <div className="rounded-lg border border-border/60 bg-muted/20 px-3 py-2 text-labelToken leading-5 text-muted-text">
            盯盘持仓 {holding.quantity} 股 · 成本 {holding.avgCost.toFixed(3)} · 现价 {holding.price.toFixed(3)} · 可用 {holding.availableQuantity} 股
          </div>
        ) : null}
        {error ? <div className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-xsToken text-danger">{error}</div> : null}
      </div>
    </Modal>
  );
}
