import type React from 'react';
import { Fragment, useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  BarChart3,
  ChevronDown,
  ChevronUp,
  Download,
  RefreshCw,
  ScrollText,
  ShieldCheck,
} from 'lucide-react';
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { simApi } from '../../api/sim';
import type { SimAutoLog } from '../../types/sim';
import { formatDateTime, formatDateTimeIntl, formatNumber } from '../../utils/format';
import { Button } from '../common/Button';
import { InlineAlert } from '../common/InlineAlert';
import { Select } from '../common/Select';
import { Tag } from '../common/Tag';
import { Cell, DataTable, Row, SimMetricStrip, SimSection } from './shared';
import { SymbolLink } from './SymbolLink';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

interface SimLogsPanelProps {
  accountId: number | null;
  refreshToken: number;
}

const TRIGGER_OPTIONS = [
  { value: '', label: '全部触发' },
  { value: 'scheduler', label: '定时盯盘' },
  { value: 'start', label: '启动补跑' },
  { value: 'manual', label: '手动运行' },
];

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'completed', label: '完整完成' },
  { value: 'partial', label: '部分失败' },
  { value: 'failed', label: '整轮失败' },
];

const TRIGGER_LABEL: Record<string, string> = {
  scheduler: '定时盯盘',
  start: '启动补跑',
  manual: '手动运行',
};

const statusVariant = (status: string): 'success' | 'warning' | 'danger' => {
  if (status === 'completed') return 'success';
  if (status === 'partial') return 'warning';
  return 'danger';
};

interface SignalDecisionStats {
  entryPassed: number;
  entryBlocked: number;
  exitTriggered: number;
}

const signalDecisionStats = (signals: SimAutoLog['signals']): SignalDecisionStats => {
  let entryPassed = 0;
  let entryBlocked = 0;
  let exitTriggered = 0;
  signals.forEach((signal) => {
    const indicators = signal.indicators ?? {};
    const entry = (indicators.entry_timing ?? {}) as Record<string, unknown>;
    const exit = (indicators.exit_decision ?? {}) as Record<string, unknown>;
    if (entry.passed === true) entryPassed += 1;
    if (entry.blocked === true) entryBlocked += 1;
    if (exit.triggered === true) exitTriggered += 1;
  });
  return { entryPassed, entryBlocked, exitTriggered };
};

const exportLogs = (logs: SimAutoLog[]) => {
  const escape = (value: unknown) => `"${String(value ?? '').replace(/"/g, '""')}"`;
  const rows = logs.map((log) => {
    const decisions = signalDecisionStats(log.signals);
    return [
      log.createdAt,
      TRIGGER_LABEL[log.trigger] ?? log.trigger,
      log.status,
      log.tradeDate,
      log.universeSize,
      log.candidateCount,
      log.signalCount,
      decisions.entryPassed,
      decisions.entryBlocked,
      decisions.exitTriggered,
      log.executedCount,
      log.filledCount,
      log.errorCount,
      log.summary,
    ];
  });
  const csv = [
    ['时间', '触发', '状态', '快照日期', '全市场', '候选', '信号', '买点通过', '买点拦截', '风控卖出', '委托', '成交', '失败', '摘要'],
    ...rows,
  ].map((row) => row.map(escape).join(',')).join('\n');
  const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = '自动量化操盘日志.csv';
  link.click();
  URL.revokeObjectURL(url);
};

