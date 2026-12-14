import { useState } from 'react';

import type {
  AgentStatus,
  MonitorAgentDebug,
  MonitorAgentOutput,
  MonitorAgentRun,
} from '../../api/monitorAgents';
import { Tooltip } from '../common';
import { uiText } from '../../i18n/translate';

export interface AgentSkillConsoleProps {
  run: MonitorAgentRun | null;
  debug: MonitorAgentDebug | null;
  loading: boolean;
  debugLoading: boolean;
  error: string | null;
  /** 总开关关闭：不提供启停与刷新入口，避免误导。 */
  disabled: boolean;
  onRefresh: (force?: boolean) => void;
  onToggle: (key: string, enabled: boolean) => void;
  onDebug: (key: string) => void;
  onClearDebug: () => void;
}

const STATUS_LABEL: Record<AgentStatus, string> = {
  ok: '正常',
  insufficient: '数据不足',
  skipped: '已停用',
  error: '异常',
  timeout: '超时',
  tripped: '熔断',
};

const STATUS_DOT: Record<AgentStatus, string> = {
  ok: 'bg-emerald-500',
  insufficient: 'bg-amber-500',
  skipped: 'bg-slate-400',
  error: 'bg-rose-500',
  timeout: 'bg-orange-500',
  tripped: 'bg-fuchsia-500',
};

const BIAS_LABEL: Record<string, string> = {
  bullish: '看多',
  bearish: '看空',
  neutral: '中性',
};

const OVERALL_LABEL: Record<string, string> = {
  ok: '链路正常',
  degraded: '部分降级',
  blocked: '质量门拦截',
  unavailable: '无行情数据',
};

const OVERALL_DOT: Record<string, string> = {
  ok: 'bg-emerald-500',
  degraded: 'bg-amber-500',
  blocked: 'bg-rose-500',
  unavailable: 'bg-slate-400',
};

function scoreText(score: number | null): string {
  return score == null ? '—' : score.toFixed(0);
}

interface OhlcContribution {
  key: string;
  label: string;
  weight_share: number;
  drift_pct: number;
}

/** 从 OHLC 优化器回执里取「各方向单元对收盘漂移的贡献（%）」，旧回执没有该字段时返回空表。 */
function ohlcContributionMap(run: MonitorAgentRun | null): Map<string, OhlcContribution> {
  const map = new Map<string, OhlcContribution>();
  const optimizer = (run?.ohlc as { optimizer?: { contributions?: OhlcContribution[] } } | null)
    ?.optimizer;
  for (const item of optimizer?.contributions ?? []) {
    if (item && typeof item.key === 'string' && typeof item.drift_pct === 'number') {
      map.set(item.key, item);
    }
  }
  return map;
}

