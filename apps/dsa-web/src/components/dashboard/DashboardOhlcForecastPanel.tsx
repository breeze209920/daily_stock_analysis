import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Crosshair, Loader2, RefreshCw, ShieldCheck, TriangleAlert } from 'lucide-react';

import { dashboardApi, type OhlcForecast } from '../../api/dashboard';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

const price = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : value.toFixed(2)
);

const pct = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
);

/** 自动刷新周期：预测是 30s 短缓存 + 纯计算，盘中 5 分钟足够。 */
const AUTO_REFRESH_MS = 5 * 60 * 1000;

export interface DashboardOhlcForecastPanelProps {
  code: string;
  enabled?: boolean;
  onActivity?: (title: string, detail: string) => void;
}

/**
 * 推理研判 → OHLC 四价预测面板。
 *
 * 口径：
 * - 四价来自 `build_ohlc_forecast`（ATR + 5 日动量 + 推理倾向 + 涨跌停约束）；
 * - `valid` / `issues` 是四价自洽校验（high≥max(o,c)、low≤min(o,c)、涨跌停内）；
 * - `deviation` 是 Kronos 台账的历史偏差（MAPE / 方向命中 / 区间覆盖 / 定级）。
 */
export const DashboardOhlcForecastPanel: React.FC<DashboardOhlcForecastPanelProps> = ({
  code,
  enabled = true,
  onActivity,
}) => {
  const [forecast, setForecast] = useState<OhlcForecast | null>(null);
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
      const data = await dashboardApi.getOhlcForecast(code, force);
      if (disposedRef.current) return;
      setForecast(data);
      setError(null);
      if (force) {
        activityRef.current?.(
          '四价预测已重算',
          `${data.code} · 目标 ${data.target} · 置信度${data.confidence.level}`,
        );
      }
    } catch (err) {
      if (disposedRef.current) return;
      setError(err instanceof Error ? err.message : '四价预测加载失败');
    } finally {
      if (!disposedRef.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [code, enabled]);

  useEffect(() => {
    disposedRef.current = false;
    setForecast(null);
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

  const stats = forecast?.deviation?.stats;
  const grades = stats?.grades ?? {};
  const fields: Array<{ key: 'open' | 'high' | 'low' | 'close'; label: string }> = [
    { key: 'open', label: '开盘 O' },
    { key: 'high', label: '最高 H' },
    { key: 'low', label: '最低 L' },
    { key: 'close', label: '收盘 C' },
  ];

  return (
    <section
      data-testid="dashboard-ohlc-forecast"
      className="flex min-w-0 flex-col rounded-xl border border-border/45 bg-background/25 p-3"
    >
      <header className="mb-2 flex flex-wrap items-center gap-2">
        <Crosshair className="h-4 w-4 text-violet-500" />
        <h3 className="text-sm font-semibold text-foreground">{uiText('auto.components.585')}</h3>
        <span className="rounded border border-border/50 px-1.5 py-px font-mono text-[10px] text-muted-foreground">
          {forecast?.code || code}
        </span>
        {forecast ? (
          <span className="rounded border border-violet-500/25 bg-violet-500/10 px-1.5 py-px text-[10px] text-violet-500">
            {uiText('auto.components.17')} {forecast.target}
          </span>
        ) : null}
        <button
          type="button"
          data-testid="dashboard-ohlc-refresh"
          onClick={() => void load(true)}
          disabled={!enabled || refreshing || loading}
          className="ml-auto inline-flex items-center gap-1 rounded-md border border-border/50 px-2 py-1 text-[10px] text-muted-foreground transition hover:border-violet-400/50 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
        >
          {refreshing ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
          {uiText('auto.components.586')}
        </button>
      </header>

      {!enabled ? (
        <p className="text-xs text-muted-foreground">{uiText('auto.components.587')}</p>
      ) : error ? (
        <p className="text-xs text-amber-500">{error}</p>
      ) : !forecast && loading ? (
        <p className="text-xs text-muted-foreground">{uiText('auto.components.588')}</p>
      ) : !forecast?.available ? (
        <p className="text-xs text-muted-foreground">{uiText('auto.components.589')}</p>
      ) : (
        <>
          {/* 四价与昨收/振幅/区间合并成同一条可换行指标带：
              宽屏一行读完，窄屏按 gap 自动折行，不再固定占「四宫格 + 元信息」两段高度。 */}
          <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[10px] text-muted-foreground">
            {fields.map((field) => {
              const value = forecast[field.key];
              const isClose = field.key === 'close';
              return (
                <span key={field.key} className="inline-flex items-baseline gap-1 whitespace-nowrap">
                  <span className="text-[9px]">{field.label}</span>
                  <b
                    className={cn(
                      'font-mono text-sm font-bold',
                      isClose
                        ? (forecast.changePct >= 0 ? 'text-rose-500' : 'text-emerald-500')
                        : 'text-foreground',
                    )}
                  >
                    {price(value)}
                  </b>
                </span>
              );
            })}
            <span className="mx-0.5 hidden h-3 w-px self-center bg-border/50 sm:inline-block" />
            <span className="whitespace-nowrap">{uiText('auto.components.590')} {price(forecast.prevClose)}</span>
            <span className={cn('whitespace-nowrap font-mono', forecast.changePct >= 0 ? 'text-rose-500' : 'text-emerald-500')}>
              {pct(forecast.changePct)}
            </span>
            <span className="whitespace-nowrap">{uiText('auto.components.591')} {pct(forecast.rangePct)}</span>
            <span className="whitespace-nowrap">{uiText('auto.components.452')} {price(forecast.band.low)} ~ {price(forecast.band.high)}</span>
            <span className="whitespace-nowrap">{uiText('auto.components.592')}{price(forecast.limitPct)}%</span>
            <span className="whitespace-nowrap rounded border border-border/50 px-1.5 py-px">
              {uiText('auto.components.593')} {forecast.confidence.level} {Math.round(forecast.confidence.score * 100)}%
            </span>
            {forecast.valid ? (
              <span className="inline-flex items-center gap-1 whitespace-nowrap text-emerald-500">
                <ShieldCheck className="h-3 w-3" />{uiText('auto.components.594')}
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 text-amber-500">
                <TriangleAlert className="h-3 w-3" />{forecast.issues.join('；')}
              </span>
            )}
          </div>

          <div className="mb-2 flex flex-wrap items-center gap-2 text-[10px] text-muted-foreground">
            <span className="rounded border border-border/45 px-1.5 py-px">
              {uiText('auto.components.595')} {forecast.reasoning.score.toFixed(0)}/100
              {forecast.reasoning.action ? ` · ${forecast.reasoning.action}` : ''}
            </span>
            <span>{uiText('auto.components.596')} {forecast.reasoning.weeklyTrend === 'up' ? uiText('auto.components.597') : forecast.reasoning.weeklyTrend === 'down' ? uiText('auto.components.598') : uiText('auto.components.147')}</span>
            <span className="font-mono">{uiText('auto.components.599')} {pct(forecast.reasoning.totalTiltPct)}</span>
            <span>ATR {forecast.inputs.atrPct.toFixed(2)}%</span>
            <span>{uiText('auto.components.600')} {pct(forecast.inputs.momentumPct)}</span>
            {forecast.market?.available ? (
              <span data-testid="dashboard-ohlc-market">
                {uiText('auto.components.601')} {forecast.market.code ?? uiText('auto.components.602')} {pct(forecast.market.changePct ?? 0)}
                {' · '}ATR {(forecast.market.atrPct ?? 0).toFixed(2)}%
              </span>
            ) : null}
            <span className="ml-auto opacity-60">{uiText('auto.components.603')} {forecast.asOf || '--'}</span>
          </div>

          <div className="mt-auto rounded-lg border border-border/40 bg-background/30 px-2 py-1.5">
            <div className="mb-1 flex items-center gap-1 text-[10px] font-medium text-foreground/80">
              <ShieldCheck className="h-3 w-3 text-emerald-500" />
              {uiText('auto.components.604')}
            </div>
            {stats && stats.verified > 0 ? (
              <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 text-[10px] text-muted-foreground sm:grid-cols-3">
                <span>{uiText('auto.components.605')} <b className="text-foreground/80">{stats.verified}</b></span>
                <span>{uiText('auto.components.328')} <b className="text-foreground/80">{pct(stats.mapeMeanPct)}</b></span>
                <span>{uiText('auto.components.606')} <b className="text-foreground/80">{pct(stats.hitRatePct)}</b></span>
                <span>{uiText('auto.components.607')} <b className="text-foreground/80">{pct(stats.directionHitRatePct)}</b></span>
                <span>{uiText('auto.components.329')} <b className="text-foreground/80">{pct(stats.rangeCoveragePct)}</b></span>
                <span>{uiText('auto.components.608')} <b className="text-foreground/80">{pct(stats.anchorMapeMeanPct)}</b></span>
                <span className="col-span-2 sm:col-span-3">
                  {uiText('auto.components.609')} {grades['精准'] ?? 0} {uiText('auto.components.610')} {grades['标准'] ?? 0} {uiText('auto.components.611')} {grades['偏离'] ?? 0} {uiText('auto.components.612')} {grades['错误'] ?? 0}
                </span>
              </div>
            ) : (
              <p className="text-[10px] text-muted-foreground">
                {uiText('auto.components.613')}
              </p>
            )}
          </div>
        </>
      )}
      {loading && forecast ? (
        <span className="mt-1 inline-flex items-center gap-1 text-[9px] text-muted-foreground">
          <Loader2 className="h-2.5 w-2.5 animate-spin" /> {uiText('auto.components.614')}
        </span>
      ) : null}
    </section>
  );
};
