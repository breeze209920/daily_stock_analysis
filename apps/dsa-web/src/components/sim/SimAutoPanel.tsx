import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BarChart3,
  Bot,
  ChevronDown,
  ChevronUp,
  Gauge,
  Play,
  RefreshCw,
  ScrollText,
  Settings2,
  Square,
} from 'lucide-react';
import { simApi } from '../../api/sim';
import { Button } from '../common/Button';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { InlineAlert } from '../common/InlineAlert';
import { Input } from '../common/Input';
import { Select } from '../common/Select';
import { Tag } from '../common/Tag';
import { formatDateTime, formatNumber } from '../../utils/format';
import { withModelEstimate } from '../../utils/modelEstimate';
import type {
  SimAutoConfig,
  SimAutoStatus,
  SimStrategyCatalogItem,
  SimStrategySignal,
  SimStrategyTuneResult,
} from '../../types/sim';
import {
  Cell,
  DataTable,
  pnlClass,
  Row,
  SideTag,
  SimMetricStrip,
  SimSection,
  SimSegmentedControl,
  type SimSegmentItem,
} from './shared';
import { SymbolLink } from './SymbolLink';

interface SimAutoPanelProps {
  accountId: number | null;
  onChanged: () => Promise<void> | void;
}

const STATUS_POLL_MS = 30_000;
// 未配置过时与后端默认保持一致：自动选股场景下「入选跟随」才会真正建仓
const DEFAULT_AUTO_STRATEGY = 'momentum_follow';
// 风控/做T 阈值都存在策略 params 里，表单单独渲染，避免动态参数区重复展示
const RISK_PARAM_KEYS = [
  'universe_size',
  'max_amplitude_pct', 'max_turnover_rate', 'max_change_pct',
  't0_enabled', 't0_high_pct', 't0_low_pct', 't0_ratio',
  't0_min_spread_pct', 't0_settlement_hhmm', 't0_max_rounds',
];
// 响应侧 toCamelCase 会把 params 的键也转成驼峰，比较保留键前先归一为 snake_case
const toSnakeKey = (key: string) => key.replace(/[A-Z]/g, (ch) => `_${ch.toLowerCase()}`);
type AutoDetailTab = 'candidates' | 'signals' | 'tuning';

/**
 * 模式一 · 全自动量化操盘。
 *
 * 只需「启动」：后台调度在交易时段自动盯盘 —— 按每日量化快照自动选股、按策略与风控
 * 自动下单，T+1 由撮合层强制；人工只需在「人工交易台」操作，这里完全无需干预。
 */
