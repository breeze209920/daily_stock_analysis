import { useState } from 'react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { alertsApi } from '../../api/alerts';
import type { AlertDirection, AlertRuleCreateRequest } from '../../types/alerts';
import type { HoldingView } from '../../hooks/useHoldingsOverview';
import { HOLDING_STOP_PREFIX, HOLDING_TAKE_PREFIX } from '../../hooks/useHoldingsOverview';
import { fmtPrice, fmtPct } from './formatters';

export interface StopLossTakeProfitDialogProps {
  open: boolean;
  onClose: () => void;
  holding: HoldingView;
  /** 保存成功后回调（用于 mutate 持仓/规则快照） */
  onDone: () => void;
}

const STOP_RATIOS = [-0.05, -0.08, -0.1];
const TAKE_RATIOS = [0.08, 0.1, 0.15];

function parsePrice(raw: string): number | null {
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? value : null;
}

function ratioPrice(base: number, ratio: number): string {
  if (!Number.isFinite(base) || base <= 0) return '';
  return (base * (1 + ratio)).toFixed(2);
}

/**
 * 止盈止损阈值：写入 AlertService 的 `price_cross` 规则（名称前缀识别，单标的），
 * 只做预警提醒，不触发自动卖出。已存在的规则原位更新，清空则停用（保留规则避免重复创建）。
 */
export function StopLossTakeProfitDialog({
  open,
  onClose,
  holding,
  onDone,
}: StopLossTakeProfitDialogProps) {
  // 父层只在打开时挂载本组件，直接用当前阈值初始化输入框
  const [stopInput, setStopInput] = useState(() => (holding.stopLoss ? holding.stopLoss.toFixed(2) : ''));
  const [takeInput, setTakeInput] = useState(() => (holding.takeProfit ? holding.takeProfit.toFixed(2) : ''));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const stopPrice = parsePrice(stopInput);
  const takePrice = parsePrice(takeInput);
  const basis = holding.avgCost > 0 ? holding.avgCost : holding.price;

  const buildPayload = (price: number, direction: AlertDirection): AlertRuleCreateRequest => ({
    name: `${direction === 'below' ? HOLDING_STOP_PREFIX : HOLDING_TAKE_PREFIX}${holding.code}`,
    targetScope: 'single_symbol',
    target: holding.symbol,
    alertType: 'price_cross',
    severity: 'critical',
    enabled: true,
    parameters: { direction, price },
  });

  const persist = async (
    price: number | null,
    ruleId: number | null,
    direction: AlertDirection,
  ) => {
    if (price == null) {
      if (ruleId != null) await alertsApi.disableRule(ruleId);
      return;
    }
    if (ruleId != null) {
      await alertsApi.updateRule(ruleId, buildPayload(price, direction));
      return;
    }
    await alertsApi.createRule(buildPayload(price, direction));
  };

  const save = async () => {
    if (stopPrice == null && takePrice == null && holding.stopRuleId == null && holding.takeRuleId == null) {
      setError('请至少填写止损价或止盈价');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await Promise.all([
        persist(stopPrice, holding.stopRuleId, 'below'),
        persist(takePrice, holding.takeRuleId, 'above'),
      ]);
      onDone();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存止盈止损失败');
    } finally {
      setBusy(false);
    }
  };

  const stopInvalid = stopPrice != null && holding.price > 0 && stopPrice >= holding.price;
  const takeInvalid = takePrice != null && holding.price > 0 && takePrice <= holding.price;

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={`止盈止损 · ${holding.name}（${holding.code}）`}
      width={480}
      footer={
        <div className="flex items-center justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={onClose} disabled={busy}>
            取消
          </Button>
          <Button variant="primary" size="sm" onClick={() => void save()} isLoading={busy}>
            保存阈值
          </Button>
        </div>
      }
    >
      <div className="space-y-3 text-xs text-secondary-text">
        <div className="flex flex-wrap gap-x-4 gap-y-1 rounded-lg border border-border/60 bg-background/40 px-3 py-2 text-[11px]">
          <span>
            现价 <span className="font-mono text-foreground">{fmtPrice(holding.price)}</span>
          </span>
          <span>
            成本 <span className="font-mono text-foreground">{fmtPrice(holding.avgCost)}</span>
          </span>
          <span>
            浮盈 <span className="font-mono text-foreground">{fmtPct(holding.pnlPct)}</span>
          </span>
          <span>
            今日 <span className="font-mono text-foreground">{fmtPct(holding.dayChangePct)}</span>
          </span>
        </div>

        <div>
          <label htmlFor="holding-stop-price" className="mb-1 block text-[11px] font-medium text-foreground">
            止损价（跌破提醒）
          </label>
          <input
            id="holding-stop-price"
            type="number"
            min="0"
            step="0.01"
            value={stopInput}
            onChange={(event) => {
              setStopInput(event.target.value);
              setError(null);
            }}
            placeholder="留空表示不设置止损"
            className="h-9 w-full rounded-lg border border-border/60 bg-background/45 px-2.5 font-mono text-sm text-foreground outline-none focus:border-primary/50"
          />
          <div className="mt-1.5 flex gap-1.5">
            {STOP_RATIOS.map((ratio) => (
              <button
                key={ratio}
                type="button"
                onClick={() => setStopInput(ratioPrice(basis, ratio))}
                className="h-7 rounded-md border border-border/50 bg-background/30 px-2 text-[10px] text-secondary-text hover:border-primary/30 hover:text-foreground"
              >
                成本 {(ratio * 100).toFixed(0)}%
              </button>
            ))}
          </div>
        </div>

        <div>
          <label htmlFor="holding-take-price" className="mb-1 block text-[11px] font-medium text-foreground">
            止盈价（突破提醒）
          </label>
          <input
            id="holding-take-price"
            type="number"
            min="0"
            step="0.01"
            value={takeInput}
            onChange={(event) => {
              setTakeInput(event.target.value);
              setError(null);
            }}
            placeholder="留空表示不设置止盈"
            className="h-9 w-full rounded-lg border border-border/60 bg-background/45 px-2.5 font-mono text-sm text-foreground outline-none focus:border-primary/50"
          />
          <div className="mt-1.5 flex gap-1.5">
            {TAKE_RATIOS.map((ratio) => (
              <button
                key={ratio}
                type="button"
                onClick={() => setTakeInput(ratioPrice(basis, ratio))}
                className="h-7 rounded-md border border-border/50 bg-background/30 px-2 text-[10px] text-secondary-text hover:border-primary/30 hover:text-foreground"
              >
                成本 +{(ratio * 100).toFixed(0)}%
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-lg border border-warning/30 bg-warning/10 px-2.5 py-2 text-[11px] text-warning">
          仅做站内提醒与通知推送，不会自动卖出；触发后请在此处或持仓快捷操作中手动卖出。
        </div>
        {stopInvalid ? (
          <div className="text-[11px] text-danger">止损价高于现价，保存后会立刻处于触发状态。</div>
        ) : null}
        {takeInvalid ? (
          <div className="text-[11px] text-danger">止盈价低于现价，保存后会立刻处于触发状态。</div>
        ) : null}
        {error ? <div className="text-[11px] text-danger">{error}</div> : null}
      </div>
    </Modal>
  );
}
