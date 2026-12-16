/**
 * 资金管理弹窗
 *
 * 目标路径：apps/dsa-web/src/components/holdings/FundManageDialog.tsx
 */
import type React from 'react';
import { Button, Modal } from '../common';
import { calcTotals, dirClass, signedPct } from '../../utils/holdingsMath';
import { cn } from '../../utils/cn';
import { useHoldingsBridge } from '../../store/useHoldingsBridge';

interface Props {
  onClose: () => void;
}

export default function FundManageDialog({ onClose }: Props): React.ReactElement {
  const { holdings, fund } = useHoldingsBridge();
  const t = calcTotals(holdings);

  const rows: [string, string, string?][] = [
    ['总资金', fund.totalFund.toFixed(2)],
    ['可用现金', fund.cash.toFixed(2), dirClass(fund.cash)],
    ['持仓市值', t.mv.toFixed(2)],
    ['浮动盈亏', `${t.floatPnl.toFixed(2)}（${signedPct(t.floatPct)}）`, dirClass(t.floatPct)],
    ['已实现', fund.realized.toFixed(2), dirClass(fund.realized)],
  ];

  return (
    <Modal title="资金管理" onClose={onClose}>
      <div className="flex flex-col gap-2 text-sm">
        {rows.map(([k, v, cls]) => (
          <div key={k} className="flex justify-between">
            <span className="text-muted">{k}</span>
            <span className={cn('font-mono font-bold', cls)}>{v}</span>
          </div>
        ))}
        <div className="flex justify-end mt-3">
          <Button variant="ghost" onClick={onClose}>关闭</Button>
        </div>
      </div>
    </Modal>
  );
}
