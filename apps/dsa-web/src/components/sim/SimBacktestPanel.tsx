import type React from 'react';
import { useCallback, useEffect, useState } from 'react';
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { BarChart3, FlaskConical, History, Play, Trash2 } from 'lucide-react';
import { simApi } from '../../api/sim';
import { Button } from '../common/Button';
import { EmptyState } from '../common/EmptyState';
import { InlineAlert } from '../common/InlineAlert';
import { Input } from '../common/Input';
import { Select } from '../common/Select';
import { formatDateTime, formatNumber } from '../../utils/format';
import type { SimBacktest, SimStrategyCatalogItem } from '../../types/sim';
import { Cell, DataTable, pnlClass, Row, SideTag, SimMetricStrip, SimSection } from './shared';
import { SIM_STRATEGY_PRESETS } from './referencePresets';
import { uiText } from '../../i18n/translate';

interface SimBacktestPanelProps {
  accountId: number | null;
}

export const SimBacktestPanel: React.FC<SimBacktestPanelProps> = ({ accountId }) => {
  const [catalog, setCatalog] = useState<SimStrategyCatalogItem[]>([]);
  const [runs, setRuns] = useState<SimBacktest[]>([]);
  const [selected, setSelected] = useState<SimBacktest | null>(null);
  const [strategyType, setStrategyType] = useState('');
  const [presetId, setPresetId] = useState('');
  const [symbol, setSymbol] = useState('000001');
  const [capital, setCapital] = useState('100000');
  const [stopLoss, setStopLoss] = useState('8');
  const [takeProfit, setTakeProfit] = useState('20');
  const [params, setParams] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!accountId) {
      setRuns([]);
      return;
    }
    try {
      setRuns(await simApi.listBacktests(accountId));
    } catch (err) {
      setError(err instanceof Error ? err.message : '回测列表加载失败');
    }
  }, [accountId]);

  useEffect(() => {
    void (async () => {
      try {
        const items = await simApi.strategyCatalog();
        setCatalog(items);
        if (items.length) {
          setStrategyType(items[0].type);
          setParams(Object.fromEntries(Object.entries(items[0].defaults).map(([k, v]) => [k, String(v)])));
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : '策略目录加载失败');
      }
    })();
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void load();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const pickType = (value: string) => {
    setStrategyType(value);
    setPresetId('');
    const meta = catalog.find((item) => item.type === value);
    setParams(Object.fromEntries(Object.entries(meta?.defaults ?? {}).map(([k, v]) => [k, String(v)])));
  };

  const run = async () => {
    if (!accountId) return;
    setBusy(true);
    setError(null);
    try {
      const result = await simApi.runBacktest(accountId, {
        strategyType,
        symbol: symbol.trim(),
        params: Object.fromEntries(Object.entries(params).map(([k, v]) => [k, Number(v) || 0])),
        initialCapital: Number(capital) || 100000,
        stopLossPct: (Number(stopLoss) || 0) / 100,
        takeProfitPct: (Number(takeProfit) || 0) / 100,
      });
      setSelected(result);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : '回测执行失败');
    } finally {
      setBusy(false);
    }
  };

  const applyPreset = (presetId: string) => {
    const preset = SIM_STRATEGY_PRESETS.find((item) => item.id === presetId);
    if (!preset) return;
    setPresetId(presetId);
    setStrategyType(preset.strategyType);
    setParams(Object.fromEntries(Object.entries(preset.params).map(([key, value]) => [key, String(value)])));
    setStopLoss(String(Math.round(preset.stopLossPct * 100)));
    setTakeProfit(String(Math.round(preset.takeProfitPct * 100)));
  };

  const openRun = async (runId: number) => {
    if (!accountId) return;
    try {
      setSelected(await simApi.getBacktest(accountId, runId));
    } catch (err) {
      setError(err instanceof Error ? err.message : '回测详情加载失败');
    }
  };

  const removeRun = async (runId: number) => {
    if (!accountId) return;
    try {
      await simApi.deleteBacktest(accountId, runId);
      if (selected?.id === runId) setSelected(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : '删除回测失败');
    }
  };

  if (!accountId) {
    return <InlineAlert variant="info" message="请先在「资金管理」中创建并选择模拟账户。" />;
  }

  const chartData = (selected?.equityCurve ?? []).map((item) => ({ date: item.date.slice(5), equity: item.equity }));

  return (
    <div className="flex flex-col gap-4">
      {error ? <InlineAlert variant="danger" message={error} /> : null}

      <SimSection
        title={uiText('auto.components.2230')}
        subtitle={uiText('auto.components.2231')}
        icon={FlaskConical}
        tone="primary"
      >
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-7">
          <Select
            label={uiText('auto.components.2152')}
            value={presetId}
            onChange={applyPreset}
            options={[
              { value: '', label: '自定义' },
              ...SIM_STRATEGY_PRESETS.map((item) => ({
                value: item.id,
                label: item.label,
              })),
            ]}
          />
          <Select
            label={uiText('auto.components.2232')}
            value={strategyType}
            onChange={pickType}
            options={catalog.map((item) => ({ value: item.type, label: item.label }))}
          />
          <Input label={uiText('auto.components.336')} value={symbol} onChange={(event) => setSymbol(event.target.value.trim())} />
          <Input label={uiText('auto.components.2233')} type="number" min="1000" step="10000" value={capital} onChange={(event) => setCapital(event.target.value)} />
          <Input label={uiText('auto.components.2162')} type="number" min="0" value={stopLoss} onChange={(event) => setStopLoss(event.target.value)} />
          <Input label={uiText('auto.components.2163')} type="number" min="0" value={takeProfit} onChange={(event) => setTakeProfit(event.target.value)} />
          <div className="flex items-end">
            <Button onClick={() => void run()} isLoading={busy} className="w-full">
              <Play className="h-4 w-4" /> {uiText('auto.components.2234')}
            </Button>
          </div>
        </div>
        <div className="mt-3 grid grid-cols-2 gap-3 lg:grid-cols-5">
          {Object.keys(params).map((key) => (
            <Input
              key={key}
              label={key}
              type="number"
              step="0.1"
              value={params[key]}
              onChange={(event) => setParams((prev) => ({ ...prev, [key]: event.target.value }))}
            />
          ))}
        </div>
      </SimSection>

      {selected ? (
        <>
          <SimMetricStrip
            metrics={[
              {
                label: '总收益率',
                value: `${formatNumber(selected.metrics.total_return_pct ?? 0)}%`,
                hint: `${selected.startDate} ~ ${selected.endDate}`,
                tone: (selected.metrics.total_return_pct ?? 0) >= 0 ? 'danger' : 'success',
              },
              {
                label: '最大回撤',
                value: `${formatNumber(selected.metrics.max_drawdown_pct ?? 0)}%`,
                hint: `K 线 ${selected.metrics.bars ?? 0} 根`,
                tone: 'warning',
              },
              {
                label: '胜率',
                value: `${formatNumber(selected.metrics.win_rate_pct ?? 0)}%`,
                hint: `平仓 ${selected.metrics.closed_count ?? 0} 次`,
              },
              {
                label: '期末权益',
                value: formatNumber(selected.finalEquity),
                hint: `初始 ${formatNumber(selected.initialCapital)}`,
              },
            ]}
          />

          <SimSection
            title={`净值曲线 · ${selected.name}`}
            subtitle={`${selected.symbols.join('、')} · ${selected.strategyLabel}`}
            icon={BarChart3}
          >
            {chartData.length ? (
              <div className="h-64 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={chartData} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
                    <defs>
                      <linearGradient id="simBacktestFill" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="hsl(var(--primary))" stopOpacity={0.35} />
                        <stop offset="95%" stopColor="hsl(var(--primary))" stopOpacity={0} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="hsla(var(--border),0.5)" />
                    <XAxis dataKey="date" tick={{ fontSize: 11 }} minTickGap={40} />
                    <YAxis tick={{ fontSize: 11 }} domain={['auto', 'auto']} width={72} />
                    <Tooltip formatter={(value) => formatNumber(Number(value))} />
                    <Area type="monotone" dataKey="equity" stroke="hsl(var(--primary))" fill="url(#simBacktestFill)" strokeWidth={2} />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <EmptyState title={uiText('auto.components.2235')} />
            )}
          </SimSection>

          <SimSection title={uiText('auto.components.2236')} subtitle={uiText('auto.components.2237')} icon={History}>
            <DataTable
              head={['日期', '方向', '价格', '数量', '费用', '已实现盈亏']}
              isEmpty={!selected.trades?.length}
              empty="本次回测没有产生成交（可能是资金不足以买入 100 股整手，或信号未触发）"
              minWidthClass="min-w-[720px]"
            >
              {(selected.trades ?? []).map((trade, index) => (
                <Row key={`${String(trade.date)}-${index}`}>
                  <Cell className="text-secondary-text">{String(trade.date)}</Cell>
                  <Cell><SideTag side={String(trade.side)} /></Cell>
                  <Cell>{formatNumber(Number(trade.price))}</Cell>
                  <Cell>{Number(trade.quantity)}</Cell>
                  <Cell>{formatNumber(Number(trade.fee ?? 0))}</Cell>
                  <Cell className={pnlClass(Number(trade.realized_pnl ?? 0))}>
                    {trade.realized_pnl === undefined ? '-' : formatNumber(Number(trade.realized_pnl))}
                  </Cell>
                </Row>
              ))}
            </DataTable>
          </SimSection>
        </>
      ) : null}

      <SimSection title={uiText('auto.components.2238')} subtitle={uiText('auto.components.2239')} icon={History}>
        <DataTable
          head={['时间', '名称', '策略', '标的', '区间', '收益率', '最大回撤', '胜率', '操作']}
          isEmpty={!runs.length}
          empty="还没有回测记录"
          minWidthClass="min-w-[1040px]"
        >
          {runs.map((item) => (
            <Row key={item.id}>
              <Cell className="text-secondary-text">{formatDateTime(item.createdAt)}</Cell>
              <Cell className="font-medium">{item.name}</Cell>
              <Cell className="text-secondary-text">{item.strategyLabel}</Cell>
              <Cell>{item.symbols.join('、')}</Cell>
              <Cell className="text-secondary-text">{item.startDate} ~ {item.endDate}</Cell>
              <Cell className={pnlClass(item.metrics.total_return_pct ?? 0)}>{formatNumber(item.metrics.total_return_pct ?? 0)}%</Cell>
              <Cell>{formatNumber(item.metrics.max_drawdown_pct ?? 0)}%</Cell>
              <Cell>{formatNumber(item.metrics.win_rate_pct ?? 0)}%</Cell>
              <Cell>
                <div className="flex gap-2">
                  <Button size="xsm" variant="outline" onClick={() => void openRun(item.id)}>{uiText('auto.components.2240')}</Button>
                  <Button size="xsm" variant="ghost" onClick={() => void removeRun(item.id)}><Trash2 className="h-3 w-3" /></Button>
                </div>
              </Cell>
            </Row>
          ))}
        </DataTable>
      </SimSection>
    </div>
  );
};
