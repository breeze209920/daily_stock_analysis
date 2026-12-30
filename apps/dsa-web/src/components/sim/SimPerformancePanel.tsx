import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  Cell as ChartCell,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Activity, Download, RefreshCw, ShieldCheck, WalletCards } from 'lucide-react';
import { simApi } from '../../api/sim';
import { Button } from '../common/Button';
import { EmptyState } from '../common/EmptyState';
import { InlineAlert } from '../common/InlineAlert';
import { Input } from '../common/Input';
import { Select } from '../common/Select';
import { Tag } from '../common/Tag';
import { formatDateTime, formatDateTimeIntl, formatNumber } from '../../utils/format';
import type { SimExecutionComparison } from '../../api/sim';
import type {
  SimEquityCurve,
  SimEquityPoint,
  SimInterventionReport,
  SimPerformance,
  SimPosition,
  SimT0Overview,
  SimT0Record,
} from '../../types/sim';
import {
  Cell,
  DataTable,
  pnlClass,
  OrderStatusTag,
  Row,
  SideTag,
  SimMetricStrip,
  SimSection,
  SimSegmentedControl,
  type SimSegmentItem,
} from './shared';
import { SymbolLink } from './SymbolLink';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

interface SimPerformancePanelProps {
  accountId: number | null;
  refreshToken: number;
  /** 从「人机执行对比」钻取过来的标的：按该代码过滤运营明细 */
  focusSymbol?: string | null;
  /** 清除来自执行对比页签的标的过滤 */
  onClearFocusSymbol?: () => void;
  /** 跳转到「人机执行对比」页签（执行质量明细） */
  onOpenExecution?: () => void;
}

const fmtBp = (value: number | null | undefined): string =>
  value === null || value === undefined || Number.isNaN(value) ? '--' : value.toFixed(1);

const fmtSeconds = (value: number | null | undefined): string =>
  value === null || value === undefined || Number.isNaN(value) ? '--' : value.toFixed(1);

const fmtRate = (value: number | null | undefined): string =>
  value === null || value === undefined || Number.isNaN(value) ? '--' : `${(value * 100).toFixed(0)}%`;

const DIRECTION_LABEL: Record<string, string> = {
  sell_first: '先高抛后低吸',
  buy_first: '先低吸后高抛',
};

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'open', label: '进行中' },
  { value: 'closed', label: '已闭环' },
  { value: 'expired', label: '未闭环' },
];

const mean = (values: number[]): number =>
  values.reduce((total, value) => total + value, 0) / values.length;

const standardDeviation = (values: number[], average: number): number => {
  if (values.length < 2) return 0;
  return Math.sqrt(
    values.reduce((total, value) => total + (value - average) ** 2, 0)
    / values.length,
  );
};

const sortedEquityPoints = (items: SimEquityPoint[]): SimEquityPoint[] =>
  items
    .filter((item) => Number.isFinite(item.equity) && Boolean(item.capturedAt))
    .slice()
    .sort((left, right) =>
      new Date(left.capturedAt ?? '').getTime() - new Date(right.capturedAt ?? '').getTime(),
    );

/** 净值趋势：在权益线之外补充 MA5 / MA20 与 20 点波动带。 */
export const buildSimTrendSeries = (items: SimEquityPoint[]) => {
  const closes: number[] = [];
  return sortedEquityPoints(items).map((item) => {
    closes.push(item.equity);
    const ma5 = closes.length >= 5 ? mean(closes.slice(-5)) : null;
    let ma20: number | null = null;
    let upper: number | null = null;
    let lower: number | null = null;
    if (closes.length >= 20) {
      const recent = closes.slice(-20);
      ma20 = mean(recent);
      const deviation = standardDeviation(recent, ma20);
      upper = ma20 + deviation * 2;
      lower = ma20 - deviation * 2;
    }
    return {
      time: formatDateTimeIntl(item.capturedAt, {
        fields: {
          month: '2-digit',
          day: '2-digit',
          hour: '2-digit',
          minute: '2-digit',
          timeZone: 'Asia/Shanghai',
        },
        empty: '',
      }),
      equity: item.equity,
      ma5,
      ma20,
      upper,
      lower,
    };
  });
};

