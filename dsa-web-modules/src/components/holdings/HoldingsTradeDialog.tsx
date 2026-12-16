/**
 * 持仓交易弹窗宿主
 *
 * 目标路径：apps/dsa-web/src/components/holdings/HoldingsTradeDialog.tsx
 * 职责：按账本来源分流到两套既有弹窗，不新造下单逻辑。
 *   pendingImport    → LockedHoldingTradeDialog（lockedStocks 账本）
 *   portfolioBacked  → RealHoldingTradeDialog（portfolio 主库）
 *
 * 依赖（工程已存在，直接 import；若路径不同按实际调整）：
 *   ../holdings/LockedHoldingTradeDialog
 *   ../holdings/RealHoldingTradeDialog
 */
import type React from 'react';
import type { RealHolding, TradeKind } from '../../types/holdings';
import { useHoldingsBridge } from '../../store/useHoldingsBridge';

// 复用工程既有弹窗
import LockedHoldingTradeDialog from './LockedHoldingTradeDialog';
import RealHoldingTradeDialog from './RealHoldingTradeDialog';

interface Props {
  holding: RealHolding;
  kind: TradeKind;
  onClose: () => void;
  /** 可选：成交后的额外回调（如 toast） */
  onDone?: (ok: boolean) => void;
}

/** 弹窗标题映射 */
const KIND_TITLE: Record<TradeKind, string> = {
  close: '平仓',
  t: '做T（高抛低吸）',
  add: '增仓',
};

export default function HoldingsTradeDialog({
  holding,
  kind,
  onClose,
  onDone,
}: Props): React.ReactElement {
  const trade = useHoldingsBridge((s) => s.trade);

  const handleDone = async (payload: {
    price: number;
    qty: number;
    buyBackPrice?: number;
  }) => {
    const ok = await trade({
      code: holding.code,
      kind,
      source: holding.source,
      price: payload.price,
      qty: payload.qty,
      buyBackPrice: payload.buyBackPrice,
      realTradeId: holding.realTradeId,
      lockedCode: holding.lockedCode,
    });
    onClose();
    onDone?.(ok);
  };

  const common = {
    code: holding.code,
    title: `${KIND_TITLE[kind]} · ${holding.name} ${holding.code}`,
    mode: kind,
    price: holding.price,
    qty: holding.qty,
    cost: holding.cost,
    onCancel: onClose,
    onConfirm: handleDone,
  };

  if (holding.source === 'pendingImport') {
    return <LockedHoldingTradeDialog {...common} />;
  }
  return <RealHoldingTradeDialog {...common} realTradeId={holding.realTradeId ?? 0} />;
}