export const SimAutoPanel: React.FC<SimAutoPanelProps> = ({ accountId, onChanged }) => {
  const [status, setStatus] = useState<SimAutoStatus | null>(null);
  const [catalog, setCatalog] = useState<SimStrategyCatalogItem[]>([]);
  const [signals, setSignals] = useState<SimStrategySignal[]>([]);
  const [strategyType, setStrategyType] = useState('');
  const [symbols, setSymbols] = useState('');
  const [params, setParams] = useState<Record<string, string>>({});
  const [maxPositionPct, setMaxPositionPct] = useState('15');
  const [stopLossPct, setStopLossPct] = useState('8');
  const [takeProfitPct, setTakeProfitPct] = useState('20');
  const [universeSize, setUniverseSize] = useState('10');
  const [maxAmplitudePct, setMaxAmplitudePct] = useState('8');
  const [maxTurnoverRate, setMaxTurnoverRate] = useState('15');
  const [maxChangePct, setMaxChangePct] = useState('9.5');
  const [t0Enabled, setT0Enabled] = useState(false);
  const [t0HighPct, setT0HighPct] = useState('80');
  const [t0LowPct, setT0LowPct] = useState('20');
  const [t0Ratio, setT0Ratio] = useState('30');
  const [t0MinSpreadPct, setT0MinSpreadPct] = useState('0.8');
  const [t0SettlementHhmm, setT0SettlementHhmm] = useState('14:40');
  const [t0MaxRounds, setT0MaxRounds] = useState('1');
  const [confirmStart, setConfirmStart] = useState(false);
  const [confirmStop, setConfirmStop] = useState(false);
  const [configExpanded, setConfigExpanded] = useState(false);
  const [tuneExpanded, setTuneExpanded] = useState(false);
  const [detailTab, setDetailTab] = useState<AutoDetailTab>('candidates');
  const [tuneResult, setTuneResult] = useState<SimStrategyTuneResult | null>(null);
  const [tuneBusy, setTuneBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const initialised = useRef(false);

  const selectedMeta = useMemo(
    () => catalog.find((item) => item.type === strategyType) ?? null,
    [catalog, strategyType],
  );

  const load = useCallback(async () => {
    try {
      const [auto, sigs] = await Promise.all([
        simApi.getAutoStatus(),
        accountId ? simApi.listSignals(accountId, undefined, 40) : Promise.resolve([]),
      ]);
      setStatus(auto);
      setSignals(sigs);
      setError(null);
      return auto;
    } catch (err) {
      setError(err instanceof Error ? err.message : '自动操盘状态加载失败');
      return null;
    }
  }, [accountId]);

  const applyConfigToForm = useCallback((auto: SimAutoStatus, meta: SimStrategyCatalogItem[]) => {
    const strategy = auto.strategy;
    const fallbackType = meta.some((item) => item.type === DEFAULT_AUTO_STRATEGY)
      ? DEFAULT_AUTO_STRATEGY
      : meta[0]?.type;
    const type = strategy?.strategyType || fallbackType || '';
    setStrategyType(type);
    setSymbols((strategy?.symbols ?? []).join(','));
    const defaults = meta.find((item) => item.type === type)?.defaults ?? {};
    const merged: Record<string, string> = {};
    Object.entries(defaults).forEach(([key, value]) => {
      merged[key] = String(value);
    });
    Object.entries(strategy?.params ?? {}).forEach(([key, value]) => {
      const name = toSnakeKey(key);
      if (RISK_PARAM_KEYS.includes(name)) return;
      merged[name] = String(value);
    });
    setParams(merged);
    setMaxPositionPct(String(Math.round((strategy?.maxPositionPct ?? 0.15) * 100)));
    setStopLossPct(String(Math.round((strategy?.stopLossPct ?? 0.08) * 100)));
    setTakeProfitPct(String(Math.round((strategy?.takeProfitPct ?? 0.2) * 100)));
    setUniverseSize(String(auto.universeSize || 10));
    const limits = auto.riskLimits ?? {};
    setMaxAmplitudePct(String(limits.maxAmplitudePct ?? 8));
    setMaxTurnoverRate(String(limits.maxTurnoverRate ?? 15));
    setMaxChangePct(String(limits.maxChangePct ?? 9.5));
    const t0 = auto.t0?.config;
    setT0Enabled(Boolean(t0?.enabled));
    setT0HighPct(String(Math.round((t0?.highPct ?? 0.8) * 100)));
    setT0LowPct(String(Math.round((t0?.lowPct ?? 0.2) * 100)));
    setT0Ratio(String(Math.round((t0?.ratio ?? 0.3) * 100)));
    setT0MinSpreadPct(String(t0?.minSpreadPct ?? 0.8));
    setT0SettlementHhmm(t0?.settlementHhmm || '14:40');
    setT0MaxRounds(String(t0?.maxRounds ?? 1));
  }, []);

  useEffect(() => {
    void (async () => {
      try {
        const items = await simApi.strategyCatalog();
        setCatalog(items);
        const auto = await load();
        if (auto && !initialised.current) {
          initialised.current = true;
          applyConfigToForm(auto, items);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : '策略目录加载失败');
      }
    })();
  }, [applyConfigToForm, load]);

  // 运行中定时刷新，能看到盯盘进展
  useEffect(() => {
    if (!status?.enabled) return undefined;
    const timer = window.setInterval(() => {
      void load();
    }, STATUS_POLL_MS);
    return () => window.clearInterval(timer);
  }, [status?.enabled, load]);

  const buildConfig = (): SimAutoConfig => ({
    strategyType,
    symbols: symbols
      .split(/[\s,，]+/)
      .map((item) => item.trim())
      .filter(Boolean),
    params: Object.fromEntries(
      Object.entries(params).map(([key, value]) => [key, Number(value) || 0]),
    ),
    maxPositionPct: (Number(maxPositionPct) || 15) / 100,
    stopLossPct: (Number(stopLossPct) || 8) / 100,
    takeProfitPct: (Number(takeProfitPct) || 20) / 100,
    universeSize: Number(universeSize) || 10,
    maxAmplitudePct: Number(maxAmplitudePct) || 8,
    maxTurnoverRate: Number(maxTurnoverRate) || 15,
    maxChangePct: Number(maxChangePct) || 9.5,
    t0Enabled,
    t0HighPct: (Number(t0HighPct) || 80) / 100,
    t0LowPct: (Number(t0LowPct) || 20) / 100,
    t0Ratio: (Number(t0Ratio) || 30) / 100,
    t0MinSpreadPct: Number(t0MinSpreadPct) || 0.8,
    t0SettlementHhmm: t0SettlementHhmm || '14:40',
    t0MaxRounds: Number(t0MaxRounds) || 1,
  });

  const start = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const auto = await simApi.startAuto(buildConfig());
      setStatus(auto);
      setConfirmStart(false);
      setNotice('已启动：系统将在交易时段自动盯盘、自动选股并下单，首轮盯盘进行中…');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : '启动失败');
      setConfirmStart(false);
    } finally {
      setBusy(false);
    }
  };

  const stop = async () => {
    setBusy(true);
    setError(null);
    try {
      setStatus(await simApi.stopAuto());
      setConfirmStop(false);
      setNotice('已停止自动操盘（持仓与成交记录保留）');
      await load();
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '停止失败');
      setConfirmStop(false);
    } finally {
      setBusy(false);
    }
  };

  const saveConfig = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setStatus(await simApi.updateAutoConfig(buildConfig()));
      setNotice('配置已保存，对后续盯盘轮次生效');
      setConfigExpanded(false);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存配置失败');
    } finally {
      setBusy(false);
    }
  };

  const pickType = (value: string) => {
    setStrategyType(value);
    const meta = catalog.find((item) => item.type === value);
    setParams(
      Object.fromEntries(
        Object.entries(meta?.defaults ?? {}).map(([key, val]) => [key, String(val)]),
      ),
    );
  };

  /** 参数自动寻优：apply=false 只试算，true 才写回 */
  const runTune = async (apply: boolean) => {
    const strategyId = status?.strategy?.id;
    if (!accountId || !strategyId) {
      setError('尚未建立操盘策略，无法寻优');
      return;
    }
    setTuneBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await simApi.tuneStrategy(accountId, strategyId, { apply });
      setTuneResult(result);
      setNotice(apply && result.applied ? '已写回推荐参数，对后续盯盘轮次生效' : result.reason);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : '参数寻优失败');
    } finally {
      setTuneBusy(false);
    }
  };

  if (!accountId) {
    return <InlineAlert variant="info" message="请先在「资金管理」中确认模拟账户。" />;
  }

  const running = Boolean(status?.enabled);
  const snapshot = status?.snapshot ?? {};
  const t0Stats = status?.t0?.stats;

  return (
    <div className="flex flex-col gap-4">
      {error ? <InlineAlert variant="danger" message={error} /> : null}
      {notice ? <InlineAlert variant="success" message={notice} /> : null}

      <SimSection
        title="全自动量化操盘"
        subtitle="只需给定资金并点「启动」，其余交给系统：自动盯盘 · 自动选股 · 自动下单（T+1 由撮合层强制）"
        icon={Bot}
        tone={running ? 'primary' : 'default'}
        actions={
          <>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => void load()}
              isLoading={busy}
            >
              <RefreshCw className="h-4 w-4" /> 刷新
            </Button>
            {running ? (
              <Button variant="danger" onClick={() => setConfirmStop(true)}>
                <Square className="h-4 w-4" /> 停止自动操盘
              </Button>
            ) : (
              <Button onClick={() => setConfirmStart(true)}>
                <Play className="h-4 w-4" /> 启动全自动操盘
              </Button>
            )}
          </>
        }
      >
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-wrap items-center gap-3">
            <Tag color={running ? 'success' : 'default'}>
              {running ? '● 运行中' : '已停止'}
            </Tag>
            <span className="text-xs text-secondary-text">
              盯盘间隔 {Math.round((status?.tickSeconds ?? 0) / 60) || '-'} 分钟 ·{' '}
              {status?.universeMode === 'manual' ? '指定标的' : '自动选股'} {status?.universeSize ?? '-'} 只
            </span>
            <span className="text-xs text-secondary-text">
              量化快照：{snapshot.tradeDate || '未就绪'}
              {snapshot.available ? `（全市场 ${snapshot.universeSize ?? 0} 只）` : '，暂不可用'}
            </span>
          </div>
        </div>

        <SimMetricStrip
          className="mt-3"
          columns="three"
          metrics={[
            {
              label: '最近盯盘',
              value: formatDateTime(status?.lastTickAt) || '尚未开始',
              hint: status?.startedAt ? `启动于 ${formatDateTime(status.startedAt)}` : '启动后自动开始',
              tone: running ? 'primary' : 'default',
            },
            {
              label: '本轮摘要',
              value: status?.lastSummary || '—',
              hint: running ? '后台持续轮询中' : '停止后不再下单',
            },
            {
              label: '候选池',
              value: `${snapshot.universeSize ?? 0} 只`,
              hint: `数据源 ${snapshot.dataSource || '-'}`,
            },
          ]}
        />

        <SimMetricStrip
          className="mt-3"
          metrics={[
            {
              label: '自动做T',
              value: t0Enabled ? '已开启' : '未开启',
              hint: `尾盘 ${t0SettlementHhmm} · 每日最多 ${t0MaxRounds} 次`,
              tone: t0Enabled ? 'primary' : 'default',
            },
            {
              label: '做T轮次',
              value: t0Stats?.rounds ?? 0,
              hint: `闭环 ${t0Stats?.closed ?? 0} / 进行中 ${t0Stats?.open ?? 0}`,
            },
            {
              label: '做T成功率',
              value: `${(t0Stats?.successRatePct ?? 0).toFixed(1)}%`,
              hint: `成功 ${t0Stats?.success ?? 0} 次`,
            },
            {
              label: '做T累计盈亏',
              value: formatNumber(t0Stats?.totalPnl ?? 0),
              hint: '按两条腿成交与费用结算',
              tone: (t0Stats?.totalPnl ?? 0) >= 0 ? 'danger' : 'success',
            },
          ]}
        />

        <details className="mt-3 rounded-lg border border-border/50 bg-background/25 px-3 py-2">
          <summary className="cursor-pointer text-xs font-medium text-secondary-text">运行规则</summary>
          <p className="mt-2 text-xs leading-5 text-muted-text">
            仅交易时段实际撮合；自动选股先过滤 ST、停牌、成交额、振幅、换手与涨跌停异动，再按综合分优选。
            买入按仓位上限分配资金并以 100 股整手执行，当日买入次日才可卖；止损、止盈与防守线触发后自动卖出。
            开启自动做T 后，系统在交易时段按高低位分位对底仓高抛低吸，到尾盘纪律时间强制平掉未闭环。
          </p>
        </details>
      </SimSection>

      <SimSection
        title="操盘配置"
        subtitle="保存后对后续盯盘轮次生效；策略类型改变会重建配置"
        icon={Settings2}
        actions={
          <>
            <Tag color="processing">
              {selectedMeta?.label || strategyType || '待配置'} · 自动选股 {universeSize} 只
            </Tag>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setConfigExpanded((value) => !value)}
              aria-expanded={configExpanded}
              aria-controls="sim-auto-config-panel"
            >
              {configExpanded ? '收起配置' : '展开配置'}
              {configExpanded
                ? <ChevronUp className="h-4 w-4" />
                : <ChevronDown className="h-4 w-4" />}
            </Button>
          </>
        }
      >

        {configExpanded ? (
        <div id="sim-auto-config-panel">
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Select
            label="策略类型"
            value={strategyType}
            onChange={pickType}
            options={catalog.map((item) => ({ value: item.type, label: item.label }))}
          />
          <Input
            label="候选数量（自动选股）"
            type="number"
            min="1"
            max="50"
            value={universeSize}
            onChange={(event) => setUniverseSize(event.target.value)}
          />
          <Input
            label="单标的仓位上限(%)"
            type="number"
            min="1"
            max="100"
            value={maxPositionPct}
            onChange={(event) => setMaxPositionPct(event.target.value)}
          />
          <Input
            label="止损(%)"
            type="number"
            min="0"
            value={stopLossPct}
            onChange={(event) => setStopLossPct(event.target.value)}
          />
          <Input
            label="止盈(%)"
            type="number"
            min="0"
            value={takeProfitPct}
            onChange={(event) => setTakeProfitPct(event.target.value)}
          />
          <Input
            label="振幅上限(%)"
            type="number"
            min="1"
            step="0.5"
            value={maxAmplitudePct}
            onChange={(event) => setMaxAmplitudePct(event.target.value)}
            hint="超过即剔除，用于排除高波动票"
          />
          <Input
            label="换手率上限(%)"
            type="number"
            min="1"
            step="0.5"
            value={maxTurnoverRate}
            onChange={(event) => setMaxTurnoverRate(event.target.value)}
            hint="排除过度炒作/高换手"
          />
          <Input
            label="涨跌幅异动上限(%)"
            type="number"
            min="1"
            step="0.5"
            value={maxChangePct}
            onChange={(event) => setMaxChangePct(event.target.value)}
            hint="拦掉接近涨跌停的异动票"
          />
          <Select
            label="自动做T（T+0 高抛低吸）"
            value={t0Enabled ? 'on' : 'off'}
            onChange={(value) => setT0Enabled(value === 'on')}
            options={[
              { value: 'off', label: '关闭' },
              { value: 'on', label: '开启' },
            ]}
          />
          <Input
            label="做T高位分位(%)"
            type="number"
            min="51"
            max="100"
            value={t0HighPct}
            onChange={(event) => setT0HighPct(event.target.value)}
            hint="实时价处于当日区间上分位时高抛"
          />
          <Input
            label="做T低位分位(%)"
            type="number"
            min="0"
            max="49"
            value={t0LowPct}
            onChange={(event) => setT0LowPct(event.target.value)}
            hint="回落到下分位时低吸回补"
          />
          <Input
            label="做T仓位比例(%)"
            type="number"
            min="1"
            max="100"
            value={t0Ratio}
            onChange={(event) => setT0Ratio(event.target.value)}
            hint="每次动用底仓的比例（100 股整手）"
          />
          <Input
            label="做T最小价差(%)"
            type="number"
            min="0.1"
            step="0.1"
            value={t0MinSpreadPct}
            onChange={(event) => setT0MinSpreadPct(event.target.value)}
            hint="价差空间需覆盖双边费用"
          />
          <Input
            label="尾盘纪律时间"
            value={t0SettlementHhmm}
            onChange={(event) => setT0SettlementHhmm(event.target.value)}
            hint="此后不再新开，并强制平掉未闭环"
          />
          <Input
            label="每日最多做T次数"
            type="number"
            min="1"
            max="10"
            value={t0MaxRounds}
            onChange={(event) => setT0MaxRounds(event.target.value)}
          />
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
          <Input
            label="指定标的（留空=自动选股）"
            className="col-span-2"
            value={symbols}
            onChange={(event) => setSymbols(event.target.value)}
            hint="例如：600519,000001；留空则由系统按量化快照自动选股"
          />
        </div>
        {selectedMeta ? (
          <p className="mt-2 text-xs text-secondary-text">{selectedMeta.description}</p>
        ) : null}
        <div className="mt-3 flex justify-end">
          <Button variant="secondary" onClick={() => void saveConfig()} isLoading={busy}>
            保存配置
          </Button>
        </div>
        </div>
        ) : null}
      </SimSection>

      <SimSection
        title="策略运行明细"
        subtitle={`候选按振幅≤${maxAmplitudePct}% · 换手≤${maxTurnoverRate}% · |涨跌幅|≤${maxChangePct}% 过滤后综合排序`}
        icon={detailTab === 'tuning' ? Gauge : detailTab === 'signals' ? ScrollText : BarChart3}
      >
        <div className="mb-3">
          <SimSegmentedControl<AutoDetailTab>
            label="策略运行明细分类"
            value={detailTab}
            onChange={setDetailTab}
            items={[
              {
                value: 'candidates',
                label: '自动选股候选',
                count: status?.candidates?.length ?? 0,
                icon: BarChart3,
              },
              { value: 'signals', label: '策略信号', count: signals.length, icon: ScrollText },
              { value: 'tuning', label: '参数寻优', icon: Gauge },
            ] satisfies SimSegmentItem<AutoDetailTab>[]}
          />
        </div>

        {detailTab === 'candidates' ? (
          status?.universeMode === 'manual' ? (
            <InlineAlert variant="info" message="当前为「指定标的」模式，不使用自动选股。清空「指定标的」即可启用。" />
          ) : (
            <DataTable
              head={['代码', '名称', '现价', withModelEstimate('次日概率'), '盈亏比', '趋势分', '成交额(亿)', '振幅%', '换手%', '入选理由', '综合分']}
              isEmpty={!status?.candidates?.length}
              empty="暂无候选，可能量化快照未就绪或全部被风控过滤"
              minWidthClass="min-w-[1120px]"
            >
              {(status?.candidates ?? []).map((item) => (
                <Row key={item.code}>
                  <Cell><SymbolLink code={item.code} name={item.name} /></Cell>
                  <Cell className="text-secondary-text">{item.name}</Cell>
                  <Cell>{formatNumber(item.close)}</Cell>
                  <Cell>{item.probabilityPct.toFixed(1)}%</Cell>
                  <Cell>{item.riskRewardRatio.toFixed(2)}</Cell>
                  <Cell>{item.trendScore.toFixed(1)}</Cell>
                  <Cell>{formatNumber(item.amountYi)}</Cell>
                  <Cell>{formatNumber(item.amplitudePct)}</Cell>
                  <Cell>{formatNumber(item.turnoverRate)}</Cell>
                  <Cell className="max-w-[280px] truncate text-secondary-text">{item.reason}</Cell>
                  <Cell>{item.score}</Cell>
                </Row>
              ))}
            </DataTable>
          )
        ) : null}

        {detailTab === 'signals' ? (
          <DataTable
            head={['时间', '代码', '动作', '数量', '参考价', '依据', '关联委托']}
            isEmpty={!signals.length}
            empty="启动自动操盘后产生信号"
            minWidthClass="min-w-[820px]"
          >
            {signals.map((item) => (
              <Row key={item.id}>
                <Cell className="text-secondary-text">{formatDateTime(item.createdAt)}</Cell>
                <Cell><SymbolLink code={item.symbol} /></Cell>
                <Cell>
                  {item.action === 'hold' ? (
                    <Tag color="default">持有</Tag>
                  ) : (
                    <SideTag side={item.action} />
                  )}
                </Cell>
                <Cell>{item.quantity || '-'}</Cell>
                <Cell>{formatNumber(item.price)}</Cell>
                <Cell className="max-w-[340px] truncate text-secondary-text">{item.reason}</Cell>
                <Cell>{item.executedOrderId ? `#${item.executedOrderId}` : '-'}</Cell>
              </Row>
            ))}
          </DataTable>
        ) : null}

        {detailTab === 'tuning' ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="secondary" onClick={() => void runTune(false)} isLoading={tuneBusy}>
                试算寻优
              </Button>
              {tuneResult?.recommended && !tuneResult.applied ? (
                <Button size="sm" onClick={() => void runTune(true)} isLoading={tuneBusy}>
                  采用推荐参数
                </Button>
              ) : null}
              {tuneResult ? (
                <span className="text-xs text-secondary-text">
                  评估 {tuneResult.evaluated} 组 · 样本 {tuneResult.symbols.length} 只 · 区间 {tuneResult.inSampleBars} 根日线
                </span>
              ) : null}
              <Button
                size="sm"
                variant="ghost"
                className="ml-auto"
                onClick={() => setTuneExpanded((value) => !value)}
              >
                {tuneExpanded ? '收起说明' : '展开说明'}
                {tuneExpanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
              </Button>
            </div>
            {tuneExpanded ? (
              <p className="mt-3 text-xs leading-5 text-secondary-text">
                使用历史日线进行有界网格搜索，前 70% 样本内寻优、后 30% 样本外校验。
                只有样本外收益较当前提升达到阈值才会给出推荐，且需显式采用后才写回。
              </p>
            ) : null}
            {tuneResult ? (
              <>
                <SimMetricStrip
                  className="mt-3"
                  columns="three"
                  metrics={[
                    {
                      label: '当前参数 · 样本外收益',
                      value: `${tuneResult.current.outOfSample.totalReturnPct.toFixed(2)}%`,
                      hint: `回撤 ${tuneResult.current.outOfSample.maxDrawdownPct.toFixed(2)}%`,
                    },
                    {
                      label: '最佳候选 · 样本外收益',
                      value: `${(tuneResult.best?.outOfSample?.totalReturnPct ?? 0).toFixed(2)}%`,
                      hint: tuneResult.best?.improvementPct !== undefined
                        ? `较当前 ${tuneResult.best.improvementPct >= 0 ? '+' : ''}${tuneResult.best.improvementPct.toFixed(2)} 个百分点`
                        : '样本外未评估',
                      tone: tuneResult.recommended ? 'primary' : 'default',
                    },
                    {
                      label: '推荐参数',
                      value: tuneResult.recommended
                        ? Object.entries(tuneResult.recommended.params)
                            .map(([key, value]) => `${toSnakeKey(key)}=${value}`)
                            .join(' · ')
                        : '—',
                      hint: tuneResult.applied ? '已写回' : '需显式采用',
                    },
                  ]}
                />
                <p className="mt-3 text-xs leading-5 text-secondary-text">{tuneResult.reason}</p>
                <DataTable
                  className="mt-3"
                  head={['候选参数', '样本内收益', '样本内回撤', '得分', '样本外收益', '提升(百分点)']}
                  isEmpty={!tuneResult.candidates.length}
                  empty="暂无候选组合"
                  minWidthClass="min-w-[860px]"
                >
                  {tuneResult.candidates.slice(0, 8).map((item) => (
                    <Row key={Object.entries(item.params).map(([k, v]) => `${k}:${v}`).join('|')}>
                      <Cell className="text-secondary-text">
                        {Object.entries(item.params).map(([key, value]) => `${toSnakeKey(key)}=${value}`).join(' · ')}
                      </Cell>
                      <Cell className={pnlClass(item.inSample.totalReturnPct)}>{item.inSample.totalReturnPct.toFixed(2)}%</Cell>
                      <Cell>{item.inSample.maxDrawdownPct.toFixed(2)}%</Cell>
                      <Cell>{item.score.toFixed(2)}</Cell>
                      <Cell className={pnlClass(item.outOfSample?.totalReturnPct ?? 0)}>
                        {item.outOfSample ? `${item.outOfSample.totalReturnPct.toFixed(2)}%` : '-'}
                      </Cell>
                      <Cell className={pnlClass(item.improvementPct ?? 0)}>
                        {item.improvementPct !== undefined ? item.improvementPct.toFixed(2) : '-'}
                      </Cell>
                    </Row>
                  ))}
                </DataTable>
              </>
            ) : (
              <p className="mt-3 text-xs leading-5 text-secondary-text">
                点「试算寻优」后，这里会显示当前参数、最佳候选和样本外收益对比。
              </p>
            )}
          </>
        ) : null}
      </SimSection>

      <ConfirmDialog
        isOpen={confirmStart}
        title="启动全自动操盘"
        message={`系统将在交易时段自动盯盘：按量化快照自动选股、按策略与风控自动下单（单标的仓位上限 ${maxPositionPct}%，止损 ${stopLossPct}%，止盈 ${takeProfitPct}%）。确认启动？`}
        confirmText={busy ? '启动中...' : '确认启动'}
        cancelText="取消"
        onCancel={() => setConfirmStart(false)}
        onConfirm={() => void start()}
      />

      <ConfirmDialog
        isOpen={confirmStop}
        title="停止自动操盘"
        message="停止后系统不再自动下单，已成交的持仓与记录都会保留。确认停止？"
        confirmText={busy ? '处理中...' : '确认停止'}
        cancelText="取消"
        isDanger
        onCancel={() => setConfirmStop(false)}
        onConfirm={() => void stop()}
      />
    </div>
  );
};
