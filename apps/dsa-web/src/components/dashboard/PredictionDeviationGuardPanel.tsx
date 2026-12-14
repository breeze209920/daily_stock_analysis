/**
 * 开盘后预测偏差校验面板（中控台 TAB「分钟预测」下方）
 *
 * 展示 `src/services/prediction_deviation_guard.py` 的校验结果：
 *   · 交易日 09:55（开盘后 25 分钟）固定预测四价 vs 真实开/高/低/现价；
 *   · 超阈值告警（critical → 交易模块当日禁止新开仓）；
 *   · 触发后的二次推演：基于盘中量比/分钟K/主力净流入重算当日剩余时段 OHLC。
 *
 * 供数走 `GET /api/v1/intraday/deviation-guard/{state,alerts}`，面板只读展示；
 * 「立即校验」走 `POST /api/v1/intraday/deviation-guard/run`，默认不重复推送。
 */
import React, { useMemo, useState } from 'react';
import useSWR from 'swr';
import {
  Activity,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';

import {
  intradayApi,
  type DeviationGuardRunResult,
  type DeviationGuardStatus,
  type IntradayDeviationAlert,
  type SecondaryForecast,
} from '../../api/intraday';
import { DashboardPanelHeader, DashboardStateBlock } from '../dashboard';
import { normalizeT0Code, useT0Store } from '../../stores/t0Store';
import { uiText } from '../../i18n/translate';

interface PredictionDeviationGuardPanelProps {
  onSelectStock?: (code: string, name?: string) => void;
  /** 面板是否可见：不可见时停轮询 */
  visible?: boolean;
  className?: string;
}

interface GuardPanelData {
  state: DeviationGuardStatus | null;
  alerts: IntradayDeviationAlert[];
}

const num = (value?: number | null, digits = 2): string => (
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '--'
);

const price = (value?: number | null): string => num(value, 3);

const signedPct = (value?: number | null): string => (
  typeof value === 'number' && Number.isFinite(value)
    ? `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
    : '--'
);

const timeOf = (value?: string | null): string => {
  if (!value) return '--';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return '--';
  return parsed.toLocaleTimeString('zh-CN', {
    timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false,
  });
};

const SEVERITY: Record<string, { label: string; cls: string }> = {
  critical: { label: '严重', cls: 'border-danger/40 bg-danger/10 text-danger' },
  warn: { label: '预警', cls: 'border-amber-500/40 bg-amber-500/10 text-amber-500' },
  normal: { label: '正常', cls: 'border-border/50 bg-background/60 text-muted-text' },
};

/** 偏差方向配色（A 股口径：实际高于预测红、低于预测绿） */
const devTone = (value?: number | null): string => {
  if (typeof value !== 'number' || !Number.isFinite(value) || value === 0) return 'text-muted-text';
  return value > 0 ? 'text-danger' : 'text-success';
};

const SKIPPED_REASON: Record<string, string> = {
  disabled: '校验已停用',
  not_trading_day: '非交易日',
  outside_trigger_window: '不在 09:55-14:50 校验窗口',
  already_ran_today: '今日已完成校验',
};

const isUsableNumber = (value?: number | null): value is number => (
  typeof value === 'number' && Number.isFinite(value)
);

const DeviationChip: React.FC<{ label: string; value?: number | null }> = ({ label, value }) => (
  <span className="inline-flex items-center gap-1 rounded-md border border-border/40 bg-background/60 px-1.5 py-0.5">
    <span className="text-muted-text">{label}</span>
    <span className={`font-mono ${devTone(value)}`}>{signedPct(value)}</span>
  </span>
);

const SecondaryBlock: React.FC<{ secondary: SecondaryForecast }> = ({ secondary }) => {
  const remaining = secondary.remaining ?? [];
  const dimensions = secondary.dimensions ?? {};
  const flow = dimensions.capitalFlow ?? secondary.capitalFlow ?? {};
  const flowRatio = flow.mainNetInflowRatio;
  const flowAvailable = flow.status === 'ok' || flow.status === 'partial';
  return (
    <div
      data-testid="deviation-guard-secondary"
      className="mt-2 rounded-lg border border-border/40 bg-background/40 p-2"
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption">
        <span className="font-semibold text-foreground">{uiText('auto.components.2660')}</span>
        <span className="font-mono text-foreground">{uiText('auto.components.284')} {price(secondary.close)}</span>
        <span className="text-muted-text">
          {uiText('auto.components.452')} {price(secondary.low)} ~ {price(secondary.high)}
        </span>
        {isUsableNumber(dimensions.volumeRatio) ? (
          <span className="text-muted-text">{uiText('auto.components.136')} {num(dimensions.volumeRatio)}</span>
        ) : null}
        {isUsableNumber(flowRatio) ? (
          <span className={devTone(flowRatio)}>
            {uiText('auto.components.933')} {signedPct(flowRatio)}{flowAvailable ? '' : uiText('auto.components.2661')}
          </span>
        ) : null}
        {isUsableNumber(dimensions.priceVolatilityPct) ? (
          <span className="text-muted-text">{uiText('auto.components.591')} {num(dimensions.priceVolatilityPct)}%</span>
        ) : null}
        {isUsableNumber(secondary.progress) ? (
          <span className="text-muted-text">{uiText('auto.pages.224')} {(secondary.progress * 100).toFixed(1)}%</span>
        ) : null}
      </div>

      {remaining.length > 0 ? (
        <div className="mt-1.5 max-h-40 overflow-x-auto overflow-y-auto">
          <table className="min-w-full text-caption tabular-nums">
            <thead className="text-muted-text">
              <tr className="border-b border-border/30">
                <th className="py-0.5 pr-3 text-left font-medium">{uiText('auto.components.766')}</th>
                <th className="py-0.5 pr-3 text-right font-medium">{uiText('auto.components.111')}</th>
                <th className="py-0.5 pr-3 text-right font-medium">{uiText('auto.components.112')}</th>
                <th className="py-0.5 pr-3 text-right font-medium">{uiText('auto.components.113')}</th>
                <th className="py-0.5 text-right font-medium">{uiText('auto.components.114')}</th>
              </tr>
            </thead>
            <tbody>
              {remaining.map((point) => (
                <tr key={point.time} className="border-b border-border/20 last:border-0">
                  <td className="py-0.5 pr-3 font-mono text-foreground">{point.time}</td>
                  <td className="py-0.5 pr-3 text-right font-mono">{price(point.open)}</td>
                  <td className="py-0.5 pr-3 text-right font-mono text-danger">{price(point.high)}</td>
                  <td className="py-0.5 pr-3 text-right font-mono text-success">{price(point.low)}</td>
                  <td className="py-0.5 text-right font-mono text-foreground">{price(point.close)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {secondary.notes?.length ? (
        <div className="mt-1 text-caption leading-snug text-muted-text">
          {secondary.notes.join('；')}
        </div>
      ) : null}
    </div>
  );
};

const AlertCard: React.FC<{
  alert: IntradayDeviationAlert;
  onSelectStock?: (code: string, name?: string) => void;
}> = ({ alert, onSelectStock }) => {
  const tone = SEVERITY[String(alert.severity)] ?? SEVERITY.normal;
  const cardBorder = alert.severity === 'critical'
    ? 'border-danger/40'
    : alert.severity === 'warn'
      ? 'border-amber-500/40'
      : 'border-border/50';
  const predicted = alert.predicted ?? {};
  const actual = alert.actual ?? {};
  const deviations = alert.deviations ?? {};
  const flags = alert.context?.flags ?? {};
  return (
    <article
      data-testid={`deviation-guard-alert-${alert.stockCode}`}
      className={`rounded-xl border bg-card/60 p-2.5 ${cardBorder}`}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <span className={`rounded-md border px-1.5 py-0.5 text-caption font-bold ${tone.cls}`}>
          {tone.label}
        </span>
        <button
          type="button"
          onClick={() => onSelectStock?.(alert.stockCode, alert.stockName ?? undefined)}
          className="flex min-w-0 items-center gap-1 text-left"
        >
          <span className="font-mono text-xs font-semibold text-foreground">{alert.stockCode}</span>
          {alert.stockName ? (
            <span className="truncate text-labelToken text-muted-text">{alert.stockName}</span>
          ) : null}
        </button>
        <span className="font-mono text-caption text-muted-text">{timeOf(alert.checkedAt)}</span>
        <span className="text-caption text-muted-text">{alert.notified ? uiText('auto.components.2662') : uiText('auto.components.2663')}</span>
        {flags.limitDownHit ? (
          <span className="rounded border border-danger/40 bg-danger/10 px-1 py-0.5 text-caption text-danger">
            {uiText('auto.components.2664')}
          </span>
        ) : null}
        {flags.directionReversed ? (
          <span className="rounded border border-amber-500/40 bg-amber-500/10 px-1 py-0.5 text-caption text-amber-500">
            {uiText('auto.components.2665')}
          </span>
        ) : null}
        {isUsableNumber(flags.priorLimitDownDays) && flags.priorLimitDownDays > 0 ? (
          <span className="rounded border border-amber-500/40 bg-amber-500/10 px-1 py-0.5 text-caption text-amber-500">
            {uiText('auto.components.2666')} {flags.priorLimitDownDays} {uiText('auto.components.429')}
          </span>
        ) : null}
      </div>

      <div className="mt-1.5 grid gap-1 text-caption sm:grid-cols-2">
        <div className="rounded-md border border-border/40 bg-background/40 px-2 py-1">
          <div className="text-muted-text">{uiText('auto.components.2667')}</div>
          <div className="mt-0.5 font-mono text-foreground">
            {price(predicted.open)} / {price(predicted.high)} / {price(predicted.low)} / {price(predicted.close)}
          </div>
        </div>
        <div className="rounded-md border border-border/40 bg-background/40 px-2 py-1">
          <div className="text-muted-text">{uiText('auto.components.2668')}</div>
          <div className="mt-0.5 font-mono text-foreground">
            {price(actual.open)} / {price(actual.high)} / {price(actual.low)} / {price(actual.price)}
          </div>
        </div>
      </div>

      <div className="mt-1.5 flex flex-wrap gap-1">
        <DeviationChip label={uiText('auto.components.111')} value={deviations.open} />
        <DeviationChip label={uiText('auto.components.112')} value={deviations.high} />
        <DeviationChip label={uiText('auto.components.113')} value={deviations.low} />
        <DeviationChip label={uiText('auto.components.114')} value={deviations.close} />
      </div>

      {alert.reasons?.length ? (
        <ul className="mt-1.5 space-y-0.5 text-caption leading-snug text-muted-text">
          {alert.reasons.map((reason, index) => (
            <li key={`${alert.stockCode}-reason-${index}`}>· {reason}</li>
          ))}
        </ul>
      ) : null}

      {alert.secondary ? (
        <SecondaryBlock secondary={alert.secondary} />
      ) : (
        <div className="mt-2 text-caption text-muted-text">{uiText('auto.components.2669')}</div>
      )}
    </article>
  );
};

export const PredictionDeviationGuardPanel: React.FC<PredictionDeviationGuardPanelProps> = ({
  onSelectStock,
  visible = true,
  className = '',
}) => {
  const [running, setRunning] = useState(false);
  const [runResult, setRunResult] = useState<DeviationGuardRunResult | null>(null);
  const [runError, setRunError] = useState<string | null>(null);

  // 每个用户自动取各自 T+0 实时监控矩阵作为核检范围
  const t0Watchlist = useT0Store((s) => s.t0Watchlist);
  const monitorCodes = useMemo(
    () => t0Watchlist.map((code) => normalizeT0Code(code)).filter(Boolean),
    [t0Watchlist],
  );
  const monitorCodesKey = monitorCodes.join(',');

  const { data, error, isLoading, mutate } = useSWR<GuardPanelData>(
    visible ? ['prediction-deviation-guard', monitorCodesKey] : null,
    async () => {
      const [state, alerts] = await Promise.all([
        intradayApi.getDeviationState(),
        intradayApi.getDeviationAlerts({
          days: 1,
          limit: 50,
          codes: monitorCodes.length > 0 ? monitorCodes : undefined,
        }),
      ]);
      return { state, alerts };
    },
    {
      // 交易日 09:55 触发一次；盘中面板 60s 轮询即可，不额外打上游
      refreshInterval: 60000,
      revalidateOnFocus: true,
      shouldRetryOnError: false,
    },
  );

  const state = data?.state ?? null;
  const alerts = data?.alerts ?? [];
  const criticalCount = alerts.filter((item) => item.severity === 'critical').length;
  const warnCount = alerts.filter((item) => item.severity === 'warn').length;

  // 状态接口失败时 state 为 null：此时不能等价成「已停用」，否则会把网络/鉴权故障
  // 显示成业务开关关闭，误导用户去改 PREDICTION_DEVIATION_GUARD_ENABLED。
  const stateUnknown = state === null;
  const enabledLabel = state
    ? state.enabled
      ? '校验已启用'
      : '校验已停用'
    : isLoading
      ? '状态加载中'
      : '状态未知';
  const enabledTone = state
    ? state.enabled
      ? 'border-success/35 bg-success/10 text-success'
      : 'border-amber-500/35 bg-amber-500/10 text-amber-500'
    : 'border-border/50 bg-background/60 text-muted-text';
  const scheduleStateLabel = state
    ? state.enabled
      ? state.todayRan
        ? '今日已执行'
        : '今日待执行'
      : '已停用'
    : isLoading
      ? '状态加载中'
      : '状态未获取';

  const handleRun = async () => {
    setRunning(true);
    setRunError(null);
    try {
      const result = await intradayApi.runDeviationGuard({
        codes: monitorCodes.length > 0 ? monitorCodes : undefined,
        force: true,
        notify: false,
      });
      setRunResult(result);
      await mutate();
    } catch {
      setRunError('手动校验失败，请稍后重试');
    } finally {
      setRunning(false);
    }
  };

  return (
    <section
      data-testid="deviation-guard-panel"
      className={`rounded-2xl border border-border/60 bg-card/70 p-3 shadow-sm md:p-4 ${className}`}
    >
      <DashboardPanelHeader
        eyebrow="预测校验"
        title={uiText('auto.components.2670')}
        leading={<ShieldAlert className="h-4 w-4 text-primary" />}
        actions={(
          <>
            <span
              data-testid="deviation-guard-enabled"
              data-state={stateUnknown ? 'unknown' : state.enabled ? 'enabled' : 'disabled'}
              className={`rounded-md border px-1.5 py-0.5 text-caption font-bold ${enabledTone}`}
            >
              {enabledLabel}
            </span>
            <span className="rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-caption text-muted-text">
              每日 {state?.window ?? '09:55-14:50'}
            </span>
            <span
              data-testid="deviation-guard-counts"
              className="rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-caption text-muted-text"
            >
              今日告警 {alerts.length}
              {alerts.length > 0 ? `（严重 ${criticalCount} / 预警 ${warnCount}）` : ''}
            </span>
            <button
              type="button"
              data-testid="deviation-guard-run"
              onClick={() => void handleRun()}
              disabled={running}
              aria-label="立即执行预测偏差校验"
              className="inline-flex items-center gap-1 rounded-md border border-border/50 bg-background/60 px-1.5 py-1 text-caption text-muted-text transition-colors hover:text-foreground disabled:opacity-60"
            >
              <Play className="h-3 w-3" />
              {running ? '校验中…' : '立即校验'}
            </button>
            <button
              type="button"
              onClick={() => void mutate()}
              aria-label="刷新预测偏差告警"
              className="rounded-md border border-border/50 bg-background/60 p-1 text-muted-text transition-colors hover:text-foreground"
            >
              <RefreshCw className={`h-3 w-3 ${isLoading ? 'animate-spin' : ''}`} />
            </button>
          </>
        )}
      />

      {state && !state.enabled ? (
        <div
          data-testid="deviation-guard-disabled"
          className="mb-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-labelToken leading-snug text-amber-500"
        >
          {uiText('auto.components.2671')} <span className="font-mono">PREDICTION_DEVIATION_GUARD_ENABLED=true</span> {uiText('auto.components.2672')}
        </div>
      ) : null}

      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-muted-text">
        <span>
          {uiText('auto.components.2673')} {num(state?.thresholds?.openPct)}{uiText('auto.components.2674')} {num(state?.thresholds?.closePct)}%
          {' '}{uiText('auto.components.2675')} {num(state?.thresholds?.rangePct)}{uiText('auto.components.2676')} {num(state?.thresholds?.reversalPct)}%
        </span>
        <span>{uiText('auto.components.2677')} {state?.lastRunDate ?? '--'}</span>
      </div>

      <div
        data-testid="deviation-guard-schedule"
        className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-border/50 bg-background/60 px-2 py-1.5 text-caption text-muted-text"
      >
        <span className="font-medium text-foreground">
          {uiText('auto.components.2678')} {state?.triggerTime ?? '09:55'}
        </span>
        <span
          data-testid="deviation-guard-today-state"
          className={
            stateUnknown
              ? 'text-muted-text'
              : !state.enabled
                ? 'text-muted-text'
                : state.todayRan
                  ? 'text-success'
                  : 'text-amber-500'
          }
        >
          {scheduleStateLabel}
        </span>
        <span
          data-testid="deviation-guard-scope"
          className={monitorCodes.length > 0 ? 'text-foreground' : 'text-muted-text'}
        >
          {uiText('auto.components.2679')}{monitorCodes.length > 0 ? `我的 T+0 监控 ${monitorCodes.length} 只` : uiText('auto.components.2680')}
        </span>
        <span>{uiText('auto.components.2681')} {state?.window ?? '09:55-14:50'}</span>
        <span>{uiText('auto.components.2682')}</span>
      </div>

      {runResult ? (
        <div
          data-testid="deviation-guard-run-result"
          className="mb-2 rounded-md border border-border/50 bg-background/60 px-2 py-1.5 text-labelToken text-muted-text"
        >
          {uiText('auto.components.2683')} {runResult.codesChecked} {uiText('auto.components.2684')} {runResult.alerts} {uiText('auto.components.2685')} {runResult.critical} {uiText('auto.components.2686')} {runResult.warn}）
          {runResult.skippedReason
            ? ` · 跳过：${SKIPPED_REASON[runResult.skippedReason] ?? runResult.skippedReason}`
            : ''}
          {runResult.durationMs != null ? ` · 耗时 ${runResult.durationMs}ms` : ''}
        </div>
      ) : null}

      {runError ? (
        <div className="mb-2 rounded-md border border-danger/30 bg-danger/10 px-2 py-1.5 text-labelToken text-danger">
          {runError}
        </div>
      ) : null}

      {error ? (
        <DashboardStateBlock
          compact
          icon={<ShieldAlert className="h-5 w-5 text-amber-500" />}
          title={uiText('auto.components.2687')}
          description={uiText('auto.components.2688')}
          action={(
            <button
              type="button"
              onClick={() => void mutate()}
              className="rounded-md border border-border/50 bg-background/60 px-2 py-1 text-labelToken text-muted-text hover:text-foreground"
            >
              重试
            </button>
          )}
        />
      ) : !data && isLoading ? (
        <DashboardStateBlock compact loading title={uiText('auto.components.2689')} />
      ) : alerts.length === 0 ? (
        <div data-testid="deviation-guard-empty">
          <DashboardStateBlock
            compact
            icon={<ShieldCheck className="h-5 w-5 text-success" />}
            title={uiText('auto.components.2690')}
            description={uiText('auto.components.2691')}
          />
        </div>
      ) : (
        <div className="max-h-[28rem] space-y-2 overflow-y-auto pr-1">
          {alerts.map((alert) => (
            <AlertCard
              key={`${alert.tradeDate}-${alert.stockCode}`}
              alert={alert}
              onSelectStock={onSelectStock}
            />
          ))}
        </div>
      )}

      <div className="mt-2 flex items-center gap-1 text-caption text-muted-text">
        <Activity className="h-3 w-3" />
        <span>{uiText('auto.components.2692')}</span>
      </div>
    </section>
  );
};
