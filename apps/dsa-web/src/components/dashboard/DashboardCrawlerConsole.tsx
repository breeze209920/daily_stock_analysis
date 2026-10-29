import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Bug, Loader2, Play, RefreshCw } from 'lucide-react';

import { crawlerApi, type CrawlerStatus } from '../../api/crawler';
import { useCrawlerStore } from '../../stores/crawlerStore';
import { normalizeOhlcBars, summarizeOhlc } from '../../types/ohlc';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

const price = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : value.toFixed(2)
);

const timeOf = (value?: string | null): string => {
  if (!value) return '--';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return '--';
  return parsed.toLocaleTimeString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
};

const STATUS_REFRESH_MS = 60_000;

export interface DashboardCrawlerConsoleProps {
  code: string;
  enabled?: boolean;
  onActivity?: (title: string, detail: string) => void;
}

/**
 * 蜘蛛爬虫统一调度台（大屏侧）。
 *
 * 与 `CrawlerSpiderPanel`（爬取过程可视化）互补：这里只做「调度 / 状态 / 回流结果」
 * 的统一入口，复用既有 `crawlerApi` 与 `crawlerStore`，不新建采集实现。
 * - 调度：`POST /crawler/run` 显式触发一次采集（force=true）；
 * - 回流：结果写入 `crawlerStore.dataByCode`，WS 侧 `crawler_ohlc` 也会同源写入；
 * - 展示：统一按 OHLC 契约展示最新一根（`normalizeOhlcBars` + `summarizeOhlc`）。
 */
