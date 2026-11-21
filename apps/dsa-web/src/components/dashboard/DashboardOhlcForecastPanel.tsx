import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Crosshair, Loader2, ShieldCheck, TriangleAlert } from 'lucide-react';

import { dashboardApi, type OhlcForecast } from '../../api/dashboard';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';
import { ForecastAccuracySummary } from '../common/predict/ForecastAccuracySummary';
import { ForecastPanelShell, type ForecastPanelState } from '../common/predict/ForecastPanelShell';

const price = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : value.toFixed(2)
);

const pct = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
);

/** 自动刷新周期：预测是 30s 短缓存 + 纯计算，盘中 5 分钟足够。 */
const AUTO_REFRESH_MS = 5 * 60 * 1000;

const GRADE_TONE: Record<string, string> = {
  精准: 'border-sky-500/30 bg-sky-500/10 text-sky-500',
  标准: 'border-cyan-500/30 bg-cyan-500/10 text-cyan-500',
  偏离: 'border-amber-500/30 bg-amber-500/10 text-amber-500',
  错误: 'border-danger/30 bg-danger/10 text-danger',
};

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

  const state: ForecastPanelState = !enabled
    ? 'disabled'
    : error
      ? 'error'
      : !forecast && loading
        ? 'loading'
        : !forecast?.available
          ? 'empty'
          : 'ready';

  /** 四价与昨收/振幅/区间合并成同一条可换行指标带：宽屏一行读完，窄屏自动折行。 */
  const renderDetail = (view: OhlcForecast) => (
    <>
      <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[10px] text-muted-text">
        {fields.map((field) => {
          const value = view[field.key];
          const isClose = field.key === 'close';
          return (
            <span key={field.key} className="inline-flex items-baseline gap-1 whitespace-nowrap">
              <span className="text-[9px]">{field.label}</span>
              <b
                className={cn(
                  'font-mono text-sm font-bold',
                  isClose
                    ? (view.changePct >= 0 ? 'text-rose-500' : 'text-emerald-500')
                    : 'text-foreground',
                )}
              >
                {price(value)}
              </b>
            </span>
          );
        })}
        <span className="mx-0.5 hidden h-3 w-px self-center bg-border/50 sm:inline-block" />
        <span className="whitespace-nowrap">{uiText('auto.components.590')} {price(view.prevClose)}</span>
        <span className={cn('whitespace-nowrap font-mono', view.changePct >= 0 ? 'text-rose-500' : 'text-emerald-500')}>
          {pct(view.changePct)}
        </span>
        <span className="whitespace-nowrap">{uiText('auto.components.591')} {pct(view.rangePct)}</span>
        <span className="whitespace-nowrap">{uiText('auto.components.452')} {price(view.band.low)} ~ {price(view.band.high)}</span>
        <span className="whitespace-nowrap">{uiText('auto.components.592')}{price(view.limitPct)}%</span>
        <span className="whitespace-nowrap rounded border border-border/50 px-1.5 py-px">
          {uiText('auto.components.593')} {view.confidence.level} {Math.round(view.confidence.score * 100)}%
        </span>
        {view.valid ? (
          <span className="inline-flex items-center gap-1 whitespace-nowrap text-emerald-500">
            <ShieldCheck className="h-3 w-3" />{uiText('auto.components.594')}
          </span>
        ) : (
          <span className="inline-flex items-center gap-1 text-amber-500">
            <TriangleAlert className="h-3 w-3" />{view.issues.join('；')}
          </span>
        )}
      </div>

      <div className="mb-2 flex flex-wrap items-center gap-2 text-[10px] text-muted-text">
        <span className="rounded border border-border/45 px-1.5 py-px">
          {uiText('auto.components.595')} {view.reasoning.score.toFixed(0)}/100
          {view.reasoning.action ? ` · ${view.reasoning.action}` : ''}
        </span>
        <span>{uiText('auto.components.596')} {view.reasoning.weeklyTrend === 'up' ? uiText('auto.components.597') : view.reasoning.weeklyTrend === 'down' ? uiText('auto.components.598') : uiText('auto.components.147')}</span>
        <span className="font-mono">{uiText('auto.components.599')} {pct(view.reasoning.totalTiltPct)}</span>
        <span>ATR {view.inputs.atrPct.toFixed(2)}%</span>
        <span>{uiText('auto.components.600')} {pct(view.inputs.momentumPct)}</span>
        {view.market?.available ? (
          <span data-testid="dashboard-ohlc-market">
            {uiText('auto.components.601')} {view.market.code ?? uiText('auto.components.602')} {pct(view.market.changePct ?? 0)}
            {' · '}ATR {(view.market.atrPct ?? 0).toFixed(2)}%
          </span>
        ) : null}
      </div>

      {loading ? (
        <span className="mt-1 inline-flex items-center gap-1 text-[9px] text-muted-text">
          <Loader2 className="h-2.5 w-2.5 animate-spin" /> {uiText('auto.components.614')}
        </span>
      ) : null}
    </>
  );

  return (
    <ForecastPanelShell
      testId="dashboard-ohlc-forecast"
      title={uiText('auto.components.585')}
      icon={<Crosshair className="h-4 w-4 text-violet-500" />}
      code={forecast?.code || code}
      badge={
        forecast ? (
          <span className="rounded border border-violet-500/25 bg-violet-500/10 px-1.5 py-px text-[10px] text-violet-500">
            {uiText('auto.components.17')} {forecast.target}
          </span>
        ) : null
      }
      meta={forecast ? <>{uiText('auto.components.603')} {forecast.asOf || '--'}</> : null}
      onRefresh={() => void load(true)}
      refreshing={refreshing}
      refreshDisabled={!enabled || loading}
      refreshLabel={uiText('auto.components.586')}
      refreshTestId="dashboard-ohlc-refresh"
      state={state}
      stateText={{
        disabled: uiText('auto.components.587'),
        loading: uiText('auto.components.588'),
        empty: uiText('auto.components.589'),
        error,
      }}
      footer={
        forecast?.available ? (
          <ForecastAccuracySummary
            testId="dashboard-ohlc-accuracy"
            title={uiText('auto.components.604')}
            icon={<ShieldCheck className="h-3 w-3 text-emerald-500" />}
            emptyText={uiText('auto.components.613')}
            items={stats && stats.verified > 0 ? [
              { key: 'verified', label: uiText('auto.components.605'), value: stats.verified },
              { key: 'mape', label: uiText('auto.components.328'), value: pct(stats.mapeMeanPct) },
              { key: 'hit', label: uiText('auto.components.606'), value: pct(stats.hitRatePct) },
              { key: 'direction', label: uiText('auto.components.607'), value: pct(stats.directionHitRatePct) },
              { key: 'range', label: uiText('auto.components.329'), value: pct(stats.rangeCoveragePct) },
              { key: 'anchor', label: uiText('auto.components.608'), value: pct(stats.anchorMapeMeanPct) },
            ] : []}
            grades={stats && stats.verified > 0 ? [
              { key: '精准', label: '精准', count: grades['精准'] ?? 0, className: GRADE_TONE['精准'] },
              { key: '标准', label: '标准', count: grades['标准'] ?? 0, className: GRADE_TONE['标准'] },
              { key: '偏离', label: '偏离', count: grades['偏离'] ?? 0, className: GRADE_TONE['偏离'] },
              { key: '错误', label: '错误', count: grades['错误'] ?? 0, className: GRADE_TONE['错误'] },
            ] : undefined}
          />
        ) : null
      }
    >
      {forecast && forecast.available ? renderDetail(forecast) : null}
    </ForecastPanelShell>
  );
};
