/**
 * lockedStocks 账本交易弹窗（pendingImport 卡片专用）
 *
 * 目标路径：apps/dsa-web/src/components/holdings/LockedHoldingTradeDialog.tsx
 * 若工程已有同名组件，用它替换本文件即可（props 契约见 TradeDialogProps）。
 *
 * 账本语义（既有口径，后端实现）：
 *   平仓   = unlockStock
 *   增仓   = addTransaction(buy)
 *   做T    = addTransaction(sell) + addTransaction(buy)
 *
 * UI 与校验逻辑已统一抽到 TradeDialogBase，本文件只注入账本说明。
 */
import type React from 'react';
import type { TradeDialogProps } from '../../types/holdings';
import TradeDialogBase from './TradeDialogBase';

export default function LockedHoldingTradeDialog({
  code, cost, qty, ...rest
}: TradeDialogProps): React.ReactElement {
  const ledgerNote = `lockedStocks 账本 · 成本 ${cost.toFixed(2)} · 持仓 ${qty} 股 · ${code}`;
  return <TradeDialogBase {...rest} code={code} cost={cost} qty={qty} ledgerNote={ledgerNote} />;
}
