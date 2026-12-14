import React from 'react';
import type { AlertLogItem, AlertLogType } from '../../stores/alertLogStore';
import { uiText } from '../../i18n/translate';

// 类型定义已提升到全局 store（供资金管理等模块共写同一份日志）；
// 这里继续对外导出，保持既有 `import { type AlertLogItem } from './StockBarAlertLogs'` 可用。
export type { AlertLogItem, AlertLogType };

interface StockBarAlertLogsProps {
  logs: AlertLogItem[];
  onClear: () => void;
  /** 点击日志个股：打开该股控制台详情（无回调时条目仅 hover 展示） */
  onSelectLog?: (log: AlertLogItem) => void;
}

/** 类型 → 徽标样式（页眉滚动预警条复用，保证两处视觉一致） */
export const BADGE_STYLE: Record<AlertLogType, string> = {
  entry: 'bg-red-500/10 text-red-400 border-red-500/20',
  profit: 'bg-amber-500/10 text-amber-400 border-amber-500/20',
  loss: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20',
  crash: 'bg-red-600/10 text-red-500 border-red-600/20',
  surge: 'bg-orange-500/10 text-orange-400 border-orange-500/20',
  plunge: 'bg-red-700/10 text-red-400 border-red-700/20',
  target: 'bg-primary/10 text-primary border-primary/25',
  // [资金管理] 新增类型
  buy: 'bg-red-500/10 text-red-400 border-red-500/25',
  sell: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/25',
  signal: 'bg-sky-500/10 text-sky-400 border-sky-500/25',
  // 预测四价 LH：接近=蓝色观察，即将到达=琥珀色紧迫
  lh_near: 'bg-sky-500/10 text-sky-400 border-sky-500/25',
  lh_imminent: 'bg-amber-500/10 text-amber-400 border-amber-500/30',
};

/** 类型 → 中文标签（页眉滚动预警条复用） */
export const TYPE_LABEL: Record<AlertLogType, string> = {
  entry: '最佳入场',
  profit: '持仓止盈',
  loss: '触及止损',
  crash: '盘中闪崩',
  surge: '放量急拉',
  plunge: '放量急杀',
  target: '目标价',
  // [资金管理] 新增类型
  buy: '买入',
  sell: '卖出',
  signal: '交易信号',
  lh_near: 'LH接近',
  lh_imminent: 'LH即将到达',
};

const fmtMoney = (value?: number) =>
  typeof value === 'number' && Number.isFinite(value)
    ? `${value > 0 ? '+' : ''}${value.toFixed(2)}`
    : '';

const fmtPct = (value?: number) =>
  typeof value === 'number' && Number.isFinite(value)
    ? `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
    : '';

export const StockBarAlertLogs: React.FC<StockBarAlertLogsProps> = ({ logs, onClear, onSelectLog }) => {
  if (logs.length === 0) return null;

  return (
    <div className="mb-4 rounded-xl border border-warning/20 bg-warning/5 p-3.5 animate-in fade-in duration-300">
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center gap-1.5 text-labelToken font-bold text-warning uppercase tracking-wider select-none">
          <span className="relative flex h-2 w-2">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-red-400 opacity-75"></span>
            <span className="relative inline-flex rounded-full h-2 w-2 bg-red-500"></span>
          </span>
          {uiText('auto.components.1509')}{logs.length})
        </div>
        <button
          onClick={onClear}
          className="text-caption text-muted-text hover:text-foreground transition-colors"
        >
          {uiText('auto.components.1510')}
        </button>
      </div>
      <div className="max-h-36 overflow-y-auto space-y-1.5 pr-1 scrollbar-thin">
        {logs.map((log) => {
          const badgeStyle = BADGE_STYLE[log.type] ?? BADGE_STYLE.target;
          const typeLabel = TYPE_LABEL[log.type] ?? log.type;
          // [资金管理] 交易明细行：价格 / 数量 / 盈亏
          const hasTradeDetail =
            typeof log.price === 'number' ||
            typeof log.quantity === 'number' ||
            typeof log.pnl === 'number';
          const pnlColor =
            typeof log.pnl === 'number' && log.pnl !== 0
              ? log.pnl > 0
                ? 'text-danger'
                : 'text-success'
              : 'text-secondary-text';

          return (
            <div
              key={log.id}
              role={onSelectLog ? 'button' : undefined}
              tabIndex={onSelectLog ? 0 : undefined}
              onClick={onSelectLog ? () => onSelectLog(log) : undefined}
              onKeyDown={onSelectLog ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelectLog(log); } } : undefined}
              title={onSelectLog ? uiText('auto.components.2552') : undefined}
              className={`flex flex-col gap-1 rounded bg-card/40 border border-border/40 p-2 text-caption transition-colors ${
                onSelectLog ? 'cursor-pointer hover:bg-primary/10 hover:border-primary/40' : 'hover:bg-card/70'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="font-semibold text-foreground">{log.name} ({log.code})</span>
                <span className="text-microToken text-muted-text font-mono">{log.time}</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className={`px-1 rounded border text-nanoToken font-bold ${badgeStyle}`}>{typeLabel}</span>
                <span className="text-secondary-text truncate flex-1">{log.message}</span>
              </div>
              {hasTradeDetail && (
                <div className="flex items-center gap-2 text-microToken font-mono">
                  {typeof log.price === 'number' && (
                    <span className="text-secondary-text">{uiText('auto.components.1511')} {log.price.toFixed(2)}</span>
                  )}
                  {typeof log.quantity === 'number' && (
                    <span className="text-secondary-text">{uiText('auto.components.115')} {log.quantity}</span>
                  )}
                  {typeof log.pnl === 'number' && (
                    <span className={pnlColor}>
                      {uiText('auto.components.1512')} {fmtMoney(log.pnl)} ({fmtPct(log.pnlPct)})
                    </span>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};
