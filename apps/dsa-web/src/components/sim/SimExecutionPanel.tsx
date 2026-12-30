/**
 * 人机执行对比面板
 *
 * 数据源：`GET /api/v1/sim/accounts/{id}/execution-comparison`（后端 execution_analytics）。
 * 呈现口径与后端一致：滑点 = 成交均价相对下单参考价的不利偏离（bp，正=不利）；
 * 成交效率 = 成交时刻 - 委托时刻；缺失样本（缺参考价/成交时刻）被后端剔除并计数，
 * 面板只展示已有样本，缺失项单独提示，不用 0 顶替。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Activity, RefreshCw, WalletCards } from 'lucide-react';

import { simApi, type SimExecutionComparison, type SimExecutionSourceBlock } from '../../api/sim';
import { Button } from '../common/Button';
import { EmptyState } from '../common/EmptyState';
import { InlineAlert } from '../common/InlineAlert';
import { DataTable, Row, Cell, SimSection, SimSegmentedControl } from './shared';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

type WindowKey = '7' | '30' | '0';

const WINDOW_ITEMS: Array<{ value: WindowKey; label: string }> = [
  { value: '7', label: '近 7 天' },
  { value: '30', label: '近 30 天' },
  { value: '0', label: '全部' },
];

const SIDE_TYPE_LABELS: Record<string, string> = {
  'buy:market': '买入 · 市价',
  'buy:limit': '买入 · 限价',
  'sell:market': '卖出 · 市价',
  'sell:limit': '卖出 · 限价',
};

const num = (value: number | null | undefined, digits = 2): string =>
  value === null || value === undefined || Number.isNaN(value) ? '--' : value.toFixed(digits);

const pct = (value: number | null | undefined): string =>
  value === null || value === undefined || Number.isNaN(value) ? '--' : `${(value * 100).toFixed(0)}%`;

const money = (value: number | null | undefined): string =>
  value === null || value === undefined || Number.isNaN(value)
    ? '--'
    : value.toLocaleString('zh-CN', { maximumFractionDigits: 2 });

/** 谁更优：返回 0=人工更好 / 1=自动更好 / -1=持平或样本缺失 */
const winner = (
  manual: number | null | undefined,
  auto: number | null | undefined,
  options: { lowerIsBetter: boolean },
): number => {
  if (manual === null || manual === undefined || auto === null || auto === undefined) return -1;
  if (Math.abs(manual - auto) < 1e-9) return -1;
  const manualBetter = options.lowerIsBetter ? manual < auto : manual > auto;
  return manualBetter ? 0 : 1;
};

const WINNER_LABEL = ['人工更优', '自动更优'];

