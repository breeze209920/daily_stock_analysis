import { useState } from 'react';
import { AlertTriangle, ShieldCheck, TrendingUp } from 'lucide-react';

import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { SimOrderTicket, type SimOrderType, type SimTradeSide } from '../sim/SimOrderTicket';
import { simApi, type SimOrderAdvice } from '../../api/sim';
import type { SimPosition } from '../../types/sim';
import type { RealtimeQuote } from '../../api/kline';
import type { AccumulationBuyPlan } from '../../utils/accumulationBuyPlan';
import { cn } from '../../utils/cn';

const fmt = (v?: number | null): string =>
  typeof v === 'number' && Number.isFinite(v) ? v.toFixed(2) : '--';

export interface AccumulationBuyPrepCardProps {
  open: boolean;
  onClose: () => void;
  stockCode: string;
  stockName: string;
  accountId: number | null;
  positions: SimPosition[];
  availableCash: number;
  plan: AccumulationBuyPlan;
  quote?: RealtimeQuote | null;
  onDone?: (message: string) => void;
}

/**
 * 主力吸筹「准备买入」弹窗。
 *
 * 复用交易台 `SimOrderTicket` 的下单预览与校验，弹窗内**只做两件事**：
 * 1) 把吸筹预案的关注价作为限价预填，用户可自行改数量/价位/委托类型；
 * 2) 必须点击「确认买入」才真正调用 createOrder，绝不自动下单。
 *
 * 结构失效（跌破吸筹下沿）、资金不足一手时按钮禁用，不绕过后端校验。
 */
export function AccumulationBuyPrepCard({
  open,
  onClose,
  stockCode,
  stockName,
  accountId,
  positions,
  availableCash,
  plan,
  quote,
  onDone,
}: AccumulationBuyPrepCardProps) {
  const [side] = useState<SimTradeSide>('buy');
  const [orderType, setOrderType] = useState<SimOrderType>('limit');
  const [quantity, setQuantity] = useState(() => String(plan.quantity || 100));
  const [limitPrice, setLimitPrice] = useState(() => String(plan.entryPrice || ''));
  const [reason, setReason] = useState(() => `主力吸筹预案（${plan.grade}）· 关注价 ${fmt(plan.entryPrice)}`);
  const [advice, setAdvice] = useState<SimOrderAdvice | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 本组件按「打开即挂载、关闭即卸载」使用（父层用 open && <...> 控制），
  // 因此直接用 props 初始化表单，无需 effect 回填；每次打开都是一份全新的预案。

  const blocked = Boolean(plan.unavailableReason);
  const qtyNum = Number(quantity);
  const canSubmit = Boolean(accountId && advice?.ok && qtyNum > 0 && !blocked);

  const riskText: string[] = [];
  if (quote?.price && quote.price > 0 && quote.price < plan.stopPrice) {
    riskText.push('现价已跌破吸筹下沿，预案失效');
  }
  if (plan.grade === 'weak') riskText.push('吸筹强度偏弱，建议降低仓位或观望');
  if (!plan.active) riskText.push('吸筹区间已闭合，价格可能已离开建仓窗口');

  const submit = async () => {
    if (!accountId || !advice?.ok || blocked) return;
    setBusy(true);
    setError(null);
    try {
      await simApi.createOrder(accountId, {
        symbol: stockCode,
        side,
        quantity: qtyNum,
        orderType,
        limitPrice: orderType === 'limit' ? Number(limitPrice) : 0,
        name: stockName,
        reason: reason.trim() || '主力吸筹预案',
      });
      onDone?.(`已提交 ${stockCode} 模拟买入委托 ${qtyNum} 股`);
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
      title={
        <span className="inline-flex items-center gap-1.5">
          <TrendingUp className="h-4 w-4 text-fuchsia-400" />
          主力吸筹 · 准备买入 · {stockName || stockCode}
        </span>
      }
      width={600}
      footer={
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-labelToken text-muted-text">
            {blocked ? plan.unavailableReason : '价格在预案区间内；下单仍以模拟盘校验为准'}
          </span>
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" onClick={onClose} disabled={busy}>
              取消
            </Button>
            <Button
              variant="primary"
              size="sm"
              onClick={() => void submit()}
              isLoading={busy}
              disabled={!canSubmit}
              title={!accountId ? '模拟账户未就绪' : !advice?.ok ? '请先生成有效的下单预览' : blocked ? plan.unavailableReason ?? '' : '按预览结果提交委托'}
            >
              {advice?.ok ? '确认买入' : '待预览'}
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-2.5">
        {/* 预案要点：关注价 / 止损 / 目标 / 数量，一眼可核对 */}
        <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4" data-testid="accum-buy-plan">
          {[
            { label: '关注价', value: fmt(plan.entryPrice), tone: 'text-primary' },
            { label: '吸筹区间', value: `${fmt(plan.watchLow)}–${fmt(plan.watchHigh)}`, tone: 'text-foreground' },
            { label: '止损参考', value: fmt(plan.stopPrice), tone: 'text-success' },
            { label: '目标参考', value: fmt(plan.targetPrice), tone: 'text-danger' },
          ].map((cell) => (
            <div key={cell.label} className="rounded-lg border border-border/50 bg-background/40 px-2 py-1.5">
              <div className="text-caption text-muted-text">{cell.label}</div>
              <div className={cn('font-mono text-sm font-bold', cell.tone)}>{cell.value}</div>
            </div>
          ))}
        </div>

        <div className="rounded-lg border border-border/50 bg-background/30 px-2.5 py-1.5 text-labelToken leading-relaxed text-muted-text">
          <div className="font-semibold text-foreground/90">为什么是这个价位</div>
          <ul className="mt-0.5 list-disc pl-4">
            {plan.reasons.map((r) => <li key={r}>{r}</li>)}
          </ul>
        </div>

        {riskText.length > 0 && (
          <div className="flex items-start gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-labelToken leading-snug text-amber-400">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{riskText.join('；')}</span>
          </div>
        )}

        {/* 复用交易台下单条：价位已按预案预填，用户可改 */}
        <SimOrderTicket
          accountId={accountId ?? 0}
          symbol={stockCode}
          onSymbolChange={() => undefined}
          side={side}
          onSideChange={() => undefined}
          orderType={orderType}
          onOrderTypeChange={(value) => { setOrderType(value); setAdvice(null); }}
          quantity={quantity}
          onQuantityChange={(value) => { setQuantity(value); setAdvice(null); }}
          limitPrice={limitPrice}
          onLimitPriceChange={(value) => { setLimitPrice(value); setAdvice(null); }}
          reason={reason}
          onReasonChange={setReason}
          positions={positions}
          availableCash={availableCash}
          quote={quote ?? undefined}
          fallbackPrice={quote?.price ?? plan.entryPrice}
          fallbackName={stockName}
          fallbackChangePct={quote?.changePct ?? undefined}
          busy={busy}
          disabled={!accountId || blocked}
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
            {advice.errors?.length ? <div>{advice.errors.join('；')}</div> : null}
            {advice.warnings?.length ? (
              <div className="text-warning">{advice.warnings.join('；')}</div>
            ) : null}
            {advice.ok ? '预览通过：确认后将按以上参数提交模拟委托。' : null}
          </div>
        ) : null}
        {error ? <div className="text-labelToken text-danger">{error}</div> : null}

        <div className="flex items-start gap-1.5 rounded-lg border border-sky-500/30 bg-sky-500/5 px-2.5 py-1.5 text-caption leading-snug text-muted-text">
          <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-sky-400" />
          <span>{plan.disclaimer}</span>
        </div>
      </div>
    </Modal>
  );
}
