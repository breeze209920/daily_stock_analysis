import React, { useMemo } from 'react';
import useSWR from 'swr';
import { Activity, AlertTriangle, Info, Radar, Zap } from 'lucide-react';
import { cn } from '../../utils/cn';
import {
  getTradingMonitorSnapshot,
  type TradingMonitorLevel,
  type TradingMonitorSignal,
  type TradingMonitorSnapshot,
} from '../../api/tradingMonitor';

const LEVEL_META: Record<
  TradingMonitorLevel,
  { label: string; badge: string; row: string; priority: string }
> = {
  normal: {
    label: '正常',
    badge: 'border-border/50 bg-background/60 text-muted-foreground',
    row: 'border-border/40 bg-background/20',
    priority: '—',
  },
  deviation_warn: {
    label: '普通偏差预警',
    badge: 'border-amber-500/40 bg-amber-500/10 text-amber-500',
    row: 'border-amber-500/30 bg-amber-500/5',
    priority: '低',
  },
  key_confirm: {
    label: '关键点位确认',
    badge: 'border-sky-500/40 bg-sky-500/10 text-sky-500',
    row: 'border-sky-500/35 bg-sky-500/5',
    priority: '中',
  },
  strong_signal: {
    label: '强交易信号',
    badge: 'border-danger/50 bg-danger/15 text-danger',
    row: 'border-danger/45 bg-danger/10',
    priority: '高',
  },
};

const ACTION_META: Record<string, { label: string; className: string }> = {
  watch: { label: '观察', className: 'text-muted-foreground' },
  entry: { label: '入场提示', className: 'text-success' },
  exit: { label: '抛售提示', className: 'text-danger' },
};

const fmtPct = (value?: number | null, digits = 2) =>
  typeof value === 'number' && Number.isFinite(value) ? `${value.toFixed(digits)}%` : '—';

const fmtPrice = (value?: number | null) =>
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(3) : '—';

const fmtAge = (ms?: number | null) => {
  if (typeof ms !== 'number' || !Number.isFinite(ms)) return '—';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
};

interface TradingMonitorPanelProps {
  onSelectStock?: (code: string, name?: string) => void;
  /** 轮询间隔（毫秒），默认 1s；实际新鲜度看 dataAgeMs。 */
  refreshInterval?: number;
  className?: string;
}

const SignalRow: React.FC<{
  item: TradingMonitorSignal;
  onSelectStock?: (code: string, name?: string) => void;
}> = ({ item, onSelectStock }) => {
  const level = LEVEL_META[item.level] ?? LEVEL_META.normal;
  const action = ACTION_META[item.action] ?? ACTION_META.watch;
  const clickable = typeof onSelectStock === 'function';
  return (
    <div
      role={clickable ? 'button' : undefined}
      tabIndex={clickable ? 0 : undefined}
      onClick={() => clickable && onSelectStock?.(item.stockCode, item.stockName)}
      onKeyDown={(event) => {
        if (!clickable) return;
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onSelectStock?.(item.stockCode, item.stockName);
        }
      }}
      className={cn(
        'grid grid-cols-12 items-center gap-2 rounded-lg border px-2.5 py-2 text-xs transition-colors',
        level.row,
        clickable && 'cursor-pointer hover:border-primary/40',
      )}
      data-testid={`trading-monitor-row-${item.stockCode}`}
    >
      <div className="col-span-3 min-w-0">
        <div className="truncate font-medium text-foreground">
          {item.stockName || item.stockCode}
        </div>
        <div className="font-mono text-[10px] text-muted-foreground">{item.stockCode}</div>
      </div>
      <div className="col-span-3">
        <span className={cn('rounded border px-1.5 py-0.5 text-[10px]', level.badge)}>
          {level.label}
        </span>
        <div className={cn('mt-1 text-[10px]', action.className)}>{action.label}</div>
      </div>
      <div className="col-span-2 text-right">
        <div className="font-mono text-foreground">{fmtPct(item.lcActualLowToClosePct)}</div>
        <div className="text-[10px] text-muted-foreground">低→收</div>
      </div>
      <div className="col-span-2 text-right">
        <div className="font-mono text-foreground">{fmtPct(item.matchScore, 0)}</div>
        <div className="text-[10px] text-muted-foreground">匹配度</div>
      </div>
      <div className="col-span-2 text-right">
        <div className="font-mono text-foreground">
          {fmtPrice(item.actual.close)} / {fmtPrice(item.predicted.close)}
        </div>
        <div className="text-[10px] text-muted-foreground">实际 / 预测</div>
      </div>
    </div>
  );
};

