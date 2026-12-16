/**
 * lockedStocks 账本交易弹窗（pendingImport 卡片专用）
 *
 * 目标路径：apps/dsa-web/src/components/holdings/LockedHoldingTradeDialog.tsx
 * 若工程已有同名组件，用它替换本文件即可（props 契约见下）。
 *
 * 账本语义（既有口径）：
 *   平仓   = unlockStock
 *   增仓   = addTransaction(buy)
 *   做T    = addTransaction(sell) + addTransaction(buy)
 */
import type React from 'react';
import { useState } from 'react';
import { Button, Modal } from '../common';
import type { TradeKind } from '../../types/holdings';

export interface TradeDialogProps {
  title: string;
  mode: TradeKind;
  price: number;
  qty: number;
  cost: number;
  onCancel: () => void;
  onConfirm: (payload: { price: number; qty: number; buyBackPrice?: number }) => void | Promise<void>;
  code: string;
}

export default function LockedHoldingTradeDialog({
  title, mode, price, qty, cost, code, onCancel, onConfirm,
}: TradeDialogProps): React.ReactElement {
  const [px, setPx] = useState(String(price));
  const [n, setN] = useState(String(qty));
  const [buyBack, setBuyBack] = useState(String((price * 0.99).toFixed(2)));
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    const payload = {
      price: Number(px),
      qty: Math.round(Number(n)),
      ...(mode === 't' ? { buyBackPrice: Number(buyBack) } : {}),
    };
    if (!(payload.price > 0) || !(payload.qty > 0)) return;
    setBusy(true);
    await onConfirm(payload);
  };

  return (
    <Modal title={title} onClose={onCancel}>
      <div className="text-xs text-muted mb-3">
        lockedStocks 账本 · 成本 {cost.toFixed(2)} · 持仓 {qty} 股 · {code}
      </div>
      <div className="flex flex-col gap-3">
        <Field label={mode === 't' ? '卖出价（元/股，高抛）' : '价格（元/股）'} value={px} onChange={setPx} />
        {mode === 't' && <Field label="买回价（元/股，低吸）" value={buyBack} onChange={setBuyBack} />}
        <Field label="数量（股）" value={n} onChange={setN} />
        <div className="flex justify-end gap-2 mt-1">
          <Button variant="ghost" onClick={onCancel}>取消</Button>
          <Button disabled={busy} onClick={() => void submit()}>确认{mode === 'close' ? '平仓' : mode === 't' ? '做T' : '增仓'}</Button>
        </div>
      </div>
    </Modal>
  );
}

function Field({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-xs text-secondary">{label}</span>
      <input
        type="number"
        step="any"
        className="w-full rounded-lg border border-border-strong bg-tile text-fg px-3 py-2 text-sm outline-none"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}
