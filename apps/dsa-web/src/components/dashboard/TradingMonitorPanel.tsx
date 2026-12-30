import React, { useMemo, useRef, useState } from 'react';
import useSWR from 'swr';
import { Activity, AlertTriangle, Info, Radar, RefreshCw, Zap } from 'lucide-react';
import { cn } from '../../utils/cn';
import { MONITOR_CALIBER_TIP } from '../../utils/monitorCaliber';
import {
  getAllStrongSignals,
  getTradingMonitorSnapshot,
  type AllStrongSignalsSnapshot,
  type TradingMonitorLevel,
  type TradingMonitorSignal,
  type TradingMonitorSnapshot,
} from '../../api/tradingMonitor';

const SOURCE_LABEL: Record<string, string> = {
  holding: '持仓',
  pick: '选股',
  watch: '自选',
};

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

type ScopeMode = 'focus' | 'all';
/** 全量过载时可选的强信号展示上限；0=全部。 */
type StrongLimit = 0 | 5 | 10;
const STRONG_LIMIT_OPTIONS: StrongLimit[] = [5, 10, 0];
const STRONG_LIMIT_LABEL: Record<StrongLimit, string> = {
  0: '全部',
  5: 'TOP5',
  10: 'TOP10',
};
/** 命中强信号超过该数量才显示限流开关，避免少量结果时的无效噪音。 */
const STRONG_LIMIT_THRESHOLD = 10;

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
        <div className="flex items-center gap-1 truncate">
          <span className="truncate font-medium text-foreground">
            {item.stockName || item.stockCode}
          </span>
          {item.watchSource ? (
            <span className="shrink-0 rounded border border-primary/30 bg-primary/10 px-1 text-caption text-primary">
              {SOURCE_LABEL[item.watchSource] || item.watchSource}
            </span>
          ) : null}
        </div>
        <div className="font-mono text-caption text-muted-foreground">{item.stockCode}</div>
      </div>
      <div className="col-span-3">
        <span className={cn('rounded border px-1.5 py-0.5 text-caption', level.badge)}>
          {level.label}
        </span>
        <div className={cn('mt-1 text-caption', action.className)}>{action.label}</div>
      </div>
      <div className="col-span-2 text-right">
        <div className="font-mono text-foreground">{fmtPct(item.lcActualLowToClosePct)}</div>
        <div className="text-caption text-muted-foreground">低→收</div>
      </div>
      <div className="col-span-2 text-right">
        <div className="font-mono text-foreground">{fmtPct(item.matchScore, 0)}</div>
        <div className="text-caption text-muted-foreground">匹配度</div>
      </div>
      <div className="col-span-2 text-right">
        <div className="font-mono text-foreground">
          {fmtPrice(item.actual.close)} / {fmtPrice(item.predicted.close)}
        </div>
        <div className="text-caption text-muted-foreground">实际 / 预测</div>
      </div>
    </div>
  );
};

