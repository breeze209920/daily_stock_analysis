import React, { useMemo } from 'react';
import useSWR from 'swr';
import { Activity, AlertTriangle, Info, Radar, Zap } from 'lucide-react';
import { cn } from '../../utils/cn';
import {
  getAccumMonitorSnapshot,
  type AccumMonitorLevel,
  type AccumMonitorSignal,
  type AccumMonitorSnapshot,
} from '../../api/accumulationMonitor';

const LEVEL_META: Record<
  AccumMonitorLevel,
  { label: string; badge: string; row: string }
> = {
  none: { label: '观察', badge: 'border-border/50 bg-background/60 text-muted-foreground', row: 'border-border/40 bg-background/20' },
  info: { label: '提示', badge: 'border-sky-500/40 bg-sky-500/10 text-sky-500', row: 'border-sky-500/30 bg-sky-500/5' },
  warning: { label: '关注', badge: 'border-amber-500/40 bg-amber-500/10 text-amber-500', row: 'border-amber-500/30 bg-amber-500/5' },
  critical: { label: '结构失效', badge: 'border-danger/50 bg-danger/15 text-danger', row: 'border-danger/45 bg-danger/10' },
};

const ACTION_LABEL: Record<string, string> = {
  zone_break: '跌破区间',
  zone_breakout: '上破区间',
  zone_touch: '回踩到位',
  zone_watch: '区间观察',
};

const SOURCE_LABEL: Record<string, string> = { holding: '持仓', pick: '选股', watch: '自选' };

const fmtPrice = (v?: number | null) =>
  typeof v === 'number' && Number.isFinite(v) ? v.toFixed(3) : '—';
