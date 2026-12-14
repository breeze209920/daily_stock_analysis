import { useCallback, useEffect, useRef, useState } from 'react';

import {
  acceptanceApi,
  type AcceptanceLevel,
  type AcceptanceModuleStatus,
  type AcceptanceRepairAction,
  type AcceptanceStatus,
} from '../../api/acceptance';
import { Tooltip } from '../common';
import { uiText } from '../../i18n/translate';

/** 轮询间隔：自检/修复由后端调度推进，前端只负责展示最新结论。 */
const POLL_MS = 60_000;
/** 人工触发后，后台一轮可能仍在跑；先短延迟回看一次，再由常规轮询接管。 */
const TRIGGER_FOLLOW_UP_MS = 5_000;

const LEVEL_LABEL: Record<AcceptanceLevel, string> = {
  ok: '通过',
  warn: '告警',
  fail: '未通过',
};

const LEVEL_DOT: Record<AcceptanceLevel, string> = {
  ok: 'bg-emerald-500',
  warn: 'bg-amber-500',
  fail: 'bg-rose-500',
};

const LEVEL_TEXT: Record<AcceptanceLevel, string> = {
  ok: 'text-emerald-600 dark:text-emerald-400',
  warn: 'text-amber-600 dark:text-amber-400',
  fail: 'text-rose-500',
};

function formatPct(value: unknown): string {
  return typeof value === 'number' && Number.isFinite(value) ? `${value.toFixed(1)}%` : '—';
}

function formatNumber(value: unknown): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toLocaleString('zh-CN') : '—';
}

/** 每个模块只挑与「对外数据是否可用」直接相关的指标，避免把内部字段铺满一屏。 */
function metricPairs(module: string, metrics: Record<string, unknown>): Array<[string, string]> {
  const get = (key: string) => metrics[key];
  if (module === 'market_ledger') {
    return [
      ['目标日', typeof get('targetDate') === 'string' ? String(get('targetDate')) : '—'],
      ['行数', formatNumber(get('rows'))],
      ['核验率', formatPct(get('verifiedPct'))],
      ['产物覆盖', formatPct(get('syncPct'))],
    ];
  }
  return [
    ['目标日', typeof get('targetDate') === 'string' ? String(get('targetDate')) : '—'],
    ['标的数', formatNumber(get('items'))],
    ['覆盖率', formatPct(get('coveragePct'))],
    ['失败/降级', `${formatNumber(get('failed'))} / ${formatNumber(get('degraded'))}`],
  ];
}

function RepairList({ repairs }: { repairs: AcceptanceRepairAction[] }) {
  if (repairs.length === 0) return null;
  return (
    <ul className="mt-1 space-y-0.5">
      {repairs.map((item, index) => (
        <li
          key={`${item.action}-${item.key}-${index}`}
          className="flex items-baseline gap-1.5 text-caption"
        >
          <span
            className={`shrink-0 font-mono ${
              item.skipped
                ? 'text-muted-foreground'
                : item.ok
                  ? 'text-emerald-600 dark:text-emerald-400'
                  : 'text-rose-500'
            }`}
          >
            {item.skipped ? uiText('auto.components.1552') : item.ok ? uiText('auto.components.1553') : uiText('auto.components.1554')}
          </span>
          <span className="shrink-0 text-foreground">{item.action}</span>
          <Tooltip content={item.detail} side="top" className="min-w-0">
            <span className="min-w-0 truncate text-muted-foreground">{item.detail}</span>
          </Tooltip>
        </li>
      ))}
    </ul>
  );
}

