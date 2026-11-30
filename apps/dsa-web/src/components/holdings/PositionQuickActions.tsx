import { useState } from 'react';
import { Button } from '../common/Button';
import type { SimPosition } from '../../types/sim';
import type { HoldingView } from '../../hooks/useHoldingsOverview';
import { TradeDialog, type TradeIntent } from './TradeDialog';
import { StopLossTakeProfitDialog } from './StopLossTakeProfitDialog';
import { uiText } from '../../i18n/translate';

export interface PositionQuickActionsProps {
  holding: HoldingView;
  accountId: number | null;
  positions: SimPosition[];
  availableCash?: number;
  /** 紧凑版用于榜单/卡片右上角，按需收窄内边距 */
  compact?: boolean;
  /** 下单或改阈值成功后的统一刷新区（由父层传入 hook 的 refresh） */
  onChanged: () => void;
  className?: string;
}

/**
 * 持仓一键操作：加仓 / 减仓 / 止盈止损 / 卖出。
 * 交易类操作统一走 TradeDialog（复用 SimOrderTicket 的下单预览与二次确认），
 * 阈值走 StopLossTakeProfitDialog（只预警，不自动平仓）。
 */
export function PositionQuickActions({
  holding,
  accountId,
  positions,
  availableCash = 0,
  compact = false,
  onChanged,
  className,
}: PositionQuickActionsProps) {
  const [tradeIntent, setTradeIntent] = useState<TradeIntent | null>(null);
  const [thresholdOpen, setThresholdOpen] = useState(false);
  const size = compact ? 'xsm' : 'sm';

  return (
    <div className={className ?? 'flex flex-wrap items-center gap-1'}>
      <Button
        variant="outline"
        size={size}
        onClick={(event) => {
          event.stopPropagation();
          setTradeIntent('add');
        }}
        title={`加仓 ${holding.name}`}
      >
        {uiText('auto.components.2717')}
      </Button>
      <Button
        variant="secondary"
        size={size}
        onClick={(event) => {
          event.stopPropagation();
          setTradeIntent('reduce');
        }}
        title={`减仓 ${holding.name}`}
      >
        {uiText('auto.components.144')}
      </Button>
      <Button
        variant="ghost"
        size={size}
        onClick={(event) => {
          event.stopPropagation();
          setThresholdOpen(true);
        }}
        title={uiText('auto.components.2718')}
      >
        {uiText('auto.components.2719')}
      </Button>
      <Button
        variant="danger-subtle"
        size={size}
        onClick={(event) => {
          event.stopPropagation();
          setTradeIntent('exit');
        }}
        title={`卖出 ${holding.name}`}
      >
        {uiText('auto.components.722')}
      </Button>

      {tradeIntent ? (
        <TradeDialog
          open
          onClose={() => setTradeIntent(null)}
          accountId={accountId}
          holding={holding}
          positions={positions}
          intent={tradeIntent}
          availableCash={availableCash}
          onDone={onChanged}
        />
      ) : null}
      {thresholdOpen ? (
        <StopLossTakeProfitDialog
          key={`${holding.code}-threshold`}
          open
          onClose={() => setThresholdOpen(false)}
          holding={holding}
          onDone={onChanged}
        />
      ) : null}
    </div>
  );
}
