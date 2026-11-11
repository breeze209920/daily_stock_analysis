import { useState, type ReactNode } from 'react';
import { ChevronDown, ChevronRight, RefreshCw } from 'lucide-react';
import type { HoldingsOverview, HoldingView } from '../../hooks/useHoldingsOverview';
import { cn } from '../../utils/cn';
import { Button } from '../common/Button';
import { PositionQuickActions } from './PositionQuickActions';
import { HoldingAlertBanner } from './HoldingAlertBanner';
import { alertRowClass, fmtCompactMoney, fmtPct, fmtPrice, fmtQty, pctToneClass } from './formatters';

export interface HoldingsSummaryBarProps {
  overview: HoldingsOverview;
  /** 是否显示加仓/减仓/止盈止损/卖出快捷操作 */
  showActions?: boolean;
  defaultOpen?: boolean;
  title?: string;
  /** 右侧附加内容，例如未读告警角标 */
  extra?: ReactNode;
  className?: string;
}

function ThresholdChip({
  label,
  value,
  state,
}: {
  label: string;
  value: number | null;
  state: HoldingView['stopState'];
  }) {
  const tone =
    state === 'breach' ? 'border-danger/50 text-danger' : state === 'near' ? 'border-warning/50 text-warning' : 'border-border/60 text-muted-text';
  return (
    <span className={cn('rounded border px-1 py-0.5 text-[10px] tabular-nums', tone)}>
      {label} {value != null ? fmtPrice(value) : '--'}
      {state === 'breach' ? ' 已触发' : state === 'near' ? ' 接近' : ''}
    </span>
  );
}

/**
 * 持仓汇总条：四个盯盘模块共用。收起时只显示加权涨跌与触发计数，
 * 展开后是完整的持仓管理表（名称/成本/数量/现价/今日/浮盈/阈值/快捷操作）。
 */
export function HoldingsSummaryBar({
  overview,
  showActions = true,
  defaultOpen = false,
  title = '我的持仓',
  extra,
  className,
}: HoldingsSummaryBarProps) {
  const [open, setOpen] = useState(defaultOpen);
  const { holdings, summary, accountId, positions, account, refresh, loading } = overview;

  if (summary.count === 0) return null;

  const availableCash = account?.cashAvailable ?? 0;

  return (
    <section className={cn('rounded-xl border border-border/70 bg-card/70', className)}>
      <HoldingAlertBanner overview={overview} />
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2">
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          className="flex items-center gap-1 text-xs font-semibold text-foreground"
          aria-expanded={open}
        >
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
          {title}
          <span className="rounded bg-cyan/10 px-1.5 py-0.5 font-mono text-[10px] text-cyan">
            {summary.count} 只
          </span>
        </button>
        <span className="text-[11px] text-muted-text">
          今日 <span className={cn('font-mono tabular-nums', pctToneClass(summary.dayChangePct))}>{fmtPct(summary.dayChangePct)}</span>
        </span>
        <span className="text-[11px] text-muted-text">
          浮盈 <span className={cn('font-mono tabular-nums', pctToneClass(summary.pnlPct))}>{fmtPct(summary.pnlPct)}</span>
        </span>
        <span className="text-[11px] text-muted-text">
          市值 <span className="font-mono tabular-nums text-foreground">{fmtCompactMoney(summary.marketValue)}</span>
        </span>
        {summary.alertCount > 0 ? (
          <span className="rounded border border-danger/40 bg-danger/10 px-1.5 py-0.5 text-[10px] font-medium text-danger">
            {summary.alertCount} 只触发阈值
          </span>
        ) : null}
        <div className="ml-auto flex items-center gap-2">
          {extra}
          <Button
            variant="ghost"
            size="xsm"
            onClick={() => void refresh()}
            disabled={loading}
            title="刷新持仓与阈值"
          >
            <RefreshCw className={cn('h-3 w-3', loading && 'animate-spin')} />
          </Button>
        </div>
      </header>

      {open ? (
        <div className="border-t border-border/60">
          <div className="hidden grid-cols-[minmax(0,1.6fr)_repeat(4,minmax(0,0.9fr))_minmax(0,1.6fr)] gap-2 px-3 py-1.5 text-[10px] text-muted-text sm:grid">
            <span>个股</span>
            <span className="text-right">成本 / 现价</span>
            <span className="text-right">数量（可用）</span>
            <span className="text-right">今日</span>
            <span className="text-right">浮盈</span>
            <span>阈值 / 操作</span>
          </div>
          <ul className="divide-y divide-border/40">
            {holdings.map((holding) => (
              <li
                key={holding.code}
                className={cn(
                  'grid grid-cols-2 gap-x-2 gap-y-1 px-3 py-2 text-[11px] sm:grid-cols-[minmax(0,1.6fr)_repeat(4,minmax(0,0.9fr))_minmax(0,1.6fr)] sm:items-center',
                  alertRowClass(holding.alertState),
                )}
              >
                <div className="min-w-0 sm:col-span-1">
                  <div className="truncate text-xs font-medium text-foreground">{holding.name}</div>
                  <div className="font-mono text-[10px] text-muted-text">{holding.code}</div>
                </div>
                <div className="text-right font-mono tabular-nums">
                  <div className="text-foreground">{fmtPrice(holding.avgCost)}</div>
                  <div className="text-[10px] text-muted-text">{fmtPrice(holding.price)}</div>
                </div>
                <div className="text-right font-mono tabular-nums text-foreground">
                  {fmtQty(holding.quantity)}
                  <span className="ml-1 text-[10px] text-muted-text">({fmtQty(holding.availableQuantity)})</span>
                </div>
                <div className={cn('text-right font-mono tabular-nums', pctToneClass(holding.dayChangePct))}>
                  {fmtPct(holding.dayChangePct)}
                </div>
                <div className={cn('text-right font-mono tabular-nums', pctToneClass(holding.pnlPct))}>
                  {fmtPct(holding.pnlPct)}
                </div>
                <div className="col-span-2 flex flex-wrap items-center gap-1 sm:col-span-1 sm:justify-end">
                  <ThresholdChip label="止" value={holding.stopLoss} state={holding.stopState} />
                  <ThresholdChip label="盈" value={holding.takeProfit} state={holding.takeState} />
                  {showActions ? (
                    <PositionQuickActions
                      compact
                      className="flex flex-wrap items-center gap-1"
                      holding={holding}
                      accountId={accountId}
                      positions={positions}
                      availableCash={availableCash}
                      onChanged={() => void refresh()}
                    />
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
