/**
 * 新增持仓弹窗
 *
 * 目标路径：apps/dsa-web/src/components/holdings/AddHoldingDialog.tsx
 * 成本口径红线：字段标注「买入价（元/股）」，提交总金额 = 买入价 × 数量。
 * 复用 RealHoldingTradeDialog 的 mode='new'（见既有需求），此处为独立录入入口。
 */
import type React from 'react';
import { useState } from 'react';
import { Button, Modal } from '../common';
import apiClient from '../../api/index';
import { isCostAbnormal } from '../../utils/holdingsMath';
import { useHoldingsBridge } from '../../store/useHoldingsBridge';

interface Props {
  onClose: () => void;
}

export default function AddHoldingDialog({ onClose }: Props): React.ReactElement {
  const refresh = useHoldingsBridge((s) => s.refresh);
  const [name, setName] = useState('');
  const [code, setCode] = useState('');
  const [price, setPrice] = useState('');
  const [qty, setQty] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    const p = Number(price);
    const q = Math.round(Number(qty));
    const amount = p * q;
    // 成本口径校验：防止把单价填进金额字段导致成本变 0.56
    if (!name.trim() || !code.trim() || isCostAbnormal(amount, q, p)) {
      setErr('请填写有效的名称、代码、买入价与数量（买入价应为元/股）');
      return;
    }
    setBusy(true);
    try {
      // 后端按 estAmount = 买入价 × 数量 入账，成本 = amount / qty = 买入价
      await apiClient.post('/api/v1/holdings/add', {
        name: name.trim(),
        code: code.trim(),
        estAmount: amount,
        quantity: q,
      });
      await refresh();
      onClose();
    } catch {
      setErr('新增失败，请重试');
      setBusy(false);
    }
  };

  return (
    <Modal title="新增持仓" onClose={onClose}>
      <div className="flex flex-col gap-3">
        <Field label="股票名称" value={name} onChange={setName} placeholder="如：青岛食品" />
        <Field label="股票代码" value={code} onChange={setCode} placeholder="如：001219" />
        <Field label="买入价（元/股）" value={price} onChange={setPrice} placeholder="15.21" type="number" />
        <Field label="数量（股）" value={qty} onChange={setQty} placeholder="600" type="number" />
        <div className="text-xs text-muted">入账总金额 = 买入价 × 数量 = {(Number(price) * Number(qty)).toFixed(2)} 元</div>
        {err && <div className="text-xs text-danger">{err}</div>}
        <div className="flex justify-end gap-2 mt-2">
          <Button variant="ghost" onClick={onClose}>取消</Button>
          <Button disabled={busy} onClick={() => void submit()}>确认新增</Button>
        </div>
      </div>
    </Modal>
  );
}

function Field({
  label, value, onChange, placeholder, type = 'text',
}: {
  label: string; value: string; onChange: (v: string) => void; placeholder?: string; type?: string;
}) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-xs text-secondary">{label}</span>
      <input
        className="w-full rounded-lg border border-border-strong bg-tile text-fg px-3 py-2 text-sm outline-none focus:border-primary"
        type={type}
        step="any"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}
