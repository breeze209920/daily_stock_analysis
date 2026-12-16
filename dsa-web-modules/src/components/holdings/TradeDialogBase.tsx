/**
 * 交易弹窗通用底座（统一抽象）
 *
 * 目标路径：apps/dsa-web/src/components/holdings/TradeDialogBase.tsx
 * 抽取原因：LockedHoldingTradeDialog 与 RealHoldingTradeDialog 的 state、
 * submit 校验、表单结构、按钮文案完全重复，仅账本说明与账本语义不同。
 * 两个账本弹窗现在只需传入 ledgerNote + 各自账本标识即可。
 */
import type React from 'react';
import { useState } from 'react';
import { Button, Field, Modal } from '../common';
import type { TradeDialogProps } from '../../types/holdings';

export interface TradeDialogBaseProps extends TradeDialogProps {
  /** 账本说明文案（如「lockedStocks 账本 · ...」），由各账本弹窗提供 */
  ledgerNote: string;
}

/** 确认按钮文案，统一映射，消除三处重复的三元表达式 */
export const confirmLabel = (mode: TradeDialogProps['mode']): string =>
  mode === 'close' ? '平仓' : mode === 't' ? '做T' : '增仓';

export default function TradeDialogBase({
  title, mode, price, qty, ledgerNote, onCancel, onConfirm,
}: TradeDialogBaseProps): React.ReactElement {
  const [px, setPx] = useState(String(price));
  const [n, setN] = useState(String(qty));
  const [buyBack, setBuyBack] = useState((price * 0.99).toFixed(2));
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    const payload = {
      price: Number(px),
      qty: Math.round(Number(n)),
      ...(mode === 't' ? { buyBackPrice: Number(buyBack) } : {}),
    };
    if (!(payload.price > 0) || !(payload.qty > 0)) return;
    setBusy(true);
    try {
      await onConfirm(payload);
    } finally {
      setBusy(false); // 失败也复位，避免按钮永久禁用
    }
  };

  return (
    <Modal title={title} onClose={onCancel}>
      <div className="text-xs text-muted mb-3">{ledgerNote}</div>
      <div className="flex flex-col gap-3">
        <Field label={mode === 't' ? '卖出价（元/股，高抛）' : '价格（元/股）'} value={px} onChange={setPx} type="number" />
        {mode === 't' && <Field label="买回价（元/股，低吸）" value={buyBack} onChange={setBuyBack} type="number" />}
        <Field label="数量（股）" value={n} onChange={setN} type="number" />
        <div className="flex justify-end gap-2 mt-1">
          <Button variant="ghost" onClick={onCancel}>取消</Button>
          <Button disabled={busy} onClick={() => void submit()}>确认{confirmLabel(mode)}</Button>
        </div>
      </div>
    </Modal>
  );
}