export const DashboardCrawlerConsole: React.FC<DashboardCrawlerConsoleProps> = ({
  code,
  enabled = true,
  onActivity,
}) => {
  const storeEnabled = useCrawlerStore((state) => state.enabled);
  const payload = useCrawlerStore((state) => (code ? state.dataByCode[code] : undefined));
  const phase = useCrawlerStore((state) => (code ? state.stateByCode[code]?.phase : undefined));
  const stateError = useCrawlerStore((state) => (code ? state.stateByCode[code]?.error : undefined));
  const setData = useCrawlerStore((state) => state.setData);
  const setPhase = useCrawlerStore((state) => state.setPhase);
  /** 回调放 ref：父组件每次渲染都传新函数，不能让它触发重新取数。 */
  const activityRef = useRef(onActivity);
  useEffect(() => {
    activityRef.current = onActivity;
  });

  const [status, setStatus] = useState<CrawlerStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadStatus = useCallback(async () => {
    setLoading(true);
    try {
      const data = await crawlerApi.getStatus();
      setStatus(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : '爬虫状态读取失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadStatus();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void loadStatus();
    }, STATUS_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [loadStatus]);

  const runCrawl = useCallback(async () => {
    if (!code) return;
    setRunning(true);
    setError(null);
    setPhase(code, 'running');
    try {
      const data = await crawlerApi.run(code, true);
      setData(code, data);
      setPhase(code, 'ready');
      activityRef.current?.('蜘蛛已回流', `${code} · ${data.bars.length} 根 OHLC · ${data.checksum.slice(0, 10)}`);
    } catch (err) {
      const message = err instanceof Error ? err.message : '采集失败';
      setPhase(code, 'error', message);
      setError(message);
      activityRef.current?.('蜘蛛采集失败', `${code} · ${message}`);
    } finally {
      setRunning(false);
    }
  }, [code, setData, setPhase]);

  const bars = useMemo(() => normalizeOhlcBars(payload?.bars), [payload]);
  const latest = useMemo(() => summarizeOhlc(bars), [bars]);
  const active = (phase === 'queued' || phase === 'running') || running;
  const totalEnabled = enabled && storeEnabled && (status?.enabled ?? true);

  return (
    <section
      data-testid="dashboard-crawler-console"
      className="flex min-w-0 flex-col rounded-xl border border-border/45 bg-background/25 p-3"
    >
      <header className="mb-2 flex flex-wrap items-center gap-2">
        <Bug className="h-4 w-4 text-cyan-500" />
        <h3 className="text-sm font-semibold text-foreground">{uiText('auto.components.559')}</h3>
        <span
          className={cn(
            'rounded px-1.5 py-px text-[10px]',
            totalEnabled
              ? 'border border-emerald-500/25 bg-emerald-500/10 text-emerald-500'
              : 'border border-border/50 text-muted-foreground',
          )}
        >
          {totalEnabled ? uiText('auto.components.560') : uiText('auto.components.561')}
        </span>
        <button
          type="button"
          data-testid="dashboard-crawler-refresh"
          onClick={() => void loadStatus()}
          disabled={loading}
          className="ml-auto inline-flex items-center gap-1 rounded-md border border-border/50 px-2 py-1 text-[10px] text-muted-foreground transition hover:border-cyan-400/50 hover:text-foreground disabled:opacity-40"
        >
          {loading ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
          {uiText('auto.components.15')}
        </button>
        <button
          type="button"
          data-testid="dashboard-crawler-run"
          onClick={() => void runCrawl()}
          disabled={!totalEnabled || running || !code}
          className="inline-flex items-center gap-1 rounded-md border border-cyan-500/30 bg-cyan-500/10 px-2 py-1 text-[10px] text-cyan-600 transition hover:border-cyan-400/60 disabled:cursor-not-allowed disabled:opacity-40 dark:text-cyan-300"
        >
          {running ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}
          {uiText('auto.components.562')}
        </button>
      </header>

      {!totalEnabled ? (
        <p className="text-xs text-muted-foreground">
          {uiText('auto.components.563')}
        </p>
      ) : (
        <>
          <div className="mb-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[10px] text-muted-foreground sm:grid-cols-3">
            <span>{uiText('auto.components.426')} <b className="text-foreground/80">{status?.engine || '--'}</b></span>
            <span>{uiText('auto.components.564')} <b className="text-foreground/80">{status?.runtimeMode || '--'}</b></span>
            <span>{uiText('auto.components.565')} <b className="text-foreground/80">{status?.cacheEntries ?? '--'} {uiText('auto.components.566')}</b></span>
            <span>TTL <b className="text-foreground/80">{status?.cacheTtlSeconds ?? '--'}s</b></span>
            <span>{uiText('auto.components.567')} <b className="text-foreground/80">{status?.browserPathConfigured ? uiText('auto.components.568') : uiText('auto.components.569')}</b></span>
            <span>{uiText('auto.components.570')} <b className="text-foreground/80">{status?.lastRuns?.length ?? 0}</b></span>
          </div>

          <div className="mb-2 flex flex-wrap items-center gap-2 text-[10px]">
            <span className="rounded border border-border/50 px-1.5 py-px font-mono text-muted-foreground">
              {code || '--'}
            </span>
            {latest ? (
              <span className="font-mono text-foreground/80">
                O {price(latest.open)} H {price(latest.high)} L {price(latest.low)} C {price(latest.close)}
              </span>
            ) : (
              <span className="text-muted-foreground">
                {active ? uiText('auto.components.571') : phase === 'error' ? uiText('auto.components.572') : uiText('auto.components.573')}
              </span>
            )}
            {payload ? (
              <>
                <span className="text-muted-foreground">{bars.length} {uiText('auto.components.574')}</span>
                <span className="text-muted-foreground">{timeOf(payload.fetchedAt)}</span>
                <span className="rounded border border-emerald-500/25 bg-emerald-500/10 px-1.5 py-px text-emerald-500">
                  {uiText('auto.components.575')} {payload.dataQuality.ok ? uiText('auto.components.576') : uiText('auto.components.577')}
                </span>
                <span className="ml-auto font-mono opacity-60">#{payload.checksum.slice(0, 10)}</span>
              </>
            ) : null}
          </div>

          {stateError || error ? (
            <p className="truncate text-[10px] text-amber-500">{stateError || error}</p>
          ) : (
            <p className="text-[9px] text-muted-foreground">
              {uiText('auto.components.578')}
            </p>
          )}
        </>
      )}
    </section>
  );
};
