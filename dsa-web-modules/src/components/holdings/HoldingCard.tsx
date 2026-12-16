/**
 * 真实持仓卡片（还原四价预测 + 持仓判断 + 三按钮）
 *
 * 目标路径：apps/dsa-web/src/components/holdings/HoldingCard.tsx
 * 关键点：平仓/做T/增仓三按钮对所有账本来源都可见，消除「只增不减」。
 */
import type React from 'react';
import { useState } from 'react';
import type { RealHolding, TradeKind } from '../../types/holdings';
import { cn } from '../../utils/cn';
import { dirClass, holdingPnl, signedPct } from '../../utils/holdingsMath';
import { useHoldingsBridge } from '../../store/useHoldingsBridge';
import HoldingsTradeDialog from './HoldingsTradeDialog';

interface Props {
  holding: RealHolding;
  /** 与四价榜/临时持仓一致的个股详情入口 */
  onSelectStock: (code: string, name: string) => void;
}

/** 现价在 [low, high] 区间的游标位置（百分比） */
function rangePos(value: number, low: number, high: number): number {
  if (high <= low) return 50;
  return Math.max(0, Math.min(100, ((value - low) / (high - low)) * 100));
}

export default function HoldingCard({
  holding: h,
  onSelectStock,
}: Props): React.ReactElement {
  const [trade, setTrade] = useState<TradeKind | null>(null);
  const toggleHeld = useHoldingsBridge((s) => s.toggleHeld);

  const pnl = holdingPnl(h);
  const confCls = (h.confPct ?? 60) < 50 ? 'text-warning' : 'text-secondary';
  const riskBar =
    h.riskState === 'up'
      ? 'bg-danger'
      : h.riskState === 'down'
        ? 'bg-success'
        : 'bg-primary';
  const low = h.predL ?? h.price * 0.95;
  const high = h.predH ?? h.price * 1.05;
  const costPos = rangePos(h.cost, low, high);
  const nowPos = rangePos(h.price, low, high);

  return (
    <div className={cn('hcard relative rounded-xl border border-border-strong bg-card p-4 pl-5', h.held && 'border-warning/40')}>
      {/* 左沿风控色条 */}
      <span className={cn('absolute left-0 top-3 bottom-3 w-[3px] rounded-r', riskBar)} />

      {/* 第一行：名称/代码 + 三按钮 + 持有不动 */}
      <div className="flex flex-wrap items-center gap-2">
        <span className="rank font-mono text-xs font-bold bg-warning text-bg rounded px-1.5 py-0.5">
          {h.rank}
        </span>
        <button
          type="button"
          className="name text-base font-bold hover:text-primary border-b border-dashed border-transparent hover:border-primary"
          onClick={() => onSelectStock(h.code, h.name)}
        >
          {h.name}
        </button>
        <span className="code font-mono text-xs text-muted bg-muted/10 rounded px-1.5 py-0.5">{h.code}</span>
        <span className="font-mono text-[11px] text-danger border border-border rounded px-1.5 py-0.5">止 {h.stop ?? '--'}</span>
        <span className="font-mono text-[11px] text-success border border-border rounded px-1.5 py-0.5">盈 {h.target ?? '--'}</span>

        <div className="ml-auto flex flex-wrap gap-1.5">
          <button type="button" className="op op-sell" onClick={() => setTrade('close')}>平仓</button>
          <button className="op op-t" onClick={() => setTrade('t')}>做T</button>
          <button className="op op-add" onClick={() => setTrade('add')}>增仓</button>
          <button
            type="button"
            className={cn('op op-hold', h.held && 'on')}
            onClick={() => toggleHeld(h.code)}
          >
            持有不动
          </button>
        </div>
      </div>

      {/* 第二行：成本/现价 · 数量 · 今日 · 浮盈总盈亏 */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 mt-3">
        <Tile label="成本 / 现价" cls="text-primary">
          {h.cost.toFixed(2)}<span className="text-muted text-xs"> / </span>{h.price.toFixed(2)}
        </Tile>
        <Tile label="数量（可用）">
          {h.qty} <span className="text-muted text-xs">/ {h.qty}</span>
        </Tile>
        <Tile label="今日" cls={dirClass(h.todayPct)}>{signedPct(h.todayPct)}</Tile>
        <Tile label="浮盈 · 总盈亏(元)" cls={dirClass(pnl.pct)}>
          {`${signedPct(pnl.pct)} ${pnl.amount >= 0 ? '+' : ''}${pnl.amount.toFixed(2)}`}
        </Tile>
      </div>

      {/* 第三行：四价预测 + 持仓判断 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 mt-3 pt-3 border-t border-border">
        <div>
          <div className="text-xs text-secondary font-semibold mb-2">四价预测</div>
          <div className="flex gap-4 flex-wrap text-xs mb-2">
            <span className="text-muted">较成本 <b className={dirClass(h.predCostPct ?? 0)}>{signedPct(h.predCostPct ?? 0)}</b></span>
            <span className="text-muted">预测 下一交易日 <b className={dirClass(h.predNextPct ?? 0)}>{signedPct(h.predNextPct ?? 0)}</b></span>
          </div>
          <div className="flex gap-3 flex-wrap font-mono text-xs text-secondary">
            <span>开 <b className="text-fg">{h.predO?.toFixed(2) ?? '--'}</b></span>
            <span>高 <b className="text-fg">{h.predH?.toFixed(2) ?? '--'}</b></span>
            <span>低 <b className="text-fg">{h.predL?.toFixed(2) ?? '--'}</b></span>
            <span>收 <b className="text-danger">{h.predC?.toFixed(2) ?? '--'}</b></span>
          </div>
          {/* 区间游标：低 —— ●成本 ●现价 —— 高 */}
          <div className="relative h-6 mt-2">
            <div className="absolute left-0 right-0 top-3 h-1 rounded bg-gradient-to-r from-success via-warning to-danger" />
            <span className="absolute top-[7px] w-2 h-2 rounded-full border-2 border-bg bg-purple -translate-x-1/2" style={{ left: `${costPos}%` }} title={`成本 ${h.cost.toFixed(2)}`} />
            <span className="absolute top-[7px] w-2 h-2 rounded-full border-2 border-bg bg-primary -translate-x-1/2" style={{ left: `${nowPos}%` }} title={`现价 ${h.price.toFixed(2)}`} />
            <span className="absolute bottom-0 left-0 font-mono text-[10px] text-muted">{low.toFixed(2)}</span>
            <span className="absolute bottom-0 right-0 font-mono text-[10px] text-muted">{high.toFixed(2)}</span>
          </div>
          <div className="flex gap-3 flex-wrap text-[11px] text-muted mt-1">
            <span>置信 <b className={confCls}>{h.confLabel ?? '--'} {h.confPct ?? '--'}%</b></span>
            <span className="text-success">✓ 自治</span>
            <span>● 成本 {h.cost.toFixed(2)}</span>
            <span>● 现价 {h.price.toFixed(2)}</span>
          </div>
        </div>

        <div>
          <div className="text-xs text-secondary font-semibold mb-2">持仓判断</div>
          <JudgeRow k="现状" className={(h.confPct ?? 60) < 50 ? 'text-warning' : ''}>
            ● {h.judge ?? '持有观察'} · {h.pool ?? '--'}
          </JudgeRow>
          <JudgeRow k="执行" className="text-primary">{h.plan ?? '持有'}</JudgeRow>
          <JudgeRow k="风控">
            <span className="text-danger">止损 {h.stop ?? '--'}</span>
            <span className="mx-1 text-muted">·</span>
            <span className="text-success">目标 {h.target ?? '--'}</span>
          </JudgeRow>
        </div>
      </div>

      {trade && (
        <HoldingsTradeDialog
          holding={h}
          kind={trade}
          onClose={() => setTrade(null)}
        />
      )}
    </div>
  );
}

function Tile({ label, children, cls }: { label: string; children: React.ReactNode; cls?: string }) {
  return (
    <div className="tile rounded-lg border border-border bg-tile px-2.5 py-1.5 min-w-0">
      <div className="text-[11px] text-muted truncate">{label}</div>
      <div className={cn('font-mono text-lg font-bold leading-tight', cls)}>{children}</div>
    </div>
  );
}

function JudgeRow({ k, className, children }: { k: string; className?: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-2 text-xs leading-6">
      <span className="text-muted w-9 shrink-0">{k}</span>
      <span className={cn('text-secondary', className)}>{children}</span>
    </div>
  );
}
