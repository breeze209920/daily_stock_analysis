import type { HoldingView } from '../../hooks/useHoldingsOverview';
import { cn } from '../../utils/cn';
import { Tooltip } from '../common';
import { alertToneClass, fmtPct, fmtPrice, fmtQty } from './formatters';
import { uiText } from '../../i18n/translate';

interface HoldingBadgeProps {
  holding: HoldingView;
  /** 榜单行内用紧凑版：只保留数量与浮盈 */
  compact?: boolean;
  className?: string;
}

/** 行内「持仓」标识：数量 + 浮盈，阈值接近/触发时换成警示色。 */
export function HoldingBadge({ holding, compact = false, className }: HoldingBadgeProps) {
  const tone = alertToneClass(holding.alertState);
  const isReal = holding.source === 'real';
  const title = [
    `${holding.name}（${holding.code}）`,
    isReal ? '真实持仓 · 来自持仓盯盘（标记买入）' : '模拟持仓 · 模拟账户',
    `持仓 ${fmtQty(holding.quantity)} 股，可用 ${fmtQty(holding.availableQuantity)}`,
    `成本 ${fmtPrice(holding.avgCost)}，现价 ${fmtPrice(holding.price)}`,
    `浮盈 ${fmtPct(holding.pnlPct)}，今日 ${fmtPct(holding.dayChangePct)}`,
    holding.stopLoss ? `止损 ${holding.stopLoss.toFixed(2)}` : '未设止损',
    holding.takeProfit ? `止盈 ${holding.takeProfit.toFixed(2)}` : '未设止盈',
  ].join(' · ');

  return (
    <Tooltip content={title}>
      <span
        className={cn(
          'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption font-medium leading-4',
          holding.alertState === 'breach'
            ? 'border-danger/50 bg-danger/10'
            : holding.alertState === 'near'
              ? 'border-warning/40 bg-warning/10'
              : 'border-cyan/25 bg-cyan/10',
          tone,
          className,
        )}
      >
        <span className="font-semibold">{isReal ? uiText('auto.components.2703') : uiText('auto.components.2704')}</span>
        <span>{fmtQty(holding.quantity)}</span>
        <span className="tabular-nums">{fmtPct(holding.pnlPct)}</span>
        {!compact && holding.dayChangePct != null ? (
          <span className="tabular-nums opacity-80">{uiText('auto.components.2705')}{fmtPct(holding.dayChangePct)}</span>
        ) : null}
      </span>
    </Tooltip>
  );
}
