import { formatFixedPrice, formatSignedPercentFixed } from '../../utils/format';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { CalendarRange, Loader2, RefreshCw } from 'lucide-react';

import { dashboardApi, type WeeklyReport } from '../../api/dashboard';
import { normalizeOhlcBars, summarizeOhlc } from '../../types/ohlc';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

/** 周报自动刷新周期：15 分钟（与后端本地快照 TTL 对齐，命中缓存时开销很小）。 */
const AUTO_REFRESH_MS = 15 * 60 * 1000;


const trendLabel: Record<string, string> = {
  up: '上行',
  down: '下行',
  flat: '震荡',
};

export interface DashboardWeeklyReportPanelProps {
  code: string;
  enabled?: boolean;
  onActivity?: (title: string, detail: string) => void;
}

/**
 * 个股周报面板。
 *
 * 数据口径：后端 `GET /dashboard/weekly/{code}` 返回标准化周线 OHLC + 指标，
 * 前端统一经 `normalizeOhlcBars` 收敛后再渲染，保证与 K 线 / 爬虫共用同一份结构。
 * 刷新策略：进入可视区加载一次，之后每 15 分钟自动刷新；手动刷新走 `refresh=true`
 * 让后端跳过本地快照重新取数。
 */
export const DashboardWeeklyReportPanel: React.FC<DashboardWeeklyReportPanelProps> = ({
  code,
  enabled = true,
  onActivity,
}) => {
  const [report, setReport] = useState<WeeklyReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const disposedRef = useRef(false);
  /** 回调放 ref：父组件每次渲染都传新函数，不能让它触发重新取数。 */
  const activityRef = useRef(onActivity);
  useEffect(() => {
    activityRef.current = onActivity;
  });

  const load = useCallback(async (force: boolean) => {
    if (!enabled || !code) return;
    if (force) setRefreshing(true); else setLoading(true);
    try {
      const data = await dashboardApi.getWeeklyReport(code, force);
      if (disposedRef.current) return;
      setReport(data);
      setError(null);
      if (force) {
        activityRef.current?.('周报已刷新', `${data.code} · ${data.available ? `${data.bars?.length ?? 0} 周` : '数据不足'}`);
      }
    } catch (err) {
      if (disposedRef.current) return;
      setError(err instanceof Error ? err.message : '周报加载失败');
    } finally {
      if (!disposedRef.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [code, enabled]);

  useEffect(() => {
    disposedRef.current = false;
    setReport(null);
    setError(null);
    void load(false);
    return () => {
      disposedRef.current = true;
    };
  }, [load]);

  useEffect(() => {
    if (!enabled) return undefined;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load(false);
    }, AUTO_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [enabled, load]);

  const bars = useMemo(() => normalizeOhlcBars(report?.bars), [report]);
  const latest = useMemo(() => summarizeOhlc(bars), [bars]);
  const metrics = report?.metrics;
  const weeks = bars.slice(-8).reverse();

  return (
    <section
      data-testid="dashboard-weekly-report"
      className="flex min-w-0 flex-col rounded-xl border border-border/45 bg-background/25 p-3"
    >
      <header className="mb-2 flex flex-wrap items-center gap-2">
        <CalendarRange className="h-4 w-4 text-sky-500" />
        <h3 className="text-sm font-semibold text-foreground">{uiText('auto.components.620')}</h3>
        <span className="rounded border border-border/50 px-1.5 py-px font-mono text-caption text-muted-foreground">
          {report?.code || code}
        </span>
        {report?.available ? (
          <span className="rounded border border-emerald-500/25 bg-emerald-500/10 px-1.5 py-px text-caption text-emerald-500">
            {report.cacheHit ? uiText('auto.components.621') : uiText('auto.components.622')}
          </span>
        ) : null}
        <button
          type="button"
          data-testid="dashboard-weekly-refresh"
          onClick={() => void load(true)}
          disabled={!enabled || refreshing || loading}
          className="ml-auto inline-flex items-center gap-1 rounded-md border border-border/50 px-2 py-1 text-caption text-muted-foreground transition hover:border-sky-400/50 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
        >
          {refreshing ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
          {uiText('auto.components.623')}
        </button>
      </header>

      {!enabled ? (
        <p className="text-xs text-muted-foreground">{uiText('auto.components.624')}</p>
      ) : error ? (
        <p className="text-xs text-amber-500">{error}</p>
      ) : !report && loading ? (
        <p className="text-xs text-muted-foreground">{uiText('auto.components.625')}</p>
      ) : !report?.available ? (
        <p className="text-xs text-muted-foreground">{report?.reason || uiText('auto.components.626')}</p>
      ) : (
        <>
          <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span className="text-base font-bold text-foreground">{report.name || report.code}</span>
            {latest ? (
              <span className="font-mono text-labelToken text-foreground/80">
                O {formatFixedPrice(latest.open)} H {formatFixedPrice(latest.high)} L {formatFixedPrice(latest.low)} C {formatFixedPrice(latest.close)}
              </span>
            ) : null}
            <span
              className={cn(
                'font-mono text-labelToken',
                (metrics?.weekChangePct ?? 0) >= 0 ? 'text-rose-500' : 'text-emerald-500',
              )}
            >
              {formatSignedPercentFixed(metrics?.weekChangePct)}
            </span>
          </div>

          <div className="mb-2 grid grid-cols-2 gap-x-3 gap-y-1 text-caption text-muted-foreground sm:grid-cols-4">
            <span>{uiText('auto.components.627')} <b className="text-foreground/80">{trendLabel[metrics?.trend || 'flat']}</b></span>
            <span>MA12 <b className="text-foreground/80">{formatFixedPrice(metrics?.ma12)}</b></span>
            <span>{uiText('auto.components.628')} <b className="text-foreground/80">{formatSignedPercentFixed(metrics?.returns?.w4Pct)}</b></span>
            <span>{uiText('auto.components.629')} <b className="text-foreground/80">{formatSignedPercentFixed(metrics?.returns?.w12Pct)}</b></span>
            <span>{uiText('auto.components.630')} <b className="text-foreground/80">{formatSignedPercentFixed(metrics?.returns?.w26Pct)}</b></span>
            <span>{uiText('auto.components.631')} <b className="text-foreground/80">{formatFixedPrice(metrics?.support)}</b></span>
            <span>{uiText('auto.components.632')} <b className="text-foreground/80">{formatFixedPrice(metrics?.resistance)}</b></span>
            <span>{uiText('auto.components.136')} <b className="text-foreground/80">{formatFixedPrice(metrics?.volumeRatio)}</b></span>
            <span>
              {uiText('auto.components.633')} <b className="text-foreground/80">{formatSignedPercentFixed(metrics?.yearPositionPct)}</b>
            </span>
            <span>
              MACD <b className="text-foreground/80">
                {metrics?.macd?.bullish ? uiText('auto.components.634') : metrics?.macd?.bearish ? uiText('auto.components.635') : uiText('auto.components.636')}
              </b>
            </span>
            <span>{uiText('auto.components.637')} <b className="text-foreground/80">{metrics?.streak ?? 0}</b></span>
            <span>{uiText('auto.components.20')} <b className="text-foreground/80">{report.source || '--'}</b></span>
          </div>

          <div className="overflow-x-auto rounded-lg border border-border/40">
            <table className="w-full table-min-w-sm text-caption">
              <thead className="bg-background/40 text-muted-foreground">
                <tr>
                  <th className="px-2 py-1 text-left font-medium">{uiText('auto.components.638')}</th>
                  <th className="px-2 py-1 text-right font-medium">O</th>
                  <th className="px-2 py-1 text-right font-medium">H</th>
                  <th className="px-2 py-1 text-right font-medium">L</th>
                  <th className="px-2 py-1 text-right font-medium">C</th>
                  <th className="px-2 py-1 text-right font-medium">{uiText('auto.components.639')}</th>
                </tr>
              </thead>
              <tbody className="font-mono">
                {weeks.map((bar) => (
                  <tr key={bar.date} className="border-t border-border/25 text-foreground/80">
                    <td className="px-2 py-0.5 text-left">{bar.date}</td>
                    <td className="px-2 py-0.5 text-right">{formatFixedPrice(bar.open)}</td>
                    <td className="px-2 py-0.5 text-right">{formatFixedPrice(bar.high)}</td>
                    <td className="px-2 py-0.5 text-right">{formatFixedPrice(bar.low)}</td>
                    <td className="px-2 py-0.5 text-right">{formatFixedPrice(bar.close)}</td>
                    <td
                      className={cn(
                        'px-2 py-0.5 text-right',
                        (bar.close >= bar.open) ? 'text-rose-500' : 'text-emerald-500',
                      )}
                    >
                      {formatSignedPercentFixed(((bar.close / (bar.open || 1)) - 1) * 100)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="mt-1.5 text-microToken text-muted-foreground">
            {uiText('auto.components.304')} {report.generatedAt?.slice(0, 19).replace('T', ' ') || '--'} {uiText('auto.components.640')} {bars.length} {uiText('auto.components.641')}
          </p>
        </>
      )}
      {loading && report ? (
        <span className="mt-1 inline-flex items-center gap-1 text-microToken text-muted-foreground">
          <Loader2 className="h-2.5 w-2.5 animate-spin" /> {uiText('auto.components.614')}
        </span>
      ) : null}
    </section>
  );
};
