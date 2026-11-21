import type React from 'react';
import { Badge, Tooltip } from '../common';
import type { NewStockItem } from '../../types/newStocks';
import { uiText } from '../../i18n/translate';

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
    return <Badge variant="info">{uiText('auto.components.1617')}</Badge>;
  }
  if (item.noLimitTradingDays === 1) {
    return <Badge variant="danger">{uiText('auto.components.1618')}</Badge>;
  }
  return (
    <Badge variant={item.remainingWindowDays <= 1 ? 'danger' : 'warning'}>
      {uiText('auto.components.1619')} {item.remainingWindowDays} {uiText('auto.components.1588')}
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
            <th className="px-3 py-2 font-medium">{uiText('auto.components.1620')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.components.1585')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.components.1587')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.components.1621')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.components.15')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.components.20')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.components.748')}</th>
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
              <td className="px-3 py-3 text-secondary-text">{item.tradingDaysElapsed} {uiText('auto.components.1588')}</td>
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
                    <Tooltip content={uiText('auto.components.1622')}>
                      <Badge variant="success" aria-label={uiText('auto.components.1623')}>{uiText('auto.components.1623')}</Badge>
                    </Tooltip>
                  ) : item.verifiedBy === 'multi_source' ? (
                    <Badge variant="success">{uiText('auto.components.1624')}</Badge>
                  ) : (
                    <Badge variant="success">{uiText('auto.components.1625')}</Badge>
                  )
                ) : item.conflict ? (
                  <Badge variant="danger">{uiText('auto.components.1626')}</Badge>
                ) : (
                  <span className="text-muted-text">{uiText('auto.components.583')}</span>
                )}
              </td>
              <td className="px-3 py-3">
                <button
                  type="button"
                  onClick={() => onReview(item)}
                  aria-label={`复核 ${item.code}`}
                  className="rounded-lg border border-border/70 px-3 py-1 text-xs text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
                >
                  {uiText('auto.components.1627')}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};
