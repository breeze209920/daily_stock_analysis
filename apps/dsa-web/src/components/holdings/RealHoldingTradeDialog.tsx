import { useEffect, useState } from 'react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { Input } from '../common/Input';
import { portfolioApi } from '../../api/portfolio';
import { toApiErrorMessage } from '../../api/error';
import type { HoldingView } from '../../hooks/useHoldingsOverview';
import type { PortfolioTradeCreateRequest } from '../../types/portfolio';

export type RealTradeMode = 'close' | 'add' | 't0' | 'new';

export interface RealHoldingTradeDialogProps {
  open: boolean;
  accountId: number | null;
  /** mode != 'new' 时必填；用于回填数量/价位/市场 */
  holding: HoldingView | null;
  mode: RealTradeMode;
  onClose: () => void;
  onDone: () => void;
}

function todayStr(): string {
  const d = new Date();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

function toPositiveNumber(value: string): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

function marketFor(holding: HoldingView | null): PortfolioTradeCreateRequest['market'] | undefined {
  if (!holding?.portfolioMarket) return 'cn';
  return holding.portfolioMarket as PortfolioTradeCreateRequest['market'];
}

/**
 * 真实持仓快捷交易登记（portfolio 手工记账）：
 * - 平仓：sell，默认全仓、现价
 * - 增仓：buy，默认现价
 * - 做T：同日先卖后买（同数量），两笔均成功才视为完成；卖出成功但买回失败时提示并刷新
 * - 新增持仓：buy，需输入代码
 * 失败时展示后端返回的可读错误（含超卖 409），不静默吞掉。
 */
export function RealHoldingTradeDialog({
  open,
  accountId,
  holding,
  mode,
  onClose,
  onDone,
}: RealHoldingTradeDialogProps) {
  const title = mode === 'close' ? '平仓' : mode === 'add' ? '增仓' : mode === 't0' ? '做T' : '新增持仓';

  const [symbol, setSymbol] = useState('');
  const [tradeDate, setTradeDate] = useState(todayStr());
  const [quantity, setQuantity] = useState('');
  const [price, setPrice] = useState('');
  const [buyPrice, setBuyPrice] = useState('');
  const [fee, setFee] = useState('');
  const [tax, setTax] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setBusy(false);
    setTradeDate(todayStr());
    const fallback = holding?.price ?? holding?.avgCost ?? 0;
    setSymbol(mode === 'new' ? '' : holding?.portfolioSymbol ?? holding?.code ?? '');
    setQuantity(mode === 'close' && holding ? String(holding.availableQuantity) : '');
    setPrice(fallback > 0 ? String(fallback) : '');
    setBuyPrice(fallback > 0 ? String(fallback) : '');
    setFee('');
    setTax('');
    setNote('');
  }, [open, mode, holding]);

  const submit = async () => {
    if (!accountId) {
      setError('真实账户未就绪，请先创建 portfolio 账户');
      return;
    }
    const symbolTrimmed = symbol.trim();
    if (!symbolTrimmed) {
      setError('请输入股票代码');
      return;
    }
    const qty = toPositiveNumber(quantity);
    if (qty <= 0) {
      setError('请输入有效数量（大于 0）');
      return;
    }
    const sellPrice = toPositiveNumber(price);
    const market = marketFor(holding);

    if (mode === 't0') {
      const bp = toPositiveNumber(buyPrice);
      if (sellPrice <= 0 || bp <= 0) {
        setError('请输入卖出价与买回价');
        return;
      }
      setBusy(true);
      setError(null);
      try {
        await portfolioApi.createTrade({
          accountId,
          symbol: symbolTrimmed,
          tradeDate,
          side: 'sell',
          quantity: qty,
          price: sellPrice,
          fee: toPositiveNumber(fee),
          tax: toPositiveNumber(tax),
          market,
          note: note.trim() || '做T-卖出',
        });
      } catch (err) {
        setError(toApiErrorMessage(err, '做T 卖出登记失败，未提交买回'));
        setBusy(false);
        return;
      }
      try {
        await portfolioApi.createTrade({
          accountId,
          symbol: symbolTrimmed,
          tradeDate,
          side: 'buy',
          quantity: qty,
          price: bp,
          market,
          note: note.trim() || '做T-买回',
        });
      } catch (err) {
        // 卖出已落账，无法回滚；提示并刷新，让用户看到卖出后的真实持仓
        setError(`卖出已登记成功，但买回登记失败：${toApiErrorMessage(err)}`);
        setBusy(false);
        onDone();
        return;
      }
      onDone();
      onClose();
      setBusy(false);
      return;
    }

    if (sellPrice <= 0) {
      setError('请输入有效价位（大于 0）');
      return;
    }
    const side: 'buy' | 'sell' = mode === 'close' ? 'sell' : 'buy';
    setBusy(true);
    setError(null);
    try {
      await portfolioApi.createTrade({
        accountId,
        symbol: symbolTrimmed,
        tradeDate,
        side,
        quantity: qty,
        price: sellPrice,
        fee: toPositiveNumber(fee),
        tax: toPositiveNumber(tax),
        market,
        note: note.trim() || undefined,
      });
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
      title={`${title}${holding ? ` · ${holding.name}（${holding.code}）` : ''}`}
      width={480}
      footer={
        <div className="flex items-center justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={onClose} disabled={busy}>
            取消
          </Button>
          <Button variant={mode === 'close' ? 'danger' : 'primary'} size="sm" onClick={() => void submit()} isLoading={busy}>
            确认{title}
          </Button>
        </div>
      }
    >
      <div className="space-y-3">
        {mode === 'new' ? (
          <Input label="股票代码" value={symbol} onChange={(e) => setSymbol(e.target.value)} placeholder="如 688112" autoFocus />
        ) : null}
        <div className="grid grid-cols-2 gap-3">
          <Input label="日期" type="date" value={tradeDate} onChange={(e) => setTradeDate(e.target.value)} />
          <Input
            label="数量（股）"
            type="number"
            inputMode="decimal"
            value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
            placeholder={mode === 'close' ? String(holding?.availableQuantity ?? '') : '100'}
            autoFocus={mode !== 'new'}
          />
        </div>
        {mode === 't0' ? (
          <div className="grid grid-cols-2 gap-3">
            <Input label="卖出价" type="number" inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} />
            <Input label="买回价" type="number" inputMode="decimal" value={buyPrice} onChange={(e) => setBuyPrice(e.target.value)} />
          </div>
        ) : (
          <Input
            label={mode === 'close' ? '平仓价位' : mode === 'add' ? '增仓价位' : '成交价'}
            type="number"
            inputMode="decimal"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
          />
        )}
        <div className="grid grid-cols-2 gap-3">
          <Input label="费用（可选）" type="number" inputMode="decimal" value={fee} onChange={(e) => setFee(e.target.value)} placeholder="0" />
          <Input label="印花税（可选）" type="number" inputMode="decimal" value={tax} onChange={(e) => setTax(e.target.value)} placeholder="0" />
        </div>
        <Input label="备注（可选）" value={note} onChange={(e) => setNote(e.target.value)} placeholder={`${title}登记`} />
        {holding ? (
          <div className="rounded-lg border border-border/60 bg-muted/20 px-3 py-2 text-[11px] leading-5 text-muted-text">
            当前持仓 {holding.quantity} 股 · 成本 {holding.avgCost.toFixed(3)} · 现价 {holding.price.toFixed(3)} · 可用 {holding.availableQuantity} 股
          </div>
        ) : null}
        {error ? <div className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-[12px] text-danger">{error}</div> : null}
      </div>
    </Modal>
  );
}
