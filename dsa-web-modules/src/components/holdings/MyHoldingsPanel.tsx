/**
 * 我的持仓面板（截图1 还原）
 *
 * 目标路径：apps/dsa-web/src/components/holdings/MyHoldingsPanel.tsx
 * 数据来自唯一 store；入口「持仓」点击后由 panelOpen 控制定位/展开。
 */
import type React from 'react';
import { useEffect, useState } from 'react';
import { CircleHelp, RefreshCw } from 'lucide-react';
import { Button, EmptyState, SectionCard } from '../common';
import { cn } from '../../utils/cn';
import { calcTotals, dirClass, signedPct } from '../../utils/holdingsMath';
import { useHoldingsBridge } from '../../store/useHoldingsBridge';
import HoldingCard from './HoldingCard';
import AddHoldingDialog from './AddHoldingDialog';
import FundManageDialog from './FundManageDialog';

interface Props {
  onSelectStock: (code: string, name: string) => void;
}

export default function MyHoldingsPanel({ onSelectStock }: Props): React.ReactElement {
  const { holdings, fund, loading, error, panelOpen, refresh } = useHoldingsBridge();
  const [collapsed, setCollapsed] = useState(false);
  const [showAdd, setShowAdd] = useState(false);
  const [showFund, setShowFund] = useState(false);

  // 首屏拉取真实持仓；入口与面板共用此数据
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const t = calcTotals(holdings);

  return (
    <SectionCard id="my-holdings-panel">
      <div className="flex items-center gap-2 flex-wrap px-4 py-3 border-b border-border">
        <button
          type="button"
          className="text-base font-bold"
          onClick={() => setCollapsed((c) => !c)}
        >
          {collapsed ? '▸' : '▾'} 我的持仓
        </button>
        <span className="font-mono text-xs text-muted bg-muted/10 rounded px-2 py-0.5">
          {holdings.length} 只
        </span>
        {panelOpen && <span className="text-xs text-warning">✓ 已与个股栏持仓入口打通</span>}
        <div className="ml-auto flex gap-2">
          <button type="button" aria-label="说明" onClick={() => setShowFund(true)}>
            <CircleHelp className="h-4 w-4 text-muted" />
          </button>
          <button type="button" aria-label="刷新" onClick={() => void refresh()}>
            <RefreshCw className={cn('h-4 w-4 text-muted', loading && 'animate-spin')} />
          </button>
        </div>
      </div>

      {!collapsed && (
        <div>
          <div className="flex gap-4 flex-wrap px-4 py-2 text-xs border-b border-border text-muted">
            <b className="text-secondary">持仓明细 · 每卡 1 只</b>
            <span><i className="inline-block w-1.5 h-1.5 rounded-full bg-danger mr-1" />涨 / 需手动</span>
            <span><i className="inline-block w-1.5 h-1.5 rounded-full bg-success mr-1" />跌</span>
            <span>左沿色条 = 风控状态</span>
            <span className="ml-auto">红涨绿跌 · A股口径</span>
          </div>

          {/* 统计条 */}
          <div className="flex items-center gap-3 flex-wrap px-4 py-2.5 text-xs border-b border-border">
            <span className="text-muted">真实持仓</span>
            <span className="font-mono font-bold">{holdings.length} 只</span>
            <span className="text-muted">今日</span>
            <span className={cn('font-mono font-bold', dirClass(t.todayPct))}>{signedPct(t.todayPct)}</span>
            <span className="text-muted">浮盈</span>
            <span className={cn('font-mono font-bold', dirClass(t.floatPct))}>{signedPct(t.floatPct)}</span>
            <span className="text-muted">市值</span>
            <span className="font-mono font-bold">{(t.mv / 10000).toFixed(2)}万</span>
            <span className="w-px h-4 bg-border-strong" />
            <span className="text-muted">总资金</span>
            <span className="font-mono font-bold">{fund.totalFund.toFixed(2)}</span>
            <span className="text-muted">可用现金</span>
            <span className={cn('font-mono font-bold', dirClass(fund.cash))}>{fund.cash.toFixed(2)}</span>
            <span className="text-muted">已实现</span>
            <span className={cn('font-mono font-bold', dirClass(fund.realized))}>{(fund.realized / 10000).toFixed(2)}万</span>
            <div className="ml-auto flex gap-2">
              <Button size="sm" onClick={() => setShowAdd(true)}>＋新增持仓</Button>
              <Button size="sm" variant="ghost" onClick={() => setShowFund(true)}>资金管理</Button>
            </div>
          </div>

          {error && <div className="px-4 py-3 text-sm text-danger">{error}</div>}

          <div className="flex flex-col gap-2.5 p-3">
            {holdings.length === 0 ? (
              <EmptyState text="暂无持仓，点击「新增持仓」添加" />
            ) : (
              holdings.map((h) => (
                <HoldingCard key={h.code} holding={h} onSelectStock={onSelectStock} />
              ))
            )}
          </div>
        </div>
      )}

      {showAdd && <AddHoldingDialog onClose={() => setShowAdd(false)} />}
      {showFund && <FundManageDialog onClose={() => setShowFund(false)} />}
    </SectionCard>
  );
}