/** 日盈亏：每个北京时间自然日取最后净值，并与前一交易日末净值比较。 */
export const buildSimDailyPnl = (items: SimEquityPoint[]) => {
  const points = sortedEquityPoints(items);
  if (!points.length) return [];
  const lastByDay = new Map<string, { label: string; equity: number; initialCapital: number }>();
  points.forEach((item) => {
    const date = new Date(item.capturedAt ?? '');
    if (Number.isNaN(date.getTime())) return;
    const key = new Intl.DateTimeFormat('en-CA', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      timeZone: 'Asia/Shanghai',
    }).format(date);
    const label = new Intl.DateTimeFormat('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      timeZone: 'Asia/Shanghai',
    }).format(date);
    lastByDay.set(key, {
      label,
      equity: item.equity,
      initialCapital: item.initialCapital,
    });
  });
  const daily = Array.from(lastByDay.entries())
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([date, item]) => ({ date, ...item }));
  return daily.map((item, index) => {
    const previous = index === 0 ? item.initialCapital : daily[index - 1].equity;
    const pnl = item.equity - previous;
    return {
      date: item.label,
      fullDate: item.date,
      equity: item.equity,
      pnl,
      pnlPct: previous > 0 ? (pnl / previous) * 100 : 0,
    };
  });
};

/** 导出 CSV（带 BOM，Excel 打开不乱码） */
const exportCsv = (filename: string, headers: string[], rows: (string | number)[][]) => {
  const escape = (value: string | number | null | undefined) =>
    `"${String(value ?? '').replace(/"/g, '""')}"`;
  const csv = [headers, ...rows].map((row) => row.map(escape).join(',')).join('\n');
  const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
};

/** 做T 结果标签：进行中/未闭环如实展示，不做美化 */
const t0ResultMeta = (record: SimT0Record): { label: string; color: string } => {
  if (record.status === 'open') return { label: '进行中', color: 'processing' };
  if (record.status === 'expired') return { label: '未闭环', color: 'default' };
  if (record.result === 'success') return { label: '做T成功', color: 'success' };
  if (record.result === 'fail') return { label: '做T失败', color: 'error' };
  return { label: '持平', color: 'default' };
};

type PerformanceDetailTab = 'positions' | 't0' | 'intervention' | 'manual';

