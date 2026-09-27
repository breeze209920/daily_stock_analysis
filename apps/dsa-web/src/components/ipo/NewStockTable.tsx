import type React from 'react';
import { Badge, Tooltip } from '../common';
import type { NewStockItem } from '../../types/newStocks';

interface NewStockTableProps {
  items: NewStockItem[];
  onReview: (item: NewStockItem) => void;
  /** 提醒定位高亮代码 */
  highlightCode: string | null;
}

/** 倒计时徽标：按板块规则展示无涨跌幅期剩余交易日 / 首日限制；已转正不显示 */
const renderCountdownBadge = (item: NewStockItem) => {
  if (item.state !== 'in_window') {
    return <span className="text-muted-text">--</span>;
  }
  if (item.noLimitTradingDays === 0) {
    return <Badge variant="info">首日 ±44%/−36%</Badge>;
  }
  if (item.noLimitTradingDays === 1) {
    return <Badge variant="danger">首日无涨跌幅</Badge>;
  }
  return (
    <Badge variant={item.remainingWindowDays <= 1 ? 'danger' : 'warning'}>
      剩 {item.remainingWindowDays} 个交易日
    </Badge>
  );
};

/** 新股列表：代码/名称、上市日、已交易天数、倒计时、状态、数据源校验与复核入口 */
export const NewStockTable: React.FC<NewStockTableProps> = ({
  items,
  onReview,
  highlightCode,
}) => {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[880px] text-left text-sm">
        <thead className="border-b border-border/60 text-xs uppercase text-muted-text">
          <tr>
            <th className="px-3 py-2 font-medium">代码 / 名称</th>
            <th className="px-3 py-2 font-medium">上市日</th>
            <th className="px-3 py-2 font-medium">已交易</th>
            <th className="px-3 py-2 font-medium">倒计时</th>
            <th className="px-3 py-2 font-medium">状态</th>
            <th className="px-3 py-2 font-medium">数据源</th>
            <th className="px-3 py-2 font-medium">操作</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border/40">
          {items.map((item) => (
            <tr
              key={item.code}
              id={`new-stock-row-${item.code}`}
              className={highlightCode === item.code ? 'bg-primary/10' : undefined}
            >
              <td className="px-3 py-3">
                <div className="flex flex-col gap-0.5">
                  <span className="font-medium text-foreground">{item.name}</span>
                  <span className="font-mono text-xs text-muted-text">{item.code}</span>
                </div>
              </td>
              <td className="px-3 py-3 text-secondary-text">{item.listingDate ?? '--'}</td>
              <td className="px-3 py-3 text-secondary-text">{item.tradingDaysElapsed} 个交易日</td>
              <td className="px-3 py-3">
                {renderCountdownBadge(item)}
              </td>
              <td className="px-3 py-3">
                <div className="flex flex-wrap items-center gap-1.5">
                  {item.stateLabel.startsWith(item.boardLabel) ? null : (
                    <span className="text-xs text-muted-text">{item.boardLabel}</span>
                  )}
                  <Badge variant={item.state === 'in_window' ? 'info' : 'default'}>{item.stateLabel}</Badge>
                </div>
              </td>
              <td className="px-3 py-3">
                {item.verified ? (
                  item.verifiedBy === 'exchange' ? (
                    <Tooltip content="交易所上市名录">
                      <Badge variant="success" aria-label="权威名录">权威名录</Badge>
                    </Tooltip>
                  ) : item.verifiedBy === 'multi_source' ? (
                    <Badge variant="success">多源一致</Badge>
                  ) : (
                    <Badge variant="success">已校验</Badge>
                  )
                ) : item.conflict ? (
                  <Badge variant="danger">多源冲突·待复核</Badge>
                ) : (
                  <span className="text-muted-text">未验证</span>
                )}
              </td>
              <td className="px-3 py-3">
                <button
                  type="button"
                  onClick={() => onReview(item)}
                  aria-label={`复核 ${item.code}`}
                  className="rounded-lg border border-border/70 px-3 py-1 text-xs text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
                >
                  复核
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};
