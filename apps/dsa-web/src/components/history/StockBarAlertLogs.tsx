import React from 'react';

export interface AlertLogItem {
  id: string;
  code: string;
  name: string;
  type: 'entry' | 'profit' | 'loss' | 'crash' | 'surge' | 'plunge' | 'target';
  message: string;
  time: string;
}

interface StockBarAlertLogsProps {
  logs: AlertLogItem[];
  onClear: () => void;
  /** 点击日志个股：打开该股控制台详情（无回调时条目仅 hover 展示） */
  onSelectLog?: (log: AlertLogItem) => void;
}

export const StockBarAlertLogs: React.FC<StockBarAlertLogsProps> = ({ logs, onClear, onSelectLog }) => {
  if (logs.length === 0) return null;

  return (
    <div className="mb-4 rounded-xl border border-warning/20 bg-warning/5 p-3.5 animate-in fade-in duration-300">
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center gap-1.5 text-[11px] font-bold text-warning uppercase tracking-wider select-none">
          <span className="relative flex h-2 w-2">
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-red-400 opacity-75"></span>
            <span className="relative inline-flex rounded-full h-2 w-2 bg-red-500"></span>
          </span>
          🛡️ 今日风控预警日志 ({logs.length})
        </div>
        <button
          onClick={onClear}
          className="text-[10px] text-muted-text hover:text-foreground transition-colors"
        >
          清空
        </button>
      </div>
      <div className="max-h-36 overflow-y-auto space-y-1.5 pr-1 scrollbar-thin">
        {logs.map((log) => {
          const badgeStyle = {
            entry: 'bg-red-500/10 text-red-400 border-red-500/20',
            profit: 'bg-amber-500/10 text-amber-400 border-amber-500/20',
            loss: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20',
            crash: 'bg-red-600/10 text-red-500 border-red-600/20',
            surge: 'bg-orange-500/10 text-orange-400 border-orange-500/20',
            plunge: 'bg-red-700/10 text-red-400 border-red-700/20',
            target: 'bg-primary/10 text-primary border-primary/25',
          }[log.type];

          const typeLabel = {
            entry: '最佳入场',
            profit: '持仓止盈',
            loss: '触及止损',
            crash: '盘中闪崩',
            surge: '放量急拉',
            plunge: '放量急杀',
            target: '目标价',
          }[log.type];

          return (
            <div
              key={log.id}
              role={onSelectLog ? 'button' : undefined}
              tabIndex={onSelectLog ? 0 : undefined}
              onClick={onSelectLog ? () => onSelectLog(log) : undefined}
              onKeyDown={onSelectLog ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelectLog(log); } } : undefined}
              title={onSelectLog ? '点击打开该股控制台详情' : undefined}
              className={`flex flex-col gap-1 rounded bg-card/40 border border-border/40 p-2 text-[10px] transition-colors ${
                onSelectLog ? 'cursor-pointer hover:bg-primary/10 hover:border-primary/40' : 'hover:bg-card/70'
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="font-semibold text-foreground">{log.name} ({log.code})</span>
                <span className="text-[9px] text-muted-text font-mono">{log.time}</span>
              </div>
              <div className="flex items-center gap-1.5">
                <span className={`px-1 rounded border text-[8px] font-bold ${badgeStyle}`}>{typeLabel}</span>
                <span className="text-secondary-text truncate flex-1">{log.message}</span>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