export const SimPerformancePanel: React.FC<SimPerformancePanelProps> = ({
  accountId,
  refreshToken,
  focusSymbol = null,
  onClearFocusSymbol,
  onOpenExecution,
}) => {
  const [curve, setCurve] = useState<SimEquityCurve | null>(null);
  const [performance, setPerformance] = useState<SimPerformance | null>(null);
  const [report, setReport] = useState<SimInterventionReport | null>(null);
  const [t0, setT0] = useState<SimT0Overview | null>(null);
  const [positions, setPositions] = useState<SimPosition[]>([]);
  const [executionSummary, setExecutionSummary] = useState<SimExecutionComparison | null>(null);
  const [t0Status, setT0Status] = useState('');
  const [t0Symbol, setT0Symbol] = useState('');
  const [t0Date, setT0Date] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [detailTab, setDetailTab] = useState<PerformanceDetailTab>('positions');

  const load = useCallback(async () => {
    if (!accountId) {
      setCurve(null);
      setPerformance(null);
      setReport(null);
      setT0(null);
      setPositions([]);
      return;
    }
    try {
      setBusy(true);
      setError(null);
      const [curveData, perfData, reportData, t0Data, positionRows] = await Promise.all([
        simApi.equityCurve(accountId, 500),
        simApi.performance(accountId),
        simApi.interventionReport(accountId, 100),
        simApi.listT0Records(accountId, { limit: 200 }),
        simApi.listPositions(accountId),
      ]);
      setCurve(curveData);
      setPerformance(perfData);
      setReport(reportData);
      setT0(t0Data);
      setPositions(positionRows);
    } catch (err) {
      setError(err instanceof Error ? err.message : '台帐数据加载失败');
    } finally {
      setBusy(false);
    }
  }, [accountId]);

  // 执行质量摘要：与「人机执行对比」页签同源（30 天窗口）。
  // 单独 try/catch：接口未部署或失败时静默隐藏摘要，不影响台帐主体。
  useEffect(() => {
    if (!accountId) {
      setExecutionSummary(null);
      return;
    }
    let cancelled = false;
    void simApi
      .executionComparison(accountId, { days: 30 })
      .then((data) => {
        if (!cancelled) setExecutionSummary(data);
      })
      .catch(() => {
        if (!cancelled) setExecutionSummary(null);
      });
    return () => {
      cancelled = true;
    };
  }, [accountId, refreshToken]);

  // 从执行对比钻取进来时，默认落到「人工记录」（按标的过滤后最有用的一栏）
  useEffect(() => {
    if (focusSymbol) setDetailTab('manual');
  }, [focusSymbol]);

  /** 仅按筛选条件重查 T 流水（不重拉全量台帐） */
  const filterT0 = useCallback(async () => {
    if (!accountId) return;
    try {
      setBusy(true);
      setError(null);
      setT0(await simApi.listT0Records(accountId, {
        tradeDate: t0Date || undefined,
        symbol: t0Symbol.trim() || undefined,
        status: t0Status || undefined,
        limit: 200,
      }));
    } catch (err) {
      setError(err instanceof Error ? err.message : '做T流水查询失败');
    } finally {
      setBusy(false);
    }
  }, [accountId, t0Date, t0Symbol, t0Status]);

  const runT0 = useCallback(async () => {
    if (!accountId) return;
    try {
      setBusy(true);
      setError(null);
      setT0(await simApi.runT0Now(accountId));
    } catch (err) {
      setError(err instanceof Error ? err.message : '执行做T失败');
    } finally {
      setBusy(false);
    }
  }, [accountId]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void load();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [load, refreshToken]);

  const metrics = useMemo(() => performance?.metrics ?? {}, [performance?.metrics]);
  const stats = useMemo(() => performance?.trades, [performance?.trades]);
  const t0Stats = t0?.stats;
  const t0Records = useMemo(() => t0?.records ?? [], [t0]);

  // 从执行对比钻取过来的标的过滤（focusSymbol 为空即原样透出）
  const visiblePositions = useMemo(
    () => (focusSymbol ? positions.filter((item) => item.symbol === focusSymbol) : positions),
    [focusSymbol, positions],
  );
  const visibleT0Records = useMemo(
    () => (focusSymbol ? t0Records.filter((item) => item.symbol === focusSymbol) : t0Records),
    [focusSymbol, t0Records],
  );
  const visibleManualItems = useMemo(
    () =>
      focusSymbol
        ? (report?.items ?? []).filter((item) => item.symbol === focusSymbol)
        : report?.items ?? [],
    [focusSymbol, report?.items],
  );

  const trendData = useMemo(
    () => buildSimTrendSeries(curve?.items ?? []),
    [curve?.items],
  );
  const dailyPnlData = useMemo(
    () => buildSimDailyPnl(curve?.items ?? []),
    [curve?.items],
  );
  const profitableDays = dailyPnlData.filter((item) => item.pnl > 0).length;
  const lossDays = dailyPnlData.filter((item) => item.pnl < 0).length;
  const bestDay = dailyPnlData.reduce<(typeof dailyPnlData)[number] | null>(
    (best, item) => (!best || item.pnl > best.pnl ? item : best),
    null,
  );
  const worstDay = dailyPnlData.reduce<(typeof dailyPnlData)[number] | null>(
    (worst, item) => (!worst || item.pnl < worst.pnl ? item : worst),
    null,
  );
  const health = useMemo(() => {
    const totalReturn = Number(metrics.totalReturnPct ?? 0);
    const maxDrawdown = Number(metrics.maxDrawdownPct ?? 0);
    const efficiency = maxDrawdown > 0 ? totalReturn / maxDrawdown : totalReturn;
    const autoPnl = report?.auto?.realizedPnl ?? 0;
    const manualPnl = report?.manual?.realizedPnl ?? 0;
    const autoLead = autoPnl - manualPnl;
    const winRate = Number(stats?.winRatePct ?? 0);
    const profitFactor = stats?.profitFactor ?? null;
    const advice = maxDrawdown >= 15
      ? '回撤偏高，优先降低单票或总仓位上限'
      : profitFactor !== null && profitFactor < 1
        ? '盈亏比低于 1，建议进入参数寻优或缩小交易范围'
        : winRate > 0 && winRate < 45
          ? '胜率一般，优先提高买点最低分并收紧追高上限'
          : totalReturn > 0
            ? '当前风险收益结构可继续观察，保持样本积累'
            : '暂未形成正收益，先用回测验证参考方案';
    return { efficiency, autoPnl, manualPnl, autoLead, advice };
  }, [metrics, report, stats]);

  if (!accountId) {
    return <InlineAlert variant="info" message="请先在「资金管理」中确认模拟账户。" />;
  }

  const exportT0 = () => {
    exportCsv(
      `做T流水_${accountId}.csv`,
      ['交易日', '代码', '名称', '方向', '状态', '开腿方向', '开腿价', '开腿数量', '开腿分位',
        '平腿方向', '平腿价', '平腿数量', '平腿分位', '价差%', '费用', '做T盈亏', '结果', '备注'],
      t0Records.map((item) => [
        item.tradeDate, item.symbol, item.name, DIRECTION_LABEL[item.direction] ?? item.direction,
        item.status, item.openSide, item.openPrice, item.openQuantity,
        (item.openPercentile * 100).toFixed(0), item.closeSide, item.closePrice,
        item.closeQuantity, (item.closePercentile * 100).toFixed(0), item.spreadPct,
        item.feeTotal, item.pnl, t0ResultMeta(item).label, item.note,
      ]),
    );
  };

  const exportPositions = () => {
    exportCsv(
      `持仓成本_${accountId}.csv`,
      ['代码', '名称', '持仓', '可卖', '成本价', '现价', '市值', '浮动盈亏', '盈亏%'],
      positions.map((item) => [
        item.symbol, item.name, item.quantity, item.availableQuantity, item.avgCost,
        item.lastPrice, item.marketValue, item.unrealizedPnl, item.pnlPct,
      ]),
    );
  };

  return (
    <div className="flex flex-col gap-4">
      {error ? <InlineAlert variant="danger" message={error} /> : null}

      <SimMetricStrip
        metrics={[
          {
            label: '总收益',
            value: formatNumber(metrics.totalPnl ?? 0),
            hint: `${(metrics.totalReturnPct ?? 0).toFixed(2)}%`,
            tone: (metrics.totalPnl ?? 0) >= 0 ? 'danger' : 'success',
          },
          {
            label: '最大回撤',
            value: `${(metrics.maxDrawdownPct ?? 0).toFixed(2)}%`,
            hint: `净值点 ${metrics.pointCount ?? 0} 个`,
            tone: 'warning',
          },
          {
            label: '胜率',
            value: `${(stats?.winRatePct ?? 0).toFixed(1)}%`,
            hint: `平仓 ${stats?.closedCount ?? 0} / 成交 ${stats?.tradeCount ?? 0}`,
          },
          {
            label: '盈亏比',
            value: stats?.profitFactor ?? '-',
            hint: `累计费用 ${formatNumber(stats?.totalFee ?? 0)}`,
          },
        ]}
      />

      <SimSection
        title={uiText('auto.components.2375')}
        subtitle={uiText('auto.components.2376')}
        icon={ShieldCheck}
      >
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-lg border border-border/55 bg-background/28 p-3">
            <div className="text-labelToken text-muted-text">{uiText('auto.components.2377')}</div>
            <div className={`mt-1 font-mono text-lg font-semibold ${pnlClass(health.efficiency)}`}>
              {formatNumber(health.efficiency, 2)}
            </div>
            <div className="mt-1 text-caption text-secondary-text">
              {uiText('auto.components.2378')}
            </div>
          </div>
          <div className="rounded-lg border border-border/55 bg-background/28 p-3">
            <div className="text-labelToken text-muted-text">{uiText('auto.components.2379')}</div>
            <div className="mt-1 flex items-baseline gap-2 font-mono text-lg font-semibold">
              <span className={pnlClass(health.autoPnl)}>{formatNumber(health.autoPnl)}</span>
              <span className="text-sm text-muted-text">/</span>
              <span className={pnlClass(health.manualPnl)}>{formatNumber(health.manualPnl)}</span>
            </div>
            <div className="mt-1 text-caption text-secondary-text">
              {uiText('auto.components.2380')} {health.autoLead >= 0 ? uiText('auto.components.2381') : uiText('auto.components.2382')} {formatNumber(Math.abs(health.autoLead))}
            </div>
          </div>
          <div className="rounded-lg border border-border/55 bg-background/28 p-3">
            <div className="text-labelToken text-muted-text">{uiText('auto.components.2383')}</div>
            <div className="mt-1 font-mono text-lg font-semibold text-foreground">
              {(stats?.winRatePct ?? 0).toFixed(1)}% · {stats?.profitFactor ?? '-'}
            </div>
            <div className="mt-1 text-caption text-secondary-text">
              {uiText('auto.components.2384')} {stats?.closedCount ?? 0} {uiText('auto.components.444')}
            </div>
          </div>
          <div className="rounded-lg border border-cyan/20 bg-cyan/5 p-3">
            <div className="text-labelToken text-muted-text">{uiText('auto.components.2385')}</div>
            <div className="mt-1 text-sm font-medium leading-5 text-foreground">{health.advice}</div>
          </div>
        </div>

        {executionSummary && executionSummary.totalOrders > 0 && executionSummary.sources?.manual && executionSummary.sources?.auto && (
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-lg border border-border/55 bg-background/28 px-3 py-2 text-caption">
            <span className="text-labelToken text-muted-text">{uiText('auto.components.2386')}</span>
            <span className="text-secondary-text">
              {uiText('auto.components.2387')}{' '}
              <span className="font-mono text-foreground">
                {uiText('auto.components.2388')} {fmtBp(executionSummary.sources.manual.slippage.medianAbsBp)} {uiText('auto.components.2389')}{' '}
                {fmtBp(executionSummary.sources.auto.slippage.medianAbsBp)}
              </span>{' '}
              bp
            </span>
            <span className="text-secondary-text">
              {uiText('auto.components.2390')}{' '}
              <span className="font-mono text-foreground">
                {uiText('auto.components.2388')} {fmtSeconds(executionSummary.sources.manual.latency.medianSeconds)} {uiText('auto.components.2389')}{' '}
                {fmtSeconds(executionSummary.sources.auto.latency.medianSeconds)}
              </span>{' '}
              {uiText('auto.components.2391')}
            </span>
            <span className="text-secondary-text">
              {uiText('auto.components.2392')}{' '}
              <span className="font-mono text-foreground">
                {uiText('auto.components.2388')} {fmtRate(executionSummary.sources.manual.status.fillRate)} {uiText('auto.components.2389')}{' '}
                {fmtRate(executionSummary.sources.auto.status.fillRate)}
              </span>
            </span>
            <span className="text-cyan">{executionSummary.verdict.overallLabel}</span>
            {onOpenExecution && (
              <Button size="sm" variant="ghost" className="ml-auto" onClick={onOpenExecution}>
                <Activity className="h-3.5 w-3.5" /> {uiText('auto.components.2393')}
              </Button>
            )}
          </div>
        )}
      </SimSection>

      <SimSection
        title={uiText('auto.components.2394')}
        subtitle={uiText('auto.components.2395')}
        icon={Activity}
        tone="primary"
        actions={
          <Button size="sm" variant="ghost" onClick={() => void load()} isLoading={busy}>
            <RefreshCw className="h-4 w-4" /> 刷新
          </Button>
        }
      >
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-2 text-xs text-secondary-text">
            <span className="rounded-full border border-danger/25 bg-danger/10 px-2 py-1 text-danger">
              {uiText('auto.components.2396')} {profitableDays}
            </span>
            <span className="rounded-full border border-success/25 bg-success/10 px-2 py-1 text-success">
              {uiText('auto.components.2397')} {lossDays}
            </span>
            {bestDay ? (
              <span>{uiText('auto.components.2398')} {bestDay.fullDate} · {formatNumber(bestDay.pnl)}</span>
            ) : null}
            {worstDay ? (
              <span>{uiText('auto.components.2399')} {worstDay.fullDate} · {formatNumber(worstDay.pnl)}</span>
            ) : null}
          </div>
          <span className="text-xs text-muted-text">{uiText('auto.components.2400')} {trendData.length} {uiText('auto.components.2401')}</span>
        </div>
        {trendData.length ? (
          <div className="h-72 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={trendData} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
                <defs>
                  <linearGradient id="simEquityFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="hsl(var(--primary))" stopOpacity={0.35} />
                    <stop offset="95%" stopColor="hsl(var(--primary))" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="hsla(var(--border),0.5)" />
                <XAxis dataKey="time" tick={{ fontSize: 11 }} minTickGap={40} />
                <YAxis tick={{ fontSize: 11 }} domain={['auto', 'auto']} width={72} />
                <Tooltip
                  formatter={(value, name) => {
                    const labels: Record<string, string> = {
                      equity: '净值',
                      ma5: 'MA5',
                      ma20: 'MA20',
                      upper: '波动上轨',
                      lower: '波动下轨',
                    };
                    return [formatNumber(Number(value)), labels[String(name)] ?? String(name)];
                  }}
                />
                <Area type="monotone" dataKey="equity" stroke="hsl(var(--primary))" fill="url(#simEquityFill)" strokeWidth={2} />
                <Line type="monotone" dataKey="ma5" stroke={palette('orange-05')} strokeWidth={1.5} dot={false} connectNulls />
                <Line type="monotone" dataKey="ma20" stroke={palette('violet-04')} strokeWidth={1.5} dot={false} connectNulls />
                <Line type="monotone" dataKey="upper" stroke={palette('cyan-12')} strokeWidth={1} strokeDasharray="5 4" dot={false} connectNulls />
                <Line type="monotone" dataKey="lower" stroke={palette('cyan-12')} strokeWidth={1} strokeDasharray="5 4" dot={false} connectNulls />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <EmptyState title={uiText('auto.components.2402')} description={uiText('auto.components.2403')} />
        )}

        {dailyPnlData.length ? (
          <div className="mt-5 border-t border-border/50 pt-4">
            <div className="mb-2 flex items-center justify-between gap-3">
              <div>
                <h4 className="text-sm font-semibold text-foreground">{uiText('auto.components.2404')}</h4>
                <p className="mt-0.5 text-xs text-secondary-text">
                  {uiText('auto.components.2405')}
                </p>
              </div>
              <span className="font-mono text-xs text-secondary-text">
                {dailyPnlData.length} {uiText('auto.components.1588')}
              </span>
            </div>
            <div className="h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={dailyPnlData} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="hsla(var(--border),0.5)" vertical={false} />
                  <XAxis dataKey="date" tick={{ fontSize: 11 }} minTickGap={18} />
                  <YAxis
                    tick={{ fontSize: 11 }}
                    width={72}
                    tickFormatter={(value) => formatNumber(Number(value), 0)}
                  />
                  <ReferenceLine y={0} stroke="hsl(var(--border))" />
                  <Tooltip
                    formatter={(value) => [formatNumber(Number(value)), '日盈亏']}
                    labelFormatter={(label, payload) => {
                      const fullDate = payload?.[0]?.payload?.fullDate;
                      return fullDate || String(label);
                    }}
                  />
                  <Bar dataKey="pnl" radius={[4, 4, 0, 0]} isAnimationActive={false}>
                    {dailyPnlData.map((item) => (
                      <ChartCell
                        key={item.fullDate}
                        fill={item.pnl >= 0 ? palette('red-09') : palette('green-05')}
                      />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        ) : null}
      </SimSection>

      <SimSection
        title={uiText('auto.components.2406')}
        subtitle={uiText('auto.components.2407')}
        icon={detailTab === 'intervention' ? ShieldCheck : WalletCards}
        actions={
          detailTab === 'positions' ? (
            <Button size="sm" variant="ghost" onClick={exportPositions} disabled={!positions.length}>
              <Download className="h-4 w-4" /> 导出持仓
            </Button>
          ) : detailTab === 't0' ? (
            <Button size="sm" variant="ghost" onClick={exportT0} disabled={!t0Records.length}>
              <Download className="h-4 w-4" /> 导出做T流水
            </Button>
          ) : null
        }
      >
        {focusSymbol && (
          <div className="mb-3 flex flex-wrap items-center gap-2 text-caption">
            <span className="rounded-md border border-cyan/30 bg-cyan/10 px-2 py-1 font-mono text-cyan">
              {uiText('auto.components.2408')} {focusSymbol} {uiText('auto.components.2409')}
            </span>
            <span className="text-secondary-text">{uiText('auto.components.2410')}</span>
            {onClearFocusSymbol && (
              <button
                type="button"
                onClick={onClearFocusSymbol}
                className="text-secondary-text underline-offset-2 transition-colors hover:text-foreground hover:underline"
              >
                {uiText('auto.components.2411')}
              </button>
            )}
          </div>
        )}

        <div className="mb-3">
          <SimSegmentedControl<PerformanceDetailTab>
            label={uiText('auto.components.2412')}
            value={detailTab}
            onChange={setDetailTab}
            items={[
              { value: 'positions', label: '持仓成本', count: positions.length, icon: WalletCards },
              { value: 't0', label: '做T流水', count: t0Records.length, icon: Activity },
              { value: 'intervention', label: '人机对比', icon: ShieldCheck },
              { value: 'manual', label: '人工记录', count: report?.items?.length ?? 0 },
            ] satisfies SimSegmentItem<PerformanceDetailTab>[]}
          />
        </div>

        {detailTab === 'positions' ? (
          <DataTable
            head={['代码', '名称', '持仓', '可卖', '成本价', '现价', '市值', '浮动盈亏', '盈亏%']}
            isEmpty={!visiblePositions.length}
            empty={focusSymbol ? `${focusSymbol} 当前无持仓` : '当前无持仓'}
            minWidthClass="min-w-[860px]"
          >
            {visiblePositions.map((item) => (
              <Row key={item.id}>
                <Cell><SymbolLink code={item.symbol} name={item.name} /></Cell>
                <Cell className="text-secondary-text">{item.name}</Cell>
                <Cell>{item.quantity}</Cell>
                <Cell className={item.availableQuantity > 0 ? '' : 'text-secondary-text'}>{item.availableQuantity}</Cell>
                <Cell>{formatNumber(item.avgCost)}</Cell>
                <Cell>{formatNumber(item.lastPrice)}</Cell>
                <Cell>{formatNumber(item.marketValue)}</Cell>
                <Cell className={pnlClass(item.unrealizedPnl)}>{formatNumber(item.unrealizedPnl)}</Cell>
                <Cell className={pnlClass(item.pnlPct)}>{item.pnlPct.toFixed(2)}</Cell>
              </Row>
            ))}
          </DataTable>
        ) : null}

        {detailTab === 't0' ? (
          <>
            <SimMetricStrip
              className="mb-3"
              metrics={[
                {
                  label: '做T轮次',
                  value: t0Stats?.rounds ?? 0,
                  hint: `已闭环 ${t0Stats?.closed ?? 0} / 进行中 ${t0Stats?.open ?? 0}`,
                  tone: 'primary',
                },
                {
                  label: '做T成功率',
                  value: `${(t0Stats?.successRatePct ?? 0).toFixed(1)}%`,
                  hint: `成功 ${t0Stats?.success ?? 0} 次`,
                },
                {
                  label: '做T累计盈亏',
                  value: formatNumber(t0Stats?.totalPnl ?? 0),
                  hint: `未闭环 ${t0Stats?.expired ?? 0} 次`,
                  tone: (t0Stats?.totalPnl ?? 0) >= 0 ? 'danger' : 'success',
                },
                {
                  label: '持仓标的',
                  value: `${positions.length} 只`,
                  hint: '买入加权平均成本',
                },
              ]}
            />
            <div className="mb-3 flex flex-wrap items-end gap-2">
              <Select
                label={uiText('auto.components.15')}
                value={t0Status}
                onChange={setT0Status}
                options={STATUS_OPTIONS}
              />
              <Input
                label={uiText('auto.components.2119')}
                value={t0Symbol}
                onChange={(event) => setT0Symbol(event.target.value)}
                placeholder={uiText('auto.components.1846')}
              />
              <Input
                label={uiText('auto.components.303')}
                type="date"
                value={t0Date}
                onChange={(event) => setT0Date(event.target.value)}
              />
              <Button size="sm" variant="secondary" onClick={() => void filterT0()} isLoading={busy}>
                {uiText('auto.components.2413')}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => void runT0()} isLoading={busy}>
                {uiText('auto.components.2414')}
              </Button>
            </div>
            <DataTable
              head={['交易日', '代码', '名称', '方向', '开腿', '平腿', '价差%', '费用', '做T盈亏', '结果', '备注']}
              isEmpty={!visibleT0Records.length}
              empty="暂无做T记录，需先在「自动量化操盘」中开启自动做T"
              minWidthClass="min-w-[1080px]"
            >
              {visibleT0Records.map((item) => {
                const meta = t0ResultMeta(item);
                return (
                  <Row key={item.id}>
                    <Cell className="text-secondary-text">{item.tradeDate || '-'}</Cell>
                    <Cell><SymbolLink code={item.symbol} name={item.name} /></Cell>
                    <Cell className="text-secondary-text">{item.name || '-'}</Cell>
                    <Cell className="text-secondary-text">{DIRECTION_LABEL[item.direction] ?? item.direction}</Cell>
                    <Cell className="text-secondary-text">
                      {item.openSide === 'sell' ? uiText('auto.components.1525') : uiText('auto.components.1524')} {formatNumber(item.openPrice)} × {item.openQuantity}
                      <span className="ml-1 text-xs">({(item.openPercentile * 100).toFixed(0)}{uiText('auto.components.2415')}</span>
                    </Cell>
                    <Cell className="text-secondary-text">
                      {item.closeSide ? (
                        <>
                          {item.closeSide === 'sell' ? uiText('auto.components.1525') : uiText('auto.components.1524')} {formatNumber(item.closePrice)} × {item.closeQuantity}
                          <span className="ml-1 text-xs">({(item.closePercentile * 100).toFixed(0)}{uiText('auto.components.2415')}</span>
                        </>
                      ) : '-'}
                    </Cell>
                    <Cell className={pnlClass(item.spreadPct)}>{item.spreadPct.toFixed(2)}</Cell>
                    <Cell>{formatNumber(item.feeTotal)}</Cell>
                    <Cell className={pnlClass(item.pnl)}>{formatNumber(item.pnl)}</Cell>
                    <Cell><Tag color={meta.color}>{meta.label}</Tag></Cell>
                    <Cell className="max-w-[200px] truncate text-secondary-text">{item.note}</Cell>
                  </Row>
                );
              })}
            </DataTable>
          </>
        ) : null}

        {detailTab === 'intervention' ? (
          report ? (
            <DataTable
              head={['来源', '委托数', '成交数', '成交数量', '成交金额', '已实现盈亏', '费用']}
              minWidthClass="min-w-[720px]"
            >
              {[report.auto, report.manual].map((summary) => (
                <Row key={summary.source}>
                  <Cell className="font-medium">{summary.source === 'auto' ? uiText('auto.components.2416') : uiText('auto.components.2417')}</Cell>
                  <Cell>{summary.orderCount}</Cell>
                  <Cell>{summary.filledCount}</Cell>
                  <Cell>{summary.filledQuantity}</Cell>
                  <Cell>{formatNumber(summary.notional)}</Cell>
                  <Cell className={pnlClass(summary.realizedPnl)}>{formatNumber(summary.realizedPnl)}</Cell>
                  <Cell>{formatNumber(summary.fee)}</Cell>
                </Row>
              ))}
            </DataTable>
          ) : (
            <div className="rounded-lg border border-dashed border-border/60 px-4 py-10 text-center text-xs text-secondary-text">
              {uiText('auto.components.2418')}
            </div>
          )
        ) : null}

        {detailTab === 'manual' ? (
          <DataTable
            head={['时间', '代码', '方向', '数量', '成交价', '已实现盈亏', '状态', '备注']}
            isEmpty={!visibleManualItems.length}
            empty={focusSymbol ? `${focusSymbol} 暂无人工操作` : '暂无人工操作，撤单与人工委托都会留痕'}
            minWidthClass="min-w-[820px]"
          >
            {visibleManualItems.map((item) => (
              <Row key={item.id}>
                <Cell className="text-secondary-text">{formatDateTime(item.createdAt)}</Cell>
                <Cell><SymbolLink code={item.symbol} name={item.name} showConsole={false} /></Cell>
                <Cell><SideTag side={item.side} /></Cell>
                <Cell>{item.quantity}</Cell>
                <Cell>{item.quantityFilled ? formatNumber(item.avgFillPrice) : '-'}</Cell>
                <Cell className={pnlClass(item.realizedPnl)}>{formatNumber(item.realizedPnl)}</Cell>
                <Cell><OrderStatusTag status={item.status} /></Cell>
                <Cell className="max-w-[260px] truncate text-secondary-text">{item.reason}</Cell>
              </Row>
            ))}
          </DataTable>
        ) : null}
      </SimSection>
    </div>
  );
};
