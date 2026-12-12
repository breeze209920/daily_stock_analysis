import { useEffect, useState } from 'react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { Input } from '../common/Input';
import { portfolioApi } from '../../api/portfolio';
import { toApiErrorMessage } from '../../api/error';
import type { PortfolioCashDirection } from '../../types/portfolio';
import { cn } from '../../utils/cn';

export interface RealHoldingCashDialogProps {
  open: boolean;
  accountId: number | null;
  /** 当前可用现金，仅展示参考 */
  currentCash?: number;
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

/**
 * 真实账户资金流水登记（portfolio 手工记账）：
 * 入金 / 出金；初始总资金通过「入金」一笔建立。
 * 出金时后端会校验可用现金，失败返回可读错误。
 */
export function RealHoldingCashDialog({
  open,
  accountId,
  currentCash = 0,
  onClose,
  onDone,
}: RealHoldingCashDialogProps) {
  const [eventDate, setEventDate] = useState(todayStr());
  const [direction, setDirection] = useState<PortfolioCashDirection>('in');
  const [amount, setAmount] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setBusy(false);
    setEventDate(todayStr());
    setDirection('in');
    setAmount('');
    setNote('');
  }, [open]);

  const submit = async () => {
    if (!accountId) {
      setError('真实账户未就绪，请先创建 portfolio 账户');
      return;
    }
    const amt = toPositiveNumber(amount);
    if (amt <= 0) {
      setError('请输入有效金额（大于 0）');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await portfolioApi.createCashLedger({
        accountId,
        eventDate,
        direction,
        amount: amt,
        note: note.trim() || (direction === 'in' ? '入金' : '出金'),
      });
      onDone();
      onClose();
    } catch (err) {
      setError(toApiErrorMessage(err, direction === 'in' ? '入金登记失败' : '出金登记失败'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title="资金管理"
      width={420}
      footer={
        <div className="flex items-center justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={onClose} disabled={busy}>
            取消
          </Button>
          <Button variant={direction === 'in' ? 'primary' : 'danger'} size="sm" onClick={() => void submit()} isLoading={busy}>
            确认{direction === 'in' ? '入金' : '出金'}
          </Button>
        </div>
      }
    >
      <div className="space-y-3">
        <div className="flex items-center gap-2">
          {(['in', 'out'] as const).map((dir) => (
            <button
              key={dir}
              type="button"
              onClick={() => setDirection(dir)}
              className={cn(
                'flex-1 rounded-lg border px-3 py-2 text-sm font-medium transition-colors',
                direction === dir
                  ? dir === 'in'
                    ? 'border-primary/50 bg-primary/10 text-primary'
                    : 'border-danger/50 bg-danger/10 text-danger'
                  : 'border-border/60 text-muted-text hover:text-foreground',
              )}
            >
              {dir === 'in' ? '入金' : '出金'}
            </button>
          ))}
        </div>
        <Input label="日期" type="date" value={eventDate} onChange={(e) => setEventDate(e.target.value)} />
        <Input
          label={direction === 'in' ? '入金金额' : '出金金额'}
          type="number"
          inputMode="decimal"
          value={amount}
          onChange={(e) => setAmount(e.target.value)}
          placeholder="0.00"
          autoFocus
        />
        <Input label="备注（可选）" value={note} onChange={(e) => setNote(e.target.value)} placeholder={direction === 'in' ? '初始资金/追加资金' : '转出资金'} />
        {currentCash > 0 ? (
          <div className="rounded-lg border border-border/60 bg-muted/20 px-3 py-2 text-[11px] text-muted-text">
            当前可用现金 {currentCash.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
          </div>
        ) : null}
        {error ? <div className="rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-[12px] text-danger">{error}</div> : null}
      </div>
    </Modal>
  );
}