export const SimLogsPanel: React.FC<SimLogsPanelProps> = ({ accountId, refreshToken }) => {
  const [logs, setLogs] = useState<SimAutoLog[]>([]);
  const [trigger, setTrigger] = useState('');
  const [status, setStatus] = useState('');
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accountId) {
      setLogs([]);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setLogs(await simApi.listAutoLogs(accountId, {
        limit: 200,
        status,
        trigger,
      }));
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : '自动操盘日志加载失败');
    } finally {
      setBusy(false);
    }
  }, [accountId, status, trigger]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void load();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [load, refreshToken]);

  const summary = useMemo(() => {
    const totalCandidates = logs.reduce((total, item) => total + item.candidateCount, 0);
    const totalSignals = logs.reduce((total, item) => total + item.signalCount, 0);
    const totalFilled = logs.reduce((total, item) => total + item.filledCount, 0);
    const totalErrors = logs.reduce((total, item) => total + item.errorCount, 0);
    const completeRuns = logs.filter((item) => item.status === 'completed').length;
    return {
      totalCandidates,
      totalSignals,
      totalFilled,
      totalErrors,
      completeRate: logs.length ? (completeRuns / logs.length) * 100 : 0,
      executionRate: totalSignals ? (totalFilled / totalSignals) * 100 : 0,
    };
  }, [logs]);

  const chartData = useMemo(
    () => logs.slice(0, 40).reverse().map((log) => ({
      time: formatDateTimeIntl(log.createdAt, {
        fields: {
          month: '2-digit',
          day: '2-digit',
          hour: '2-digit',
          minute: '2-digit',
          timeZone: 'Asia/Shanghai',
        },
        empty: '',
      }),
      candidates: log.candidateCount,
      signals: log.signalCount,
      filled: log.filledCount,
      errors: log.errorCount,
    })),
    [logs],
  );

  if (!accountId) {
    return <InlineAlert variant="info" message="请先在「资金管理」中确认模拟账户。" />;
  }

  return (
    <div className="flex flex-col gap-4">
      {error ? <InlineAlert variant="danger" message={error} /> : null}

      <SimMetricStrip
        metrics={[
          {
            label: '日志轮次',
            value: logs.length,
            hint: `完整完成率 ${summary.completeRate.toFixed(1)}%`,
            tone: 'primary',
          },
          {
            label: '量化候选',
            value: summary.totalCandidates,
            hint: `信号 ${summary.totalSignals} 条`,
          },
          {
            label: '自动成交',
            value: summary.totalFilled,
            hint: `信号转化 ${summary.executionRate.toFixed(1)}%`,
          },
          {
            label: '失败项',
            value: summary.totalErrors,
            hint: '取数、风控或下单失败',
            tone: summary.totalErrors ? 'warning' : 'default',
          },
        ]}
      />

      <SimSection
        title={uiText('auto.components.2315')}
        subtitle={uiText('auto.components.2316')}
        icon={ScrollText}
        actions={
          <Button size="sm" variant="ghost" onClick={() => exportLogs(logs)} disabled={!logs.length}>
            <Download className="h-4 w-4" />
            导出日志
          </Button>
        }
      >
        <div className="mb-3 flex flex-wrap items-end gap-2">
          <Select
            label={uiText('auto.components.2317')}
            value={trigger}
            onChange={setTrigger}
            options={TRIGGER_OPTIONS}
          />
          <Select
            label={uiText('auto.components.2318')}
            value={status}
            onChange={setStatus}
            options={STATUS_OPTIONS}
          />
          <Button size="sm" variant="secondary" onClick={() => void load()} isLoading={busy}>
            <RefreshCw className="h-4 w-4" />
            {uiText('auto.components.547')}
          </Button>
          <span className="ml-auto self-center text-xs text-muted-text">{uiText('auto.components.2319')}</span>
        </div>

        {chartData.length ? (
          <div className="mb-4 h-52 w-full rounded-lg border border-border/50 bg-background/25 p-2">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={chartData} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="hsla(var(--border),0.5)" vertical={false} />
                <XAxis dataKey="time" tick={{ fontSize: 10 }} minTickGap={30} />
                <YAxis tick={{ fontSize: 10 }} width={44} allowDecimals={false} />
                <Tooltip
                  formatter={(value, name) => {
                    const labels: Record<string, string> = {
                      candidates: '候选',
                      signals: '信号',
                      filled: '成交',
                      errors: '失败',
                    };
                    return [Number(value), labels[String(name)] ?? String(name)];
                  }}
                />
                <Bar dataKey="candidates" fill={palette('cyan-12')} opacity={0.65} radius={[3, 3, 0, 0]} />
                <Bar dataKey="signals" fill={palette('orange-05')} opacity={0.72} radius={[3, 3, 0, 0]} />
                <Line type="monotone" dataKey="filled" stroke={palette('red-09')} strokeWidth={2} dot={false} />
                <Line type="monotone" dataKey="errors" stroke={palette('green-05')} strokeWidth={1.5} dot={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="rounded-lg border border-dashed border-border/60 bg-background/20 px-4 py-10 text-center">
            <p className="text-sm font-medium text-foreground">{uiText('auto.components.2320')}</p>
            <p className="mt-1 text-xs text-secondary-text">
              {uiText('auto.components.2321')}
            </p>
          </div>
        )}

        {logs.length ? (
          <DataTable
            head={['时间', '触发 / 状态', '快照', '候选', '信号', '决策命中', '委托', '成交', '失败', '本轮摘要', '']}
            minWidthClass="min-w-[1180px]"
          >
            {logs.map((log) => {
              const expanded = expandedId === log.id;
              const decisions = signalDecisionStats(log.signals);
              return (
                <Fragment key={log.id}>
                  <Row
                    className="cursor-pointer"
                  >
                    <Cell className="text-secondary-text">{formatDateTime(log.createdAt)}</Cell>
                    <Cell>
                      <div className="flex items-center gap-1.5">
                        <Tag color="processing">{TRIGGER_LABEL[log.trigger] ?? log.trigger}</Tag>
                        <Tag color={statusVariant(log.status)}>{log.status}</Tag>
                      </div>
                    </Cell>
                    <Cell className="text-secondary-text">{log.tradeDate || '-'}</Cell>
                    <Cell>{log.candidateCount}</Cell>
                    <Cell>{log.signalCount}</Cell>
                    <Cell className="text-secondary-text">
                      {uiText('auto.components.576')} {decisions.entryPassed} {uiText('auto.components.2322')} {decisions.entryBlocked}
                      {decisions.exitTriggered ? ` · 卖出 ${decisions.exitTriggered}` : ''}
                    </Cell>
                    <Cell>{log.executedCount}</Cell>
                    <Cell className={log.filledCount ? 'text-danger' : ''}>{log.filledCount}</Cell>
                    <Cell className={log.errorCount ? 'text-warning' : 'text-secondary-text'}>
                      {log.errorCount}
                    </Cell>
                    <Cell className="max-w-[360px] truncate text-secondary-text">{log.summary}</Cell>
                    <Cell>
                      <button
                        type="button"
                        onClick={() => setExpandedId(expanded ? null : log.id)}
                        className="inline-flex items-center gap-1 rounded-md border border-border/60 px-2 py-1 text-xs text-secondary-text hover:text-foreground"
                        aria-expanded={expanded}
                      >
                        {expanded ? uiText('auto.components.102') : uiText('auto.components.2323')}
                        {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                      </button>
                    </Cell>
                  </Row>
                  {expanded ? (
                    <tr className="border-t border-border/40 bg-background/35">
                      <td colSpan={11} className="px-4 py-4">
                        <div className="grid gap-4 xl:grid-cols-2">
                          <section className="rounded-lg border border-border/50 p-3">
                            <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
                              <BarChart3 className="h-4 w-4 text-cyan" />
                              {uiText('auto.components.2324')}
                            </div>
                            {log.candidates.length ? (
                              <div className="mt-3 flex flex-wrap gap-2">
                                {log.candidates.map((candidate) => (
                                  <div
                                    key={candidate.code}
                                    className="rounded-lg border border-border/50 bg-card/60 px-2.5 py-2 text-xs"
                                  >
                                    <div className="flex items-center gap-2">
                                      <SymbolLink code={candidate.code} name={candidate.name} />
                                      <span className="text-secondary-text">{candidate.name}</span>
                                      <Tag color={(candidate.entryScore ?? 0) >= 75 ? 'success' : (candidate.entryScore ?? 0) >= 55 ? 'processing' : 'default'}>
                                        {uiText('auto.components.2325')} {(candidate.entryScore ?? 0).toFixed(1)}
                                      </Tag>
                                    </div>
                                    <div className="mt-1 text-caption text-muted-text">
                                      {uiText('auto.components.556')} {formatNumber(candidate.probabilityPct, 1)}{uiText('auto.components.2326')}{' '}
                                      {formatNumber(candidate.riskRewardRatio, 2)} {uiText('auto.components.2327')}{' '}
                                      {formatNumber(candidate.trendScore, 1)}
                                    </div>
                                  </div>
                                ))}
                              </div>
                            ) : (
                              <p className="mt-2 text-xs text-secondary-text">{uiText('auto.components.2328')}</p>
                            )}
                          </section>

                          <section className="rounded-lg border border-border/50 p-3">
                            <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
                              <Activity className="h-4 w-4 text-amber-500" />
                              {uiText('auto.components.2329')}
                            </div>
                            {log.signals.length ? (
                              <ul className="mt-2 divide-y divide-border/40">
                                {log.signals.map((signal) => {
                                  const entry = (signal.indicators?.entry_timing ?? {}) as Record<string, unknown>;
                                  const exit = (signal.indicators?.exit_decision ?? {}) as Record<string, unknown>;
                                  const blockers = Array.isArray(entry.blockers)
                                    ? entry.blockers.map(String).join('；')
                                    : '';
                                  return (
                                    <li
                                      key={`${signal.id}-${signal.symbol}-${signal.action}`}
                                      className="flex flex-wrap items-start justify-between gap-2 py-2 text-xs"
                                    >
                                      <span className="min-w-0 flex-1">
                                        <span className="inline-flex flex-wrap items-center gap-1.5">
                                          <SymbolLink code={signal.symbol} />
                                          <Tag color={signal.action === 'buy' ? 'red' : signal.action === 'sell' ? 'green' : 'default'}>
                                            {signal.action}
                                          </Tag>
                                          {entry.entry_score !== undefined ? (
                                            <Tag color={entry.passed === true ? 'success' : 'default'}>
                                              {uiText('auto.components.2325')} {Number(entry.entry_score).toFixed(1)}
                                            </Tag>
                                          ) : null}
                                          {exit.triggered === true ? (
                                            <Tag color="warning">{String(exit.condition || uiText('auto.components.2213'))}</Tag>
                                          ) : null}
                                        </span>
                                        <span className="mt-1 block text-secondary-text">{signal.reason}</span>
                                        {blockers ? (
                                          <span className="mt-1 block text-caption text-muted-text">
                                            {uiText('auto.components.2330')}{blockers}
                                          </span>
                                        ) : null}
                                      </span>
                                      <span className="shrink-0 text-muted-text">
                                        {formatNumber(signal.quantity, 0)} @ {formatNumber(signal.price)}
                                      </span>
                                    </li>
                                  );
                                })}
                              </ul>
                            ) : (
                              <p className="mt-2 text-xs text-secondary-text">{uiText('auto.components.2331')}</p>
                            )}
                          </section>

                          <section className="rounded-lg border border-border/50 p-3">
                            <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
                              <ShieldCheck className="h-4 w-4 text-success" />
                              {uiText('auto.components.2332')}
                            </div>
                            <div className="mt-2 grid grid-cols-2 gap-2 text-xs text-secondary-text">
                              <span>{uiText('auto.components.2333')} {log.executedCount} {uiText('auto.components.684')}</span>
                              <span>{uiText('auto.components.695')} {log.filledCount} {uiText('auto.components.684')}</span>
                              <span>{uiText('auto.components.2215')} {decisions.entryPassed} {uiText('auto.components.566')}</span>
                              <span>{uiText('auto.components.2334')} {decisions.entryBlocked} {uiText('auto.components.566')}</span>
                              <span>{uiText('auto.components.2213')} {decisions.exitTriggered} {uiText('auto.components.566')}</span>
                              <span>{uiText('auto.components.2335')} {log.t0Opened} {uiText('auto.components.444')}</span>
                              <span>{uiText('auto.components.2336')} {log.t0Closed} {uiText('auto.components.444')}</span>
                            </div>
                            {log.t0Summary ? (
                              <p className="mt-2 text-xs leading-5 text-secondary-text">{log.t0Summary}</p>
                            ) : null}
                          </section>

                          <section className="rounded-lg border border-border/50 p-3">
                            <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
                              <Activity className="h-4 w-4 text-warning" />
                              {uiText('auto.components.2337')}
                            </div>
                            {log.errors.length ? (
                              <ul className="mt-2 space-y-1.5 text-xs text-secondary-text">
                                {log.errors.map((item, index) => (
                                  <li key={`${log.id}-error-${index}`}>
                                    {String(item.symbol ?? '')} {String(item.error ?? item.message ?? JSON.stringify(item))}
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              <p className="mt-2 text-xs text-success">{uiText('auto.components.2338')}</p>
                            )}
                          </section>
                        </div>
                        <p className="mt-3 text-labelToken leading-5 text-muted-text">
                          {uiText('auto.components.2339')}
                        </p>
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              );
            })}
          </DataTable>
        ) : null}
      </SimSection>
    </div>
  );
};

export default SimLogsPanel;