function driftText(value: number): string {
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`;
}

interface KronosReference {
  applied: boolean;
  weight: number;
  change_pct?: number;
  target_date?: string;
}

/** OHLC 优化器里的 Kronos 模型参考：仅在真正参与混合时展示，过期/缺留存不刷屏。 */
function kronosReference(run: MonitorAgentRun | null): KronosReference | null {
  const reference = (run?.ohlc as { optimizer?: { kronos_reference?: KronosReference } } | null)
    ?.optimizer?.kronos_reference;
  return reference && reference.applied ? reference : null;
}

function describe(output: MonitorAgentOutput | null): string {
  if (!output) return '暂无结果';
  const parts = [STATUS_LABEL[output.status]];
  if (output.score != null) parts.push(`分数 ${output.score.toFixed(0)}`);
  parts.push(BIAS_LABEL[output.bias] ?? output.bias);
  return parts.join(' · ');
}

function FeatureList({ features }: { features: Record<string, unknown> }) {
  const entries = Object.entries(features).filter(([, value]) => (
    typeof value === 'number' || typeof value === 'string' || typeof value === 'boolean'
  ));
  if (entries.length === 0) return null;
  return (
    <dl className="grid grid-cols-2 gap-x-3 gap-y-1 sm:grid-cols-3">
      {entries.map(([key, value]) => (
        <div key={key} className="flex items-baseline justify-between gap-2 border-b border-border/40 pb-0.5">
          <dt className="truncate text-caption text-muted-foreground">{key}</dt>
          <dd className="font-mono text-caption text-foreground">
            {typeof value === 'number' ? Number(value.toFixed(4)) : String(value)}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function DebugDetail({
  debug,
  loading,
  onClose,
}: {
  debug: MonitorAgentDebug;
  loading: boolean;
  onClose: () => void;
}) {
  const { agent } = debug;
  return (
    <div className="mt-2 rounded-lg border border-border/60 bg-background/70 p-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-labelToken font-semibold text-foreground">
          {uiText('auto.components.1570')} {agent.label}
          <span className="ml-1 font-mono text-caption text-muted-foreground">{agent.key}</span>
        </span>
        <span className="text-caption text-muted-foreground">{describe(agent)}</span>
        <span className="text-caption text-muted-foreground">
          {uiText('auto.components.270')} {agent.confidence.toFixed(2)} {uiText('auto.components.1571')} {agent.elapsedMs.toFixed(0)}ms
        </span>
        {loading ? <span className="text-caption text-amber-500">{uiText('auto.components.1572')}</span> : null}
        <button
          type="button"
          onClick={onClose}
          className="ml-auto rounded border border-border/60 px-1.5 py-0.5 text-caption text-muted-foreground hover:text-foreground"
        >
          {uiText('auto.components.207')}
        </button>
      </div>

      {agent.notes.length > 0 ? (
        <ul className="mt-1.5 space-y-0.5 text-caption text-muted-foreground">
          {agent.notes.map((note) => (
            <li key={note}>· {note}</li>
          ))}
        </ul>
      ) : null}

      {agent.error ? (
        <p className="mt-1.5 text-caption text-rose-500">{uiText('auto.components.1573')}{agent.error}</p>
      ) : null}

      <div className="mt-2">
        <p className="mb-1 text-caption font-semibold text-muted-foreground">{uiText('auto.components.1574')}</p>
        <FeatureList features={agent.features} />
      </div>

      <details className="mt-2">
        <summary className="cursor-pointer text-caption font-semibold text-muted-foreground">
          {uiText('auto.components.1575')}
        </summary>
        <pre className="mt-1 max-h-52 overflow-auto rounded bg-muted/60 p-2 text-caption leading-snug text-foreground">
{JSON.stringify(agent.payload, null, 2)}
        </pre>
      </details>

      <p className="mt-2 text-caption text-muted-foreground">
        {uiText('auto.components.1576')}{debug.trace.map((item) => `${item.label}(${STATUS_LABEL[item.status]})`).join(' → ')}
      </p>
    </div>
  );
}

/**
 * 盯盘大屏的 Agent 控制台：10 个单元的状态、独立启停与单单元调试。
 *
 * 交互约定：
 * - 点击单元名称 → 只跑该单元及其上游依赖，展开特征 / payload / 轨迹；
 * - 「停用 / 启用」按钮切换该单元参与链路，后端会立即失效缓存并重算；
 * - 全部状态直接来自后端，不在前端推测。
 */
export function AgentSkillConsole({
  run,
  debug,
  loading,
  debugLoading,
  error,
  disabled,
  onRefresh,
  onToggle,
  onDebug,
  onClearDebug,
}: AgentSkillConsoleProps) {
  const [open, setOpen] = useState(false);
  const agents: MonitorAgentOutput[] = run?.agents ?? [];
  const contributions = ohlcContributionMap(run);
  const kronos = kronosReference(run);
  const summary = run?.summary ?? null;
  const overall = summary?.overall ?? 'unavailable';
  const overallLabel = disabled ? '已整体停用' : OVERALL_LABEL[overall];
  const overallDot = disabled ? 'bg-slate-400' : OVERALL_DOT[overall];

  const headline = disabled
    ? 'Agent 模块已按配置停用'
    : summary
      ? `${summary.ok}/${summary.total} 正常 · 共识 ${scoreText(summary.score)} · ${BIAS_LABEL[summary.bias] ?? summary.bias}`
      : loading ? '加载中…' : '暂无链路结果';

  const ohlc = run?.ohlc as Record<string, unknown> | null;
  const forecastText = ohlc && typeof ohlc.close === 'number'
    ? `OHLC ${Number(ohlc.open).toFixed(2)}/${Number(ohlc.high).toFixed(2)}/${Number(ohlc.low).toFixed(2)}/${Number(ohlc.close).toFixed(2)}`
    : null;

  return (
    <section
      aria-label={uiText('auto.components.1577')}
      className="border-t border-border/50 bg-card/60 px-3 py-1.5 text-xs"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((prev) => !prev)}
          className="inline-flex items-center gap-1.5 font-semibold text-foreground"
        >
          <span className={`h-1.5 w-1.5 rounded-full ${overallDot}`} />
          {uiText('auto.components.1578')}
          <span className="font-normal text-muted-foreground">{headline}</span>
          <span aria-hidden className="text-caption text-muted-foreground">{open ? '▲' : '▼'}</span>
        </button>

        {run ? (
          <span className={`text-caption ${overall === 'ok' ? 'text-emerald-600 dark:text-emerald-400' : overall === 'blocked' ? 'text-rose-500' : 'text-amber-600 dark:text-amber-400'}`}>
            {overallLabel}
            {summary?.verdict ? ` · 校验 ${summary.verdict}` : ''}
          </span>
        ) : null}

        {forecastText ? (
          <span className="font-mono text-caption text-muted-foreground">{forecastText}</span>
        ) : null}

        <span className="ml-auto inline-flex items-center gap-2">
          {error ? (
            <Tooltip content={error} side="top">
              <span className="max-w-[240px] truncate text-caption text-rose-500">{error}</span>
            </Tooltip>
          ) : null}
          <button
            type="button"
            disabled={disabled || loading}
            onClick={() => onRefresh(true)}
            className="rounded border border-border/60 px-1.5 py-0.5 text-caption text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
          >
            {uiText('auto.components.547')}
          </button>
        </span>
      </div>

      {open ? (
        <>
          <div className="mt-2 grid grid-cols-2 gap-1.5 sm:grid-cols-3 lg:grid-cols-5">
            {agents.map((agent) => {
              const descriptor = run?.registry.find((item) => item.key === agent.key);
              const enabled = descriptor?.enabled ?? agent.status !== 'skipped';
              const contribution = contributions.get(agent.key);
              return (
                <div
                  key={agent.key}
                  className="flex flex-wrap items-center gap-1 rounded-md border border-border/60 bg-background/60 px-1.5 py-1"
                >
                  <button
                    type="button"
                    onClick={() => onDebug(agent.key)}
                    disabled={disabled}
                    className="flex min-w-0 flex-1 items-center gap-1.5 text-left disabled:opacity-40"
                    aria-label={`运行 ${agent.label}（自动带上游依赖）`}
                  >
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${STATUS_DOT[agent.status]}`} />
                    <span className="truncate text-labelToken font-medium text-foreground">{agent.label}</span>
                    <span className="ml-auto shrink-0 font-mono text-caption text-muted-foreground">
                      {scoreText(agent.score)}
                    </span>
                  </button>
                  <button
                    type="button"
                    aria-pressed={enabled}
                    aria-label={`${agent.label}${enabled ? uiText('auto.components.2569') : uiText('auto.components.2570')}`}
                    onClick={() => onToggle(agent.key, !enabled)}
                    disabled={disabled}
                    className={`shrink-0 rounded px-1 py-0.5 text-caption transition-colors disabled:opacity-40 ${
                      enabled
                        ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                        : 'bg-slate-500/15 text-slate-600 dark:text-slate-300'
                    }`}
                  >
                    {enabled ? '点击停用' : '点击启用'}
                  </button>
                  {contribution ? (
                    <div
                      className="w-full pl-3 font-mono text-microToken text-muted-foreground"
                      data-tooltip={`票权占比 ${(contribution.weight_share * 100).toFixed(1)}%，对收盘漂移（65% 倾向通道）的贡献`}
                    >
                      票权 {(contribution.weight_share * 100).toFixed(0)}% · 对OHLC {driftText(contribution.drift_pct)}
                    </div>
                  ) : null}
                  {agent.key === 'ohlc' && kronos ? (
                    <div
                      className="w-full pl-3 font-mono text-microToken text-muted-foreground"
                      data-tooltip={`Kronos 台账目标日 ${kronos.target_date ?? '--'}，按 ${(kronos.weight * 100).toFixed(0)}% 权重与多单元集成漂移混合`}
                    >
                      Kronos 校准 {driftText(kronos.change_pct ?? 0)} · 权重 {(kronos.weight * 100).toFixed(0)}%
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>

          {agents.length === 0 ? (
            <p className="mt-2 text-caption text-muted-foreground">
              {disabled ? uiText('auto.components.1581') : uiText('auto.components.1582')}
            </p>
          ) : null}

          {debug ? (
            <DebugDetail debug={debug} loading={debugLoading} onClose={onClearDebug} />
          ) : null}
        </>
      ) : null}
    </section>
  );
}