export const TradingMonitorPanel: React.FC<TradingMonitorPanelProps> = ({
  onSelectStock,
  refreshInterval = 1000,
  className,
}) => {
  const { data, error, isLoading } = useSWR<TradingMonitorSnapshot>(
    'trading-monitor/snapshot',
    getTradingMonitorSnapshot,
    {
      refreshInterval,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 400,
    },
  );

  const summary = useMemo(() => {
    const counts = data?.counts ?? {};
    return [
      { key: 'deviation_warn', label: '普通偏差', value: counts.deviationWarn ?? 0, tone: 'text-amber-500' },
      { key: 'key_confirm', label: '关键确认', value: counts.keyConfirm ?? 0, tone: 'text-sky-500' },
      { key: 'strong_signal', label: '强信号', value: counts.strongSignal ?? 0, tone: 'text-danger' },
      { key: 'entry', label: '入场', value: counts.entry ?? 0, tone: 'text-success' },
      { key: 'exit', label: '抛售', value: counts.exit ?? 0, tone: 'text-danger' },
    ];
  }, [data?.counts]);

  return (
    <section
      className={cn(
        'rounded-xl border border-border/45 bg-background/25 p-3',
        className,
      )}
      data-testid="trading-monitor-panel"
    >
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Radar className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-semibold text-foreground">交易监控 · LC × OHLC</h3>
          <span
            className={cn(
              'rounded border px-1.5 py-0.5 text-[10px]',
              data?.enabled
                ? 'border-primary/40 bg-primary/10 text-primary'
                : 'border-border/50 bg-background/60 text-muted-foreground',
            )}
          >
            {data?.enabled ? (data.sessionActive ? '运行中' : '非交易时段') : '未启用'}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[10px] text-muted-foreground">
          <span>目标日 {data?.targetDate || '—'}</span>
          {data?.predictionStale ? <span className="text-amber-500">预测非当日</span> : null}
          <span>数据年龄 {fmtAge(data?.dataAgeMs)}</span>
          <span>轮询 {data?.intervalMs ?? refreshInterval}ms</span>
        </div>
      </header>

      {data?.error ? (
        <div className="mb-2 rounded border border-amber-500/30 bg-amber-500/5 px-2 py-1 text-[11px] text-amber-500">
          {data.error}
        </div>
      ) : null}

      {!data?.enabled ? (
        <div className="flex items-center gap-2 rounded-lg border border-border/40 bg-background/40 px-3 py-3 text-xs text-muted-foreground">
          <Info className="h-4 w-4 shrink-0" />
          <span>
            监控默认关闭。设置 <code className="rounded bg-hover/60 px-1">DSA_TRADING_MONITOR_ENABLED=true</code>{' '}
            并在交易时段重启服务后自动运行。
          </span>
        </div>
      ) : null}

      <div className="mb-2 grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-4">
        <div className="rounded-lg border border-border/40 bg-background/40 px-2 py-1.5">
          <div className="text-muted-foreground">全市场 / 有报价</div>
          <div className="font-mono text-sm text-foreground">
            {data?.universe ?? 0} / {data?.quoted ?? 0}
          </div>
        </div>
        <div className="rounded-lg border border-border/40 bg-background/40 px-2 py-1.5">
          <div className="text-muted-foreground">已评测</div>
          <div className="font-mono text-sm text-foreground">{data?.evaluated ?? 0}</div>
        </div>
        <div className="rounded-lg border border-border/40 bg-background/40 px-2 py-1.5">
          <div className="text-muted-foreground">平均匹配度</div>
          <div className="font-mono text-sm text-foreground">
            {fmtPct(data?.stats?.avgMatch, 0)}
          </div>
        </div>
        <div className="rounded-lg border border-border/40 bg-background/40 px-2 py-1.5">
          <div className="text-muted-foreground">LC 中位（低→收）</div>
          <div className="font-mono text-sm text-foreground">
            {fmtPct(data?.stats?.medianLcPct)}
          </div>
        </div>
      </div>

      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        {summary.map((item) => (
          <span
            key={item.key}
            className="rounded border border-border/40 bg-background/50 px-1.5 py-0.5 text-[10px]"
          >
            <span className="text-muted-foreground">{item.label}</span>
            <span className={cn('ml-1 font-mono font-semibold', item.tone)}>{item.value}</span>
          </span>
        ))}
      </div>

      {isLoading && !data ? (
        <div className="py-6 text-center text-xs text-muted-foreground">加载中…</div>
      ) : error ? (
        <div className="flex items-center gap-2 py-4 text-xs text-danger">
          <AlertTriangle className="h-4 w-4" />
          交易监控数据加载失败
        </div>
      ) : data?.signals?.length ? (
        <div className="space-y-1.5">
          {data.signals.map((item) => (
            <SignalRow key={item.stockCode} item={item} onSelectStock={onSelectStock} />
          ))}
        </div>
      ) : (
        <div className="flex items-center gap-2 py-4 text-xs text-muted-foreground">
          <Activity className="h-4 w-4" />
          {data?.enabled ? '当前没有达到阈值的标的' : '启用后展示 LC 与预测偏差信号'}
        </div>
      )}

      <footer className="mt-2 flex items-center justify-between gap-2 text-[10px] text-muted-foreground">
        <span className="flex items-center gap-1">
          <Zap className="h-3 w-3" />
          提醒已写入本地 JSONL，强信号走现有通知渠道
        </span>
        <span>更新 {data?.lastRunAt || '—'}</span>
      </footer>
    </section>
  );
};

export default TradingMonitorPanel;