export const TradingMonitorPanel: React.FC<TradingMonitorPanelProps> = ({
  onSelectStock,
  refreshInterval = 1000,
  className,
}) => {
  // 默认关注池；全量所有个股为显式切换后的只读视图，两者互不覆盖。
  const [scope, setScope] = useState<ScopeMode>('focus');
  const [strongLimit, setStrongLimit] = useState<StrongLimit>(10);
  const [allRefreshKey, setAllRefreshKey] = useState(0);
  // 强制重扫是一次性动作：只让「新 key 的那一轮」跳过 TTL 缓存。
  // 不能用 `allRefreshKey > 0` 长期判定 refresh——那会让后续每秒轮询都带
  // refresh=true，绕过 15s 缓存反复全市场重扫，可能打爆行情接口/触发限流。
  // 用「已刷新过的 key」做比较而非消费式标志：幂等，React StrictMode 下
  // fetcher 被重复调用也不会把 refresh 标志提前消耗掉。
  const lastRefreshedKeyRef = useRef(0);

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

  // 全市场强信号：仅 all 模式挂载轮询，强制刷新走独立 key（后端带短 TTL 缓存）。
  const {
    data: allData,
    error: allError,
    isLoading: allLoading,
  } = useSWR<AllStrongSignalsSnapshot>(
    scope === 'all' ? `trading-monitor/all-strong:${allRefreshKey}` : null,
    () => {
      // 只有 allRefreshKey 比「上次已刷新的 key」更新时才强制跳过缓存；
      // 同一 key 的后续轮询（含 StrictMode 重复调用）一律 refresh=false，走 TTL 缓存。
      const force = allRefreshKey > lastRefreshedKeyRef.current;
      if (force) lastRefreshedKeyRef.current = allRefreshKey;
      return getAllStrongSignals(undefined, force);
    },
    {
      refreshInterval: scope === 'all' ? refreshInterval : 0,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 400,
    },
  );

  // 全量视图的强信号：数量开关只在展示侧截断，缓存命中时不再重扫全市场。
  const allSignals = useMemo(() => {
    const rows = allData?.signals ?? [];
    return strongLimit === 0 ? rows : rows.slice(0, strongLimit);
  }, [allData?.signals, strongLimit]);

  const isAll = scope === 'all';
  const viewError = isAll ? allError : error;
  const viewLoading = isAll ? allLoading : isLoading;
  const viewEnabled = isAll ? (allData?.enabled ?? data?.enabled) : data?.enabled;

  // 是否处于实时交易会话：这是「能否展示强信号评测结果」的唯一真值。
  // 后端旧版本/缓存快照可能不带 sessionActive，不能依赖它；以前端算出的
  // liveSession 为准（缺失时回退 false，fail-closed：宁可不展示，也不把
  // 上一交易日收盘价评测出的信号当实时结果）。
  const liveSession = isAll
    ? (allData?.sessionActive ?? data?.sessionActive ?? false)
    : (data?.sessionActive ?? false);

  // 非交易时段无实时现价，任何强信号都是旧收盘价评测的产物，一律不展示。
  const rows = liveSession
    ? isAll
      ? allSignals
      : data?.signals ?? []
    : [];

  // 顶部概览：关注池用 counts，全量视图强信号只保留强信号维度。
  const summary = useMemo(() => {
    if (isAll) {
      const total = liveSession ? (allData?.strongTotal ?? 0) : 0;
      return [
        { key: 'strong_signal', label: '强信号', value: total, tone: 'text-danger' },
        {
          key: 'shown',
          label: strongLimit === 0 ? '全部展示' : `展示 TOP${strongLimit}`,
          value: liveSession ? allSignals.length : 0,
          tone: 'text-foreground',
        },
      ];
    }
    const counts = data?.counts ?? {};
    return [
      { key: 'deviation_warn', label: '普通偏差', value: counts.deviationWarn ?? 0, tone: 'text-amber-500' },
      { key: 'key_confirm', label: '关键确认', value: counts.keyConfirm ?? 0, tone: 'text-sky-500' },
      { key: 'strong_signal', label: '强信号', value: counts.strongSignal ?? 0, tone: 'text-danger' },
      { key: 'entry', label: '入场', value: counts.entry ?? 0, tone: 'text-success' },
      { key: 'exit', label: '抛售', value: counts.exit ?? 0, tone: 'text-danger' },
    ];
  }, [isAll, allData?.strongTotal, strongLimit, allSignals.length, liveSession, data?.counts]);

  // 概览卡：两种模式字段不同，统一成数组后用同一套紧凑布局渲染。
  // 非交易时段全量维度一律置为「—」，不展示旧收盘价评测出的统计。
  const statsCards = useMemo(() => {
    if (isAll) {
      if (!liveSession) {
        return [
          { label: '全市场 / 有报价', value: '—' },
          { label: '已评测', value: '—' },
          { label: '强信号', value: '—' },
          { label: '数据年龄', value: '—' },
        ];
      }
      return [
        { label: '全市场 / 有报价', value: `${allData?.universe ?? 0} / ${allData?.quoted ?? 0}` },
        { label: '已评测', value: String(allData?.evaluated ?? 0) },
        { label: '强信号', value: String(allData?.strongTotal ?? 0) },
        { label: '数据年龄', value: fmtAge(allData?.dataAgeMs) },
      ];
    }
    return [
      {
        label: data?.watchUniverse?.mode === 'focused' ? '关注池 / 有报价' : '全市场 / 有报价',
        value: `${data?.universe ?? 0} / ${data?.quoted ?? 0}`,
      },
      { label: '已评测', value: String(data?.evaluated ?? 0) },
      { label: '平均匹配度', value: fmtPct(data?.stats?.avgMatch, 0) },
      { label: 'LC 中位（低→收）', value: fmtPct(data?.stats?.medianLcPct) },
    ];
  }, [isAll, allData, data, liveSession]);

  return (
    <section
      className={cn(
        'rounded-xl border border-border/45 bg-background/25 p-3',
        className,
      )}
      data-testid="trading-monitor-panel"
    >
      <header className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Radar className="h-4 w-4 text-primary" />
          <h3 className="text-sm font-semibold text-foreground">交易监控 · LC × OHLC</h3>
          <span
            className={cn(
              'rounded border px-1.5 py-0.5 text-caption',
              viewEnabled
                ? 'border-primary/40 bg-primary/10 text-primary'
                : 'border-border/50 bg-background/60 text-muted-foreground',
            )}
          >
            {viewEnabled ? (liveSession ? (isAll ? '全量扫描' : '运行中') : '非交易时段') : '未启用'}
          </span>
          <div
            className="flex items-center rounded-md border border-border/50 bg-background/50 p-0.5"
            role="group"
            aria-label="交易监控范围"
            data-testid="tm-scope-switch"
          >
            <button
              type="button"
              onClick={() => setScope('focus')}
              aria-pressed={!isAll}
              className={cn(
                'rounded px-2 py-0.5 text-caption transition-colors',
                !isAll
                  ? 'bg-primary/15 text-primary'
                  : 'text-muted-foreground hover:text-foreground',
              )}
              data-testid="tm-scope-focus"
            >
              关注池
            </button>
            <button
              type="button"
              onClick={() => setScope('all')}
              aria-pressed={isAll}
              className={cn(
                'rounded px-2 py-0.5 text-caption transition-colors',
                isAll
                  ? 'bg-danger/15 text-danger'
                  : 'text-muted-foreground hover:text-foreground',
              )}
              data-testid="tm-scope-all"
            >
              全量所有个股
            </button>
          </div>
          {isAll ? (
            <button
              type="button"
              onClick={() => setAllRefreshKey((key) => key + 1)}
              title="强制重扫全市场（跳过短 TTL 缓存，仅本次）"
              className="inline-flex items-center gap-1 rounded border border-border/50 px-1.5 py-0.5 text-caption text-muted-foreground transition-colors hover:text-foreground"
              data-testid="tm-all-refresh"
            >
              <RefreshCw className="h-3 w-3" />
              重扫
            </button>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-caption text-muted-foreground">
          <span>目标日 {(isAll ? allData?.targetDate : data?.targetDate) || '—'}</span>
          {(isAll ? allData?.predictionStale : data?.predictionStale) ? (
            <span className="text-amber-500">预测非当日</span>
          ) : null}
          <span>数据年龄 {fmtAge(isAll ? allData?.dataAgeMs : data?.dataAgeMs)}</span>
          <span>轮询 {(isAll ? allData?.intervalMs : data?.intervalMs) ?? refreshInterval}ms</span>
          {isAll && allData?.cacheHit ? <span className="text-muted-foreground">缓存命中</span> : null}
          <span
            className="cursor-help underline decoration-dotted underline-offset-2"
            data-tooltip={`${MONITOR_CALIBER_TIP.lc} ${MONITOR_CALIBER_TIP.touch} ${MONITOR_CALIBER_TIP.align}`}
          >
            口径说明
          </span>
        </div>
      </header>

      {(isAll ? allData?.error : data?.error) ? (
        <div className="mb-2 rounded border border-amber-500/30 bg-amber-500/5 px-2 py-1 text-labelToken text-amber-500">
          {(isAll ? allData?.error : data?.error) || '数据异常'}
        </div>
      ) : null}

      {!viewEnabled ? (
        <div className="flex items-center gap-2 rounded-lg border border-border/40 bg-background/40 px-3 py-3 text-xs text-muted-foreground">
          <Info className="h-4 w-4 shrink-0" />
          <span>
            监控默认关闭。设置 <code className="rounded bg-hover/60 px-1">DSA_TRADING_MONITOR_ENABLED=true</code>{' '}
            并在交易时段重启服务后自动运行。
          </span>
        </div>
      ) : null}

      {!isAll && data?.watchUniverse?.mode === 'focused' ? (
        <div className="mb-2 flex flex-wrap items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/5 px-2 py-1.5 text-caption">
          <span className="font-semibold text-primary">关注池已聚焦</span>
          <span className="text-muted-foreground">持仓 {data.watchUniverse.counts?.holding ?? 0}</span>
          <span className="text-muted-foreground">· 选股 {data.watchUniverse.counts?.pick ?? 0}</span>
          <span className="text-muted-foreground">· 自选 {data.watchUniverse.counts?.watch ?? 0}</span>
          <span className="text-muted-foreground">
            · 共 {data.watchUniverse.counts?.total ?? 0} 只（全市场 {data.universeTotal ?? data.universe ?? 0}）
          </span>
          {data.watchUniverse.errors?.length ? (
            <span className="text-amber-500" data-tooltip={data.watchUniverse.errors.join('；')}>
              · 部分来源不可用
            </span>
          ) : null}
        </div>
      ) : null}

      {isAll && !liveSession ? (
        <div
          className="mb-2 flex items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/5 px-2 py-1.5 text-caption text-amber-500"
          data-testid="tm-non-trading-banner"
        >
          <Info className="h-3.5 w-3.5 shrink-0" />
          <span data-testid="tm-non-trading-note">
            {allData?.note || '非交易时段无实时现价，已跳过强信号评测；行情价仅为上一交易日收盘'}
          </span>
        </div>
      ) : isAll && liveSession ? (
        <div className="mb-2 flex flex-wrap items-center gap-1.5 rounded-lg border border-danger/30 bg-danger/5 px-2 py-1.5 text-caption">
          <span className="font-semibold text-danger">全量已扫描</span>
          <span className="text-muted-foreground">
            全市场 {allData?.universeTotal ?? allData?.universe ?? 0} 只 · 命中强信号{' '}
            <span className="font-mono text-danger">{allData?.strongTotal ?? 0}</span> 只
          </span>
          {allData?.snapshotAt ? (
            <span className="text-muted-foreground">· 快照 {allData.snapshotAt}</span>
          ) : null}
        </div>
      ) : null}

      <div className="mb-2 grid grid-cols-2 gap-2 text-labelToken sm:grid-cols-4">
        {statsCards.map((card) => (
          <div
            key={card.label}
            className="rounded-lg border border-border/40 bg-background/40 px-2 py-1.5"
          >
            <div className="text-muted-foreground">{card.label}</div>
            <div className="font-mono text-sm text-foreground">{card.value}</div>
          </div>
        ))}
      </div>

      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        {summary.map((item) => (
          <span
            key={item.key}
            className="rounded border border-border/40 bg-background/50 px-1.5 py-0.5 text-caption"
          >
            <span className="text-muted-foreground">{item.label}</span>
            <span className={cn('ml-1 font-mono font-semibold', item.tone)}>{item.value}</span>
          </span>
        ))}
      </div>

      {isAll && liveSession && (allData?.strongTotal ?? 0) > STRONG_LIMIT_THRESHOLD ? (
        <div className="mb-2 flex flex-wrap items-center gap-1.5 rounded-lg border border-border/40 bg-background/40 px-2 py-1.5 text-caption">
          <span className="text-muted-foreground">命中较多，限制展示</span>
          <div
            className="flex items-center rounded-md border border-border/50 bg-background/50 p-0.5"
            role="group"
            aria-label="强信号展示数量"
            data-testid="tm-strong-limit-switch"
          >
            {STRONG_LIMIT_OPTIONS.map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => setStrongLimit(option)}
                aria-pressed={strongLimit === option}
                className={cn(
                  'rounded px-1.5 py-0.5 transition-colors',
                  strongLimit === option
                    ? 'bg-primary/15 text-primary'
                    : 'text-muted-foreground hover:text-foreground',
                )}
                data-testid={`tm-strong-limit-${option}`}
              >
                {STRONG_LIMIT_LABEL[option]}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {viewLoading && !(isAll ? allData : data) ? (
        <div className="py-6 text-center text-xs text-muted-foreground">加载中…</div>
      ) : viewError ? (
        <div className="flex items-center gap-2 py-4 text-xs text-danger">
          <AlertTriangle className="h-4 w-4" />
          {isAll ? '全市场强信号加载失败，请点「重扫」重试' : '交易监控数据加载失败'}
        </div>
      ) : rows.length ? (
        <div className="space-y-1.5">
          {rows.map((item) => (
            <SignalRow key={item.stockCode} item={item} onSelectStock={onSelectStock} />
          ))}
        </div>
      ) : (
        <div className="flex items-center gap-2 py-4 text-xs text-muted-foreground">
          <Activity className="h-4 w-4" />
          {isAll
            ? allLoading
              ? '正在扫描全市场强交易信号…'
              : !liveSession
                ? '非交易时段不生成实时强信号'
                : '全市场当前无强交易信号'
            : !liveSession
              ? '非交易时段不生成实时信号'
              : viewEnabled
                ? '当前没有达到阈值的标的'
                : '启用后展示 LC 与预测偏差信号'}
        </div>
      )}

      <footer className="mt-2 flex items-center justify-between gap-2 text-caption text-muted-foreground">
        <span className="flex items-center gap-1">
          <Zap className="h-3 w-3" />
          {isAll
            ? '全量强信号为只读快照，不写留痕、不触发通知'
            : '提醒已写入本地 JSONL，强信号走现有通知渠道'}
        </span>
        <span>更新 {(isAll ? allData?.lastRunAt : data?.lastRunAt) || '—'}</span>
      </footer>
    </section>
  );
};

export default TradingMonitorPanel;
