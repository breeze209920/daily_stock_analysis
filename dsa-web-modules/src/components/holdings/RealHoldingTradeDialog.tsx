/**
 * portfolio 主库交易弹窗（portfolioBacked 卡片专用）
 *
 * 目标路径：apps/dsa-web/src/components/holdings/RealHoldingTradeDialog.tsx
 * 若工程已有同名组件，用它替换本文件即可（props 契约见 TradeDialogProps）。
 *
 * 重要联动：portfolio 平仓成功后，必须在后端联动 unlockStock 清理关联
 * lockedStock，否则卡片会残留（既有踩坑）。本弹窗提交交由后端处理该联动。
 *
 * UI 与校验逻辑已统一抽到 TradeDialogBase，本文件只注入账本说明。
 */
import type React from 'react';
import type { TradeDialogProps } from '../../types/holdings';
import TradeDialogBase from './TradeDialogBase';

export default function RealHoldingTradeDialog({
  cost, qty, realTradeId: _realTradeId, ...rest
}: TradeDialogProps & { realTradeId: number }): React.ReactElement {
  // realTradeId 由 HoldingsTradeDialog 在提交时写入请求体，UI 底座不需要它
  const ledgerNote = `portfolio 主库 · 成本 ${cost.toFixed(2)} · 持仓 ${qty} 股`;
  return <TradeDialogBase {...rest} cost={cost} qty={qty} ledgerNote={ledgerNote} />;
}