function ModuleCard({ module }: { module: AcceptanceModuleStatus }) {
  const problems = module.checks.filter((item) => item.level !== 'ok');
  const badgeClass =
    module.status === 'ok'
      ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
      : module.status === 'warn'
        ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
        : 'bg-rose-500/15 text-rose-700 dark:text-rose-300';

  return (
    <div className="rounded-lg border border-border/60 bg-background/60 p-2">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className={`h-1.5 w-1.5 rounded-full ${LEVEL_DOT[module.status]}`} />
        <span className="text-labelToken font-semibold text-foreground">{module.label}</span>
        <Tooltip content={module.summary} side="top">
          <span
            className={`rounded px-1 py-0.5 font-mono text-caption ${badgeClass}`}
            aria-label={`${module.label} 验收 ${module.passed}/${module.total}`}
          >
            {module.passed}/{module.total}
          </span>
        </Tooltip>
        <span className={`text-caption ${LEVEL_TEXT[module.status]}`}>{LEVEL_LABEL[module.status]}</span>
        {module.running ? (
          <span className="text-caption text-amber-600 dark:text-amber-400">{uiText('auto.components.1555')}</span>
        ) : null}
        <span className="ml-auto font-mono text-caption text-muted-foreground">
          {module.lastRunAt ?? module.checkedAt}
        </span>
      </div>

      <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5">
        {metricPairs(module.module, module.metrics).map(([label, value]) => (
          <span key={label} className="text-caption text-muted-foreground">
            {label} <span className="font-mono text-foreground">{value}</span>
          </span>
        ))}
      </div>

      {problems.length > 0 ? (
        <ul className="mt-1.5 space-y-0.5">
          {problems.map((item) => (
            <li key={item.key} className="text-caption leading-snug">
              <span className={`font-semibold ${LEVEL_TEXT[item.level]}`}>
                [{LEVEL_LABEL[item.level]}]
              </span>{' '}
              <span className="text-foreground">{item.label}</span>
              <span className="text-muted-foreground"> · {item.detail}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-1.5 text-caption text-emerald-600 dark:text-emerald-400">
          {uiText('auto.components.1556')}
        </p>
      )}

      {module.repairs && module.repairs.length > 0 ? (
        <div className="mt-1.5">
          <p className="text-caption font-semibold text-muted-foreground">{uiText('auto.components.1557')}</p>
          <RepairList repairs={module.repairs} />
        </div>
      ) : problems.length > 0 ? (
        <p className="mt-1.5 text-caption text-muted-foreground">
          {uiText('auto.components.1558')}
        </p>
      ) : null}
    </div>
  );
}

/**
 * 盯盘大屏的「模块自动验收」状态区。
 *
 * 展示规范与 AGENT 控制台一致：状态点 + `X/10` 徽标 + 折叠明细；折叠态只留一行
 * 结论（两模块各自通过项数），展开后给出缺失项明细、异常问题清单与最近一轮修复动作。
 * 数据全部来自后端自检/修复闭环，前端不做推测。
 */
export function AcceptanceConsole() {
  const [status, setStatus] = useState<AcceptanceStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [triggering, setTriggering] = useState(false);
  const [open, setOpen] = useState(false);
  const followUpTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** 组件卸载后丢弃回包；轮询与手动刷新共用同一份在途锁，避免并发覆盖。 */
  const aliveRef = useRef(true);
  const inFlightRef = useRef(false);

  const refresh = useCallback(async () => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      const next = await acceptanceApi.getStatus();
      if (!aliveRef.current) return;
      setStatus(next);
      setError(null);
    } catch (exc) {
      if (!aliveRef.current) return;
      setError(exc instanceof Error ? exc.message : '验收状态读取失败');
    } finally {
      inFlightRef.current = false;
    }
  }, []);

  useEffect(() => {
    aliveRef.current = true;
    void (async () => {
      await refresh();
      if (aliveRef.current) setLoading(false);
    })();
    // 页面不可见时不轮询；切回可见后由下一轮计时器自然补齐。
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      void refresh();
    }, POLL_MS);
    return () => {
      aliveRef.current = false;
      window.clearInterval(timer);
      if (followUpTimer.current) clearTimeout(followUpTimer.current);
    };
  }, [refresh]);

  const handleRun = useCallback(async () => {
    setTriggering(true);
    try {
      await acceptanceApi.run('all');
      setError(null);
      followUpTimer.current = setTimeout(() => void refresh(), TRIGGER_FOLLOW_UP_MS);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : '触发验收失败');
    } finally {
      setTriggering(false);
    }
  }, [refresh]);

  const modules = status?.modules ?? [];
  const disabled = status ? !status.scheduler.enabled : false;
  const busy = triggering || loading || (status?.running.length ?? 0) > 0;
  const overallLevel: AcceptanceLevel | null =
    modules.length === 0
      ? null
      : modules.some((item) => item.status === 'fail')
        ? 'fail'
        : modules.some((item) => item.status === 'warn')
          ? 'warn'
          : 'ok';

  const headline = disabled
    ? '自动验收已按配置关闭'
    : modules.length > 0
      ? modules.map((item) => `${item.label} ${item.passed}/${item.total}`).join(' · ')
      : loading
        ? '加载中…'
        : '暂无验收结论';

  return (
    <section
      aria-label={uiText('auto.components.1559')}
      className="border-t border-border/50 bg-card/60 px-3 py-1.5 text-xs"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((prev) => !prev)}
          className="inline-flex items-center gap-1.5 font-semibold text-foreground"
        >
          <span className={`h-1.5 w-1.5 rounded-full ${overallLevel ? LEVEL_DOT[overallLevel] : 'bg-slate-400'}`} />
          {uiText('auto.components.1560')}
          <span className="font-normal text-muted-foreground">{headline}</span>
          <span aria-hidden className="text-caption text-muted-foreground">{open ? '▲' : '▼'}</span>
        </button>

        {status ? (
          <span className="text-caption text-muted-foreground">
            {disabled
              ? 'ACCEPTANCE_ENABLED=false'
              : `每 ${status.scheduler.tickSeconds ?? '—'}s 一轮${status.scheduler.alive ? '' : ' ' + uiText('auto.components.1561')}`}
            {' ' + uiText('auto.components.1562') + ' '}
            {status.checkedAt}
          </span>
        ) : null}

        <span className="ml-auto inline-flex items-center gap-2">
          {error ? (
            <Tooltip content={error} side="top">
              <span className="max-w-[240px] truncate text-caption text-rose-500">{error}</span>
            </Tooltip>
          ) : null}
          <button
            type="button"
            disabled={busy}
            onClick={() => void refresh()}
            className="rounded border border-border/60 px-1.5 py-0.5 text-caption text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
          >
            {uiText('auto.components.547')}
          </button>
          <button
            type="button"
            disabled={busy || disabled}
            onClick={() => void handleRun()}
            className="rounded border border-border/60 px-1.5 py-0.5 text-caption text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
          >
            {triggering || (status?.running.length ?? 0) > 0 ? uiText('auto.components.1563') : uiText('auto.components.1564')}
          </button>
        </span>
      </div>

      {open ? (
        <div className="mt-2 grid grid-cols-1 gap-1.5 md:grid-cols-2">
          {modules.map((item) => (
            <ModuleCard key={item.module} module={item} />
          ))}
          {modules.length === 0 ? (
            <p className="text-caption text-muted-foreground">
              {disabled
                ? uiText('auto.components.1565')
                : uiText('auto.components.1566')}
            </p>
          ) : null}
        </div>
      ) : null}

      {open && status ? (
        <div className="mt-2 flex flex-wrap gap-x-3 text-caption text-muted-foreground">
          <span>{uiText('auto.components.1567')} <span className="font-mono text-foreground">{status.auditDir}</span></span>
          <span>{modules.some((item) => (item.repairs?.length ?? 0) > 0) ? uiText('auto.components.1568') : uiText('auto.components.1569')}</span>
        </div>
      ) : null}
    </section>
  );
}
