import { formatFixedPrice, formatSignedPercentFixed } from '../../utils/format';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Crosshair, ListTree, Loader2, ShieldCheck, TriangleAlert } from 'lucide-react';

import { dashboardApi, type OhlcForecast } from '../../api/dashboard';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';
import { DirectionSignalStrip } from '../common/predict/DirectionSignalStrip';
import { Tooltip } from '../common/Tooltip';
import { ForecastAccuracySummary } from '../common/predict/ForecastAccuracySummary';
import { ForecastResultHeadline } from '../common/predict/ForecastResultHeadline';
import { OhlcFactorStrip } from '../common/predict/OhlcFactorStrip';
import { ForecastPanelShell, type ForecastPanelState } from '../common/predict/ForecastPanelShell';

/** 方向命中率相对恒定基线的边际，单位百分点（pt），不是百分比。 */
const pt = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : `${value > 0 ? '+' : ''}${value.toFixed(2)}pt`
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
 * - 四价来自 `build_ohlc_forecast`（v2：ATR + 动量 + 推理倾向，经技术因子
 *   收敛调制，再走涨跌停约束）；`factors` / `factorAdjustment` 是可核对的因子
 *   快照与本次生效调整量，折叠展示避免与四价数字重复；
 * - `direction` 是独立的次日方向信号（状态校准 + 置信分层），与四价精度解耦：
 *   四价按 MAPE 最优收敛，方向单独给出校准结论与「不建议按方向行动」标记；
 * - `valid` / `issues` 是四价自洽校验（high≥max(o,c)、low≤min(o,c)、涨跌停内）；
 * - `deviation` 是 Kronos 台账的历史偏差（MAPE / 方向命中 / 区间覆盖 / 定级）；
 *   `stats.directionDiagnostics` 给出「方向命中 vs 恒定基线」的诚实对照。
 *
 * 呈现：默认只留「结果主视觉 + 明细入口」两块（极简），结果数字与方向结论是面板
 * 里唯一的大字号元素；四价明细 / 推理依据 / 方向校准依据 / 技术因子全部折叠，
 * 不与结果抢视觉。历史结果报告用 headline 槽凸出「跑没跑赢恒定基线」。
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
  /** 极简默认视图：明细（四价/推理/依据/因子）默认收起，只留结果主视觉。 */
  const [detailsOpen, setDetailsOpen] = useState(false);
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
  // 结果报告主结论：方向命中率必须与恒定基线同批对照，孤立数字会高估方向能力。
  const diag = stats?.directionDiagnostics;
  const edgePct = diag?.edgeVsBaselinePct ?? null;
  const hasVerdict = Boolean(diag && diag.baselineHitRatePct != null && stats?.directionHitRatePct != null);
  const edgeTone = edgePct == null
    ? 'border-border/50 text-muted-text'
    : edgePct >= 1
      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-500'
      : edgePct > -1
        ? 'border-amber-500/40 bg-amber-500/10 text-amber-500'
        : 'border-danger/40 bg-danger/10 text-danger';
  const directionVerdict = hasVerdict ? (
    <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
      <span className="text-caption font-semibold text-foreground">结果报告 · 方向能力</span>
      <span className="font-mono text-lg font-bold leading-none tabular-nums text-foreground">
        {formatSignedPercentFixed(stats!.directionHitRatePct)}
      </span>
      <span className="text-caption text-muted-text">
        vs 恒定基线 <b className="font-mono font-semibold text-foreground">{formatSignedPercentFixed(diag!.baselineHitRatePct)}</b>
      </span>
      <span className={cn('rounded border px-1.5 py-px font-mono text-caption font-bold', edgeTone)}>
        {pt(edgePct)}
      </span>
      <span className="basis-full text-caption text-muted-text">{diag!.verdict}</span>
    </div>
  ) : undefined;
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

  /** 极简默认视图：结果主视觉常驻，数值/推理/依据/因子明细收进一个折叠区。 */
  const renderDetail = (view: OhlcForecast) => (
    <>
      <ForecastResultHeadline
        close={view.close}
        changePct={view.changePct}
        target={view.target}
        confidence={view.confidence}
        direction={view.direction}
      />

      <button
        type="button"
        data-testid="dashboard-ohlc-details-toggle"
        aria-expanded={detailsOpen}
        onClick={() => setDetailsOpen((value) => !value)}
        className="mb-2 flex w-full items-center gap-1.5 rounded-md border border-border/40 bg-background/20 px-2 py-1.5 text-left text-caption text-muted-text transition hover:border-primary/30 hover:text-foreground"
      >
        {detailsOpen
          ? <ChevronDown className="h-3 w-3 shrink-0 text-primary" />
          : <ChevronRight className="h-3 w-3 shrink-0 text-primary" />}
        <ListTree className="h-3 w-3 shrink-0 text-primary" />
        <span className="shrink-0 font-semibold text-foreground">明细</span>
        <span className="truncate">四价 O/H/L/C · 昨收 / 振幅 / 区间 · 推理评分 · 方向依据 · 技术因子</span>
      </button>

      {detailsOpen ? (
        <div data-testid="dashboard-ohlc-details" className="mb-2 rounded-md border border-border/30 bg-background/15 p-2">
          <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-caption text-muted-text">
            {fields.map((field) => {
              const value = view[field.key];
              const isClose = field.key === 'close';
              return (
                <span key={field.key} className="inline-flex items-baseline gap-1 whitespace-nowrap">
                  <span className="text-microToken">{field.label}</span>
                  <b
                    className={cn(
                      'font-mono text-sm font-bold',
                      isClose
                        ? (view.changePct >= 0 ? 'text-rose-500' : 'text-emerald-500')
                        : 'text-foreground',
                    )}
                  >
                    {formatFixedPrice(value)}
                  </b>
                </span>
              );
            })}
            <span className="mx-0.5 hidden h-3 w-px self-center bg-border/50 sm:inline-block" />
            <span className="whitespace-nowrap">{uiText('auto.components.590')} {formatFixedPrice(view.prevClose)}</span>
            <span className={cn('whitespace-nowrap font-mono', view.changePct >= 0 ? 'text-rose-500' : 'text-emerald-500')}>
              {formatSignedPercentFixed(view.changePct)}
            </span>
            <span className="whitespace-nowrap">{uiText('auto.components.591')} {formatSignedPercentFixed(view.rangePct)}</span>
            <span className="whitespace-nowrap">
              {uiText('auto.components.452')} {view.band
                ? `${formatFixedPrice(view.band.low)} ~ ${formatFixedPrice(view.band.high)}`
                : '不适用（无涨跌幅限制）'}
            </span>
            <Tooltip content={view.limitAsOf ? `适用交易日 ${view.limitAsOf}` : ''}>
              <span className="whitespace-nowrap">
                {uiText('auto.components.592')}{view.limitPct == null ? '不适用' : `${view.limitPct.toFixed(2)}%`}
              </span>
            </Tooltip>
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

          <div className="flex flex-wrap items-center gap-2 text-caption text-muted-text">
            <span className="rounded border border-border/45 px-1.5 py-px">
              {uiText('auto.components.595')} {view.reasoning.score.toFixed(0)}/100
              {view.reasoning.action ? ` · ${view.reasoning.action}` : ''}
            </span>
            <span>{uiText('auto.components.596')} {view.reasoning.weeklyTrend === 'up' ? uiText('auto.components.597') : view.reasoning.weeklyTrend === 'down' ? uiText('auto.components.598') : uiText('auto.components.147')}</span>
            <span className="font-mono">{uiText('auto.components.599')} {formatSignedPercentFixed(view.reasoning.totalTiltPct)}</span>
            <span>ATR {view.inputs.atrPct.toFixed(2)}%</span>
            <span>{uiText('auto.components.600')} {formatSignedPercentFixed(view.inputs.momentumPct)}</span>
            {view.market?.available ? (
              <span data-testid="dashboard-ohlc-market">
                {uiText('auto.components.601')} {view.market.code ?? uiText('auto.components.602')} {formatSignedPercentFixed(view.market.changePct ?? 0)}
                {' · '}ATR {(view.market.atrPct ?? 0).toFixed(2)}%
              </span>
            ) : null}
          </div>

          <div className="mt-2">
            <DirectionSignalStrip direction={view.direction} />
            <OhlcFactorStrip factors={view.factors} adjustment={view.factorAdjustment} />
          </div>
        </div>
      ) : null}

      {loading ? (
        <span className="mt-1 inline-flex items-center gap-1 text-microToken text-muted-text">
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
          <span className="rounded border border-violet-500/25 bg-violet-500/10 px-1.5 py-px text-caption text-violet-500">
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
            headline={directionVerdict}
            items={stats && stats.verified > 0 ? [
              { key: 'verified', label: uiText('auto.components.605'), value: stats.verified },
              { key: 'mape', label: uiText('auto.components.328'), value: formatSignedPercentFixed(stats.mapeMeanPct) },
              { key: 'hit', label: uiText('auto.components.606'), value: formatSignedPercentFixed(stats.hitRatePct) },
              { key: 'direction', label: uiText('auto.components.607'), value: formatSignedPercentFixed(stats.directionHitRatePct) },
              { key: 'range', label: uiText('auto.components.329'), value: formatSignedPercentFixed(stats.rangeCoveragePct) },
              { key: 'anchor', label: uiText('auto.components.608'), value: formatSignedPercentFixed(stats.anchorMapeMeanPct) },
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