const fmtAge = (ms?: number | null) => {
  if (typeof ms !== 'number' || !Number.isFinite(ms)) return '—';
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`;
};

const SignalRow: React.FC<{
  item: AccumMonitorSignal;
  onSelectStock?: (code: string, name?: string) => void;
}> = ({ item, onSelectStock }) => {
  const level = LEVEL_META[item.level] ?? LEVEL_META.none;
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
    >
      <div className="col-span-3 min-w-0">
        <div className="flex items-center gap-1 truncate">
          <span className="truncate font-medium text-foreground">{item.stockName || item.stockCode}</span>
          {item.watchSource ? (
            <span className="shrink-0 rounded border border-primary/30 bg-primary/10 px-1 text-caption text-primary">
              {SOURCE_LABEL[item.watchSource] || item.watchSource}
            </span>
          ) : null}
        </div>
        <div className="font-mono text-caption text-muted-foreground">{item.stockCode}</div>
      </div>
      <div className="col-span-2">
        <span className={cn('rounded border px-1.5 py-0.5 text-caption', level.badge)}>{level.label}</span>
        <div className="mt-1 text-caption text-muted-foreground">{ACTION_LABEL[item.action] || item.action}</div>
      </div>
      <div className="col-span-2 text-right">
        <div className="font-mono text-foreground">{fmtPrice(item.price)}</div>
        <div className="text-caption text-muted-foreground">现价</div>
      </div>
      <div className="col-span-3 text-right">
        <div className="font-mono text-foreground">
          {fmtPrice(item.zoneLow)} / {fmtPrice(item.zoneHigh)}
        </div>
        <div className="text-caption text-muted-foreground">吸筹区间</div>
      </div>
      <div className="col-span-2 text-right">
        <div className="font-mono text-foreground">{item.grade === 'strong' ? '强' : item.grade === 'medium' ? '中' : '弱'}</div>
        <div className="text-caption text-muted-foreground">强度</div>
      </div>
    </div>
  );
};

export const AccumMonitorPanel: React.FC<{
  onSelectStock?: (code: string, name?: string) => void;
  refreshInterval?: number;
  className?: string;
  /** 所在页签是否可见；切走后暂停 1s 轮询，避免隐藏面板持续打接口。 */
  active?: boolean;
}> = ({ onSelectStock, refreshInterval = 1000, className, active = true }) => {
  const { data, error, isLoading } = useSWR<AccumMonitorSnapshot>(
    'accum-monitor/snapshot',
    getAccumMonitorSnapshot,
    {
      refreshInterval,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 400,
      // SWR 2.x：paused 时既不定时 revalidate 也不因 focus 恢复，切回页签自动继续。
      isPaused: () => !active,
    },
  );

  const summary = useMemo(() => {
    const actions = data?.actions ?? {};
    return [
      { key: 'zone_break', label: '结构失效', value: actions.zone_break ?? 0, tone: 'text-danger' },
      { key: 'zone_breakout', label: '上破', value: actions.zone_breakout ?? 0, tone: 'text-sky-500' },
      { key: 'zone_touch', label: '回踩到位', value: actions.zone_touch ?? 0, tone: 'text-amber-500' },
    ];
  }, [data?.actions]);

  return (
    <section className={cn('rounded-xl border border-border/45 bg-background/25 p-3', className)} data-testid="accum-monitor-panel">
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Radar className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-semibold text-foreground">吸筹监控 · 秒级</h3>
          <span className={cn(
            'rounded border px-1.5 py-0.5 text-caption',
            data?.enabled
              ? (data.sessionActive ? 'border-primary/40 bg-primary/10 text-primary' : 'border-border/50 bg-background/60 text-muted-foreground')
              : 'border-border/50 bg-background/60 text-muted-foreground',
          )}>
            {data?.enabled ? (data.sessionActive ? '运行中' : '非交易时段') : '未启用'}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-caption text-muted-foreground">
          <span>模式 {data?.universeMode === 'focused' ? '关注池' : '全市场'}</span>
          <span>监控 {data?.universe ?? 0}</span>
          <span>分析 {data?.analyzed ?? 0}</span>
          <span>数据年龄 {fmtAge(data?.dataAgeMs)}</span>
        </div>
      </header>

      {!data?.enabled ? (
        <div className="mb-2 flex items-center gap-2 rounded-lg border border-border/40 bg-background/40 px-3 py-2 text-xs text-muted-foreground">
          <Info className="h-4 w-4 shrink-0" />
          <span>
            默认关闭。设置 <code className="rounded bg-hover/60 px-1">DSA_ACCUM_MONITOR_ENABLED=true</code>{' '}
            并重启服务后，交易时段自动秒级盯盘。
          </span>
        </div>
      ) : null}

      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        {summary.map((item) => (
          <span key={item.key} className="rounded border border-border/40 bg-background/50 px-1.5 py-0.5 text-caption">
            <span className="text-muted-foreground">{item.label}</span>
            <span className={cn('ml-1 font-mono font-semibold', item.tone)}>{item.value}</span>
          </span>
        ))}
      </div>

      {isLoading && !data ? (
        <div className="py-6 text-center text-xs text-muted-foreground">加载中…</div>
      ) : error ? (
        <div className="flex items-center gap-2 py-4 text-xs text-danger"><AlertTriangle className="h-4 w-4" />吸筹监控数据加载失败</div>
      ) : data?.signals?.length ? (
        <div className="space-y-1.5">
          {data.signals.map((item) => (
            <SignalRow key={item.stockCode} item={item} onSelectStock={onSelectStock} />
          ))}
        </div>
      ) : (
        <div className="flex items-center gap-2 py-4 text-xs text-muted-foreground">
          <Activity className="h-4 w-4" />
          {data?.enabled ? '当前没有达到提醒门槛的吸筹动作' : '启用后展示吸筹区间动作信号'}
        </div>
      )}

      <footer className="mt-2 flex items-center justify-between gap-2 text-caption text-muted-foreground">
        <span className="flex items-center gap-1">
          <Zap className="h-3 w-3" />
          强动作走统一提醒渠道 · 与交易监控共用关注池
        </span>
        <span>更新 {data?.lastRunAt || '—'}</span>
      </footer>
    </section>
  );
};

export default AccumMonitorPanel;