export const SimExecutionPanel: React.FC<{
  accountId: number | null;
  refreshToken?: number;
  /** 跳到「台帐与绩效」页签；给 symbol 时按该标的过滤（与执行对比打通） */
  onOpenPerformance?: (symbol?: string) => void;
}> = ({ accountId, refreshToken, onOpenPerformance }) => {
  const [windowKey, setWindowKey] = useState<WindowKey>('30');
  const [data, setData] = useState<SimExecutionComparison | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!accountId) {
      setData(null);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      setData(await simApi.executionComparison(accountId, { days: Number(windowKey) }));
    } catch {
      setData(null);
      setError('执行对比数据加载失败，请稍后重试');
    } finally {
      setLoading(false);
    }
  }, [accountId, windowKey]);

  useEffect(() => {
    void load();
  }, [load, refreshToken]);

  const manual: SimExecutionSourceBlock | null = data?.sources?.manual ?? null;
  const auto: SimExecutionSourceBlock | null = data?.sources?.auto ?? null;
  const verdict = data?.verdict ?? null;

  /** 指标对比行：人工 / 自动 / 更优方 */
  const metricRows = useMemo(() => {
    if (!manual || !auto) return [];
    return [
      {
        label: '成交笔数',
        manual: `${manual.orders}`,
        auto: `${auto.orders}`,
        winner: -1,
        lowerIsBetter: false,
      },
      {
        label: '成交效率（中位秒）',
        manual: num(manual.latency.medianSeconds, 1),
        auto: num(auto.latency.medianSeconds, 1),
        winner: winner(manual.latency.medianSeconds, auto.latency.medianSeconds, { lowerIsBetter: true }),
      },
      {
        label: '滑点（中位 |bp|）',
        manual: num(manual.slippage.medianAbsBp, 1),
        auto: num(auto.slippage.medianAbsBp, 1),
        winner: winner(manual.slippage.medianAbsBp, auto.slippage.medianAbsBp, { lowerIsBetter: true }),
      },
      {
        label: '成功率',
        manual: pct(manual.status.fillRate),
        auto: pct(auto.status.fillRate),
        winner: winner(manual.status.fillRate, auto.status.fillRate, { lowerIsBetter: false }),
      },
      {
        label: '撤单率',
        manual: pct(manual.status.cancelRate),
        auto: pct(auto.status.cancelRate),
        winner: winner(manual.status.cancelRate, auto.status.cancelRate, { lowerIsBetter: true }),
      },
      {
        label: '拒单率',
        manual: pct(manual.status.rejectRate),
        auto: pct(auto.status.rejectRate),
        winner: winner(manual.status.rejectRate, auto.status.rejectRate, { lowerIsBetter: true }),
      },
      {
        label: '费用率（bp）',
        manual: num(manual.cost.feeBp, 2),
        auto: num(auto.cost.feeBp, 2),
        winner: winner(manual.cost.feeBp, auto.cost.feeBp, { lowerIsBetter: true }),
      },
      {
        label: '成交名义额（元）',
        manual: money(manual.cost.notional),
        auto: money(auto.cost.notional),
        winner: -1,
      },
      {
        label: '已实现盈亏（元）',
        manual: money(manual.cost.realizedPnl),
        auto: money(auto.cost.realizedPnl),
        winner: winner(manual.cost.realizedPnl, auto.cost.realizedPnl, { lowerIsBetter: false }),
      },
    ];
  }, [manual, auto]);

  const sideTypeRows = useMemo(() => {
    if (!manual || !auto) return [];
    const keys = Array.from(
      new Set([...Object.keys(manual.bySideType ?? {}), ...Object.keys(auto.bySideType ?? {})]),
    );
    return keys
      .map((key) => {
        const m = manual.bySideType?.[key];
        const a = auto.bySideType?.[key];
        return {
          key,
          label: SIDE_TYPE_LABELS[key] ?? key,
          manualOrders: m?.orders ?? 0,
          autoOrders: a?.orders ?? 0,
          manualFill: pct(m?.fillRate),
          autoFill: pct(a?.fillRate),
          manualLatency: num(m?.medianLatencySeconds ?? null, 1),
          autoLatency: num(a?.medianLatencySeconds ?? null, 1),
          manualSlip: num(m?.medianAbsSlippageBp ?? null, 1),
          autoSlip: num(a?.medianAbsSlippageBp ?? null, 1),
        };
      })
      .sort((left, right) => left.key.localeCompare(right.key));
  }, [manual, auto]);

  const dailySeries = useMemo(() => {
    const map = new Map<string, { date: string; manual: number | null; auto: number | null }>();
    for (const row of data?.daily?.manual ?? []) {
      map.set(row.date, { date: row.date, manual: row.medianAbsSlippageBp, auto: null });
    }
    for (const row of data?.daily?.auto ?? []) {
      const current = map.get(row.date) ?? { date: row.date, manual: null, auto: null };
      current.auto = row.medianAbsSlippageBp;
      map.set(row.date, current);
    }
    return Array.from(map.values())
      .sort((left, right) => left.date.localeCompare(right.date))
      .slice(-14);
  }, [data]);

  const trailWarnings = useMemo(() => {
    const integrity = data?.trailIntegrity ?? {};
    const labels: Array<[string, string]> = [
      ['missingReferencePrice', '缺下单参考价'],
      ['missingFillTime', '缺成交时刻'],
      ['missingReason', '缺下单理由'],
      ['missingSource', '缺执行来源'],
    ];
    return labels
      .filter(([key]) => Number(integrity[key] ?? 0) > 0)
      .map(([key, label]) => `${label} ${integrity[key]} 条`);
  }, [data]);

  return (
    <SimSection
      title={uiText('auto.components.2279')}
      subtitle={uiText('auto.components.2280')}
      icon={Activity}
      tone="primary"
      actions={
        <div className="flex items-center gap-2">
          <SimSegmentedControl
            label="统计窗口"
            items={WINDOW_ITEMS}
            value={windowKey}
            onChange={setWindowKey}
          />
          <Button size="sm" variant="ghost" onClick={() => void load()} disabled={loading || !accountId}>
            <RefreshCw className="h-4 w-4" /> 刷新
          </Button>
          {onOpenPerformance && (
            <Button size="sm" variant="secondary" onClick={() => onOpenPerformance()}>
              <WalletCards className="h-4 w-4" /> 台帐与绩效
            </Button>
          )}
        </div>
      }
    >
      <div className="flex flex-col gap-3">
        {!accountId && <InlineAlert variant="info" message="请先在「资金管理」中创建并选择模拟账户。" />}
        {error && <InlineAlert variant="danger" message={error} />}

        {data && data.totalOrders === 0 && (
          <EmptyState
            title={uiText('auto.components.2281')}
            description={uiText('auto.components.2282')}
          />
        )}

        {data && data.totalOrders > 0 && (
          <>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="rounded-md border border-border/60 bg-card/72 px-2 py-1 font-medium text-foreground">
                {uiText('auto.components.657')} {data.sampledOrders} {uiText('auto.components.2283')}
              </span>
              {verdict?.overallLabel && (
                <span className="rounded-md border border-cyan/30 bg-cyan/10 px-2 py-1 font-medium text-cyan">
                  {verdict.overallLabel}
                </span>
              )}
              {(verdict?.notes ?? []).map((note) => (
                <span key={note} className="text-secondary-text">
                  {note}
                </span>
              ))}
            </div>

            {trailWarnings.length > 0 && (
              <InlineAlert
                variant="warning"
                message={`留痕不完整（已从对应统计中剔除）：${trailWarnings.join('；')}`}
              />
            )}

            <DataTable head={['指标', '人工执行', '自动执行', '更优']} minWidthClass="min-w-[520px]">
              {metricRows.map((row) => (
                <Row key={row.label}>
                  <Cell className="text-secondary-text">{row.label}</Cell>
                  <Cell className="font-mono tabular-nums">{row.manual}</Cell>
                  <Cell className="font-mono tabular-nums">{row.auto}</Cell>
                  <Cell className={row.winner === 0 ? 'text-cyan' : row.winner === 1 ? 'text-success' : 'text-muted-text'}>
                    {row.winner < 0 ? '--' : WINNER_LABEL[row.winner]}
                  </Cell>
                </Row>
              ))}
            </DataTable>

            {sideTypeRows.length > 0 && (
              <DataTable
                head={['方向 · 委托类型', '人工单数', '人工成功率', '人工中位秒', '人工中位|bp|', '自动单数', '自动成功率', '自动中位秒', '自动中位|bp|']}
                minWidthClass="min-w-[860px]"
              >
                {sideTypeRows.map((row) => (
                  <Row key={row.key}>
                    <Cell>{row.label}</Cell>
                    <Cell className="font-mono tabular-nums">{row.manualOrders}</Cell>
                    <Cell className="font-mono tabular-nums">{row.manualFill}</Cell>
                    <Cell className="font-mono tabular-nums">{row.manualLatency}</Cell>
                    <Cell className="font-mono tabular-nums">{row.manualSlip}</Cell>
                    <Cell className="font-mono tabular-nums">{row.autoOrders}</Cell>
                    <Cell className="font-mono tabular-nums">{row.autoFill}</Cell>
                    <Cell className="font-mono tabular-nums">{row.autoLatency}</Cell>
                    <Cell className="font-mono tabular-nums">{row.autoSlip}</Cell>
                  </Row>
                ))}
              </DataTable>
            )}

            {dailySeries.length > 1 && (
              <div className="rounded-lg border border-border/60 bg-card/72 p-3">
                <div className="mb-2 text-caption text-muted-text">{uiText('auto.components.2284')}</div>
                <div className="h-56 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={dailySeries} margin={{ top: 4, right: 12, bottom: 0, left: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="currentColor" opacity={0.12} />
                      <XAxis dataKey="date" fontSize={11} tickMargin={6} />
                      <YAxis fontSize={11} width={48} />
                      <Tooltip />
                      <Legend />
                      <Line type="monotone" dataKey="manual" name="人工" stroke={palette('cyan-10')} dot={false} strokeWidth={2} />
                      <Line type="monotone" dataKey="auto" name="自动" stroke={palette('violet-06')} dot={false} strokeWidth={2} />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </div>
            )}

            {(data.sharedSymbols ?? []).length > 0 && onOpenPerformance && (
              <p className="text-caption text-muted-text">
                {uiText('auto.components.2285')}
              </p>
            )}

            {(data.sharedSymbols ?? []).length > 0 && (
              <DataTable
                head={['同标的（人工与自动都交易）', '人工单数', '人工中位|bp|', '人工成功率', '自动单数', '自动中位|bp|', '自动成功率']}
                minWidthClass="min-w-[720px]"
              >
                {(data.sharedSymbols ?? []).slice(0, 8).map((row) => (
                  <Row key={row.symbol}>
                    <Cell>
                      {onOpenPerformance ? (
                        <button
                          type="button"
                          onClick={() => onOpenPerformance(row.symbol)}
                          title={`在「台帐与绩效」中查看 ${row.symbol} 的持仓 / 做T / 人工记录`}
                          className="inline-flex items-center gap-1.5 rounded-sm text-left transition-colors hover:text-cyan"
                        >
                          <span className="font-mono">{row.symbol}</span>
                          {row.name ? <span className="text-muted-text">{row.name}</span> : null}
                        </button>
                      ) : (
                        <>
                          <span className="font-mono">{row.symbol}</span>
                          {row.name ? <span className="ml-1.5 text-muted-text">{row.name}</span> : null}
                        </>
                      )}
                    </Cell>
                    <Cell className="font-mono tabular-nums">{row.manualOrders}</Cell>
                    <Cell className="font-mono tabular-nums">{num(row.manualMedianAbsBp, 1)}</Cell>
                    <Cell className="font-mono tabular-nums">{pct(row.manualFillRate)}</Cell>
                    <Cell className="font-mono tabular-nums">{row.autoOrders}</Cell>
                    <Cell className="font-mono tabular-nums">{num(row.autoMedianAbsBp, 1)}</Cell>
                    <Cell className="font-mono tabular-nums">{pct(row.autoFillRate)}</Cell>
                  </Row>
                ))}
              </DataTable>
            )}

            <p className="text-caption text-muted-text">{data.method}</p>
          </>
        )}
      </div>
    </SimSection>
  );
};

export default SimExecutionPanel;

