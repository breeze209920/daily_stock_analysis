import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BarChart3,
  Bot,
  ChevronDown,
  ChevronUp,
  Copy,
  Gauge,
  Play,
  RefreshCw,
  ScrollText,
  Settings2,
  Square,
} from 'lucide-react';
import { simApi } from '../../api/sim';
import { inlineScoreToItem } from '../../api/jiayiScore';
import { Button } from '../common/Button';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { InlineAlert } from '../common/InlineAlert';
import { Input } from '../common/Input';
import { JiayiPredictionLine, JiayiRoeCell, JiayiScoreCard } from '../common/JiayiScoreCard';
import { Select } from '../common/Select';
import { Tag } from '../common/Tag';
import { formatDateTime, formatDateTimeIntl, formatNumber } from '../../utils/format';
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
import { SIM_STRATEGY_PRESETS, type SimStrategyPreset } from './referencePresets';
import { uiText } from '../../i18n/translate';

interface SimAutoPanelProps {
  accountId: number | null;
  onChanged: () => Promise<void> | void;
}

const STATUS_POLL_MS = 30_000;
/** 比例(0~1) → 百分数字符串，保留一位小数（2.5% 不会被 Math.round 变成 3%） */
const pctToInput = (ratio: number): string => String(Math.round(ratio * 1000) / 10);
// 未配置过时与后端默认保持一致：自动选股场景下「入选跟随」才会真正建仓
const DEFAULT_AUTO_STRATEGY = 'momentum_follow';
// 风控/做T 阈值都存在策略 params 里，表单单独渲染，避免动态参数区重复展示
const RISK_PARAM_KEYS = [
  'universe_size',
  'max_amplitude_pct', 'max_turnover_rate', 'max_change_pct',
  'max_total_position_pct',
  'entry_timing_enabled', 'entry_min_score', 'entry_max_day_gain_pct', 'entry_max_percentile',
  'trailing_take_profit_enabled', 'trailing_take_profit_trigger_pct', 'trailing_take_profit_drawdown_pct',
  'max_position_pct',
  't0_enabled', 't0_high_pct', 't0_low_pct', 't0_ratio',
  't0_min_spread_pct', 't0_settlement_hhmm', 't0_max_rounds',
  'composite_gate_enabled', 'composite_min_score',
  'composite_min_prediction_confidence', 'composite_require_prediction',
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
  const [maxTotalPositionPct, setMaxTotalPositionPct] = useState('80');
  const [entryTimingEnabled, setEntryTimingEnabled] = useState(true);
  const [entryMinScore, setEntryMinScore] = useState('55');
  const [entryMaxDayGainPct, setEntryMaxDayGainPct] = useState('4');
  const [entryMaxPercentile, setEntryMaxPercentile] = useState('65');
  const [trailingEnabled, setTrailingEnabled] = useState(true);
  // 2026-12-19 收紧默认：5% 触发 / 2.5% 回撤，防日内冲高回落。
  const [trailingTriggerPct, setTrailingTriggerPct] = useState('5');
  const [trailingDrawdownPct, setTrailingDrawdownPct] = useState('2.5');
  const [t0Enabled, setT0Enabled] = useState(false);
  const [t0HighPct, setT0HighPct] = useState('80');
  const [t0LowPct, setT0LowPct] = useState('20');
  const [t0Ratio, setT0Ratio] = useState('30');
  const [t0MinSpreadPct, setT0MinSpreadPct] = useState('0.8');
  const [t0SettlementHhmm, setT0SettlementHhmm] = useState('14:40');
  const [t0MaxRounds, setT0MaxRounds] = useState('1');
  const [compositeGateEnabled, setCompositeGateEnabled] = useState(false);
  const [compositeMinScore, setCompositeMinScore] = useState('58');
  const [compositeMinPredictionConfidence, setCompositeMinPredictionConfidence] = useState('0');
  const [compositeRequirePrediction, setCompositeRequirePrediction] = useState(true);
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
      const name = toSnakeKey(key);
      if (!RISK_PARAM_KEYS.includes(name)) {
        merged[name] = String(value);
      }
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
    const rawParams = strategy?.params ?? {};
    setMaxTotalPositionPct(
      String(
        Math.round(
          Number(rawParams.max_total_position_pct ?? rawParams.maxTotalPositionPct ?? 0.8) * 100,
        ),
      ),
    );
    const entryPolicy = auto.entryPolicy ?? {};
    setEntryTimingEnabled(entryPolicy.enabled !== false);
    setEntryMinScore(String(entryPolicy.minScore ?? 55));
    setEntryMaxDayGainPct(String(entryPolicy.maxDayGainPct ?? 4));
    setEntryMaxPercentile(String(Math.round((entryPolicy.maxPercentile ?? 0.65) * 100)));
    const exitPolicy = auto.exitPolicy ?? {};
    setTrailingEnabled(exitPolicy.trailingEnabled !== false);
    setTrailingTriggerPct(pctToInput(exitPolicy.trailingTriggerPct ?? 0.05));
    setTrailingDrawdownPct(pctToInput(exitPolicy.trailingDrawdownPct ?? 0.025));
    const t0 = auto.t0?.config;
    setT0Enabled(Boolean(t0?.enabled));
    setT0HighPct(String(Math.round((t0?.highPct ?? 0.8) * 100)));
    setT0LowPct(String(Math.round((t0?.lowPct ?? 0.2) * 100)));
    setT0Ratio(String(Math.round((t0?.ratio ?? 0.3) * 100)));
    setT0MinSpreadPct(String(t0?.minSpreadPct ?? 0.8));
    setT0SettlementHhmm(t0?.settlementHhmm || '14:40');
    setT0MaxRounds(String(t0?.maxRounds ?? 1));
    setCompositeGateEnabled(
      Boolean(rawParams.composite_gate_enabled ?? rawParams.compositeGateEnabled ?? false),
    );
    setCompositeMinScore(
      String(rawParams.composite_min_score ?? rawParams.compositeMinScore ?? 58),
    );
    setCompositeMinPredictionConfidence(
      String(
        rawParams.composite_min_prediction_confidence
          ?? rawParams.compositeMinPredictionConfidence
          ?? 0,
      ),
    );
    setCompositeRequirePrediction(
      Boolean(rawParams.composite_require_prediction ?? rawParams.compositeRequirePrediction ?? true),
    );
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
    maxTotalPositionPct: (Number(maxTotalPositionPct) || 80) / 100,
    entryTimingEnabled,
    entryMinScore: Number(entryMinScore) || 55,
    entryMaxDayGainPct: Number(entryMaxDayGainPct) || 4,
    entryMaxPercentile: (Number(entryMaxPercentile) || 65) / 100,
    trailingTakeProfitEnabled: trailingEnabled,
    trailingTakeProfitTriggerPct: (Number(trailingTriggerPct) || 5) / 100,
    trailingTakeProfitDrawdownPct: (Number(trailingDrawdownPct) || 2.5) / 100,
    t0Enabled,
    t0HighPct: (Number(t0HighPct) || 80) / 100,
    t0LowPct: (Number(t0LowPct) || 20) / 100,
    t0Ratio: (Number(t0Ratio) || 30) / 100,
    t0MinSpreadPct: Number(t0MinSpreadPct) || 0.8,
    t0SettlementHhmm: t0SettlementHhmm || '14:40',
    t0MaxRounds: Number(t0MaxRounds) || 1,
    compositeGateEnabled,
    compositeMinScore: Number(compositeMinScore) || 58,
    compositeMinPredictionConfidence: Number(compositeMinPredictionConfidence) || 0,
    compositeRequirePrediction,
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
        Object.entries(meta?.defaults ?? {})
          .filter(([key]) => !RISK_PARAM_KEYS.includes(toSnakeKey(key)))
          .map(([key, val]) => [key, String(val)]),
      ),
    );
  };

  const applyPreset = (preset: SimStrategyPreset) => {
    setStrategyType(preset.strategyType);
    setParams(
      Object.fromEntries(
        Object.entries(preset.params)
          .filter(([key]) => !RISK_PARAM_KEYS.includes(toSnakeKey(key)))
          .map(([key, value]) => [key, String(value)]),
      ),
    );
    setMaxPositionPct(String(Math.round(preset.maxPositionPct * 100)));
    setMaxTotalPositionPct(String(Math.round(preset.maxTotalPositionPct * 100)));
    setStopLossPct(String(Math.round(preset.stopLossPct * 100)));
    setTakeProfitPct(String(Math.round(preset.takeProfitPct * 100)));
    setUniverseSize(String(preset.universeSize));
    setEntryTimingEnabled(preset.params.entry_timing_enabled !== 0);
    setEntryMinScore(String(preset.params.entry_min_score ?? 55));
    setEntryMaxDayGainPct(String(preset.params.entry_max_day_gain_pct ?? 4));
    setEntryMaxPercentile(String(Math.round((preset.params.entry_max_percentile ?? 0.65) * 100)));
    setTrailingEnabled(preset.params.trailing_take_profit_enabled !== 0);
    setTrailingTriggerPct(pctToInput(preset.params.trailing_take_profit_trigger_pct ?? 0.05));
    setTrailingDrawdownPct(pctToInput(preset.params.trailing_take_profit_drawdown_pct ?? 0.025));
    setNotice(`已套用参考方案「${preset.label}」，保存或启动后生效`);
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

  /** 复制当前操盘策略：沿用其类型 / 标的 / 参数与风控比例，新建一个「-副本」（未运行） */
  const duplicateStrategy = async () => {
    const strategyId = status?.strategy?.id;
    if (!accountId || !strategyId) {
      setError('尚未建立操盘策略，无法复制');
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await simApi.duplicateStrategy(accountId, strategyId);
      setNotice(`已复制策略「${created.name}」（未运行状态，未启用自动下单）`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : '复制策略失败');
    } finally {
      setBusy(false);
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
        title={uiText('auto.components.2138')}
        subtitle={uiText('auto.components.2139')}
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
              {running ? uiText('auto.components.2140') : uiText('auto.components.674')}
            </Tag>
            <span className="text-xs text-secondary-text">
              {uiText('auto.components.2141')} {Math.round((status?.tickSeconds ?? 0) / 60) || '-'} {uiText('auto.components.2142')}{' '}
              {status?.universeMode === 'manual' ? uiText('auto.components.2143') : uiText('auto.components.2144')} {status?.universeSize ?? '-'} {uiText('auto.components.292')}
            </span>
            <span className="text-xs text-secondary-text">
              {uiText('auto.components.2145')}{snapshot.tradeDate || uiText('auto.components.2146')}
              {snapshot.available ? `（全市场 ${snapshot.universeSize ?? 0} 只）` : uiText('auto.components.2147')}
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
          <summary className="cursor-pointer text-xs font-medium text-secondary-text">{uiText('auto.components.2148')}</summary>
          <p className="mt-2 text-xs leading-5 text-muted-text">
            {uiText('auto.components.2149')}
          </p>
        </details>
      </SimSection>

      <SimSection
        title={uiText('auto.components.2150')}
        subtitle={uiText('auto.components.2151')}
        icon={Settings2}
        actions={
          <>
            <Tag color="processing">
              {selectedMeta?.label || strategyType || '待配置'} · 自动选股 {universeSize} 只
            </Tag>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => void duplicateStrategy()}
              disabled={!status?.strategy || busy}
            >
              <Copy className="h-4 w-4" /> 复制策略
            </Button>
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
        <div className="mb-3">
          <div className="mb-2 flex items-center justify-between gap-3">
            <span className="text-xs font-medium text-secondary-text">{uiText('auto.components.2152')}</span>
            <span className="text-caption text-muted-text">{uiText('auto.components.2153')}</span>
          </div>
          <div className="grid gap-2 md:grid-cols-3">
            {SIM_STRATEGY_PRESETS.map((preset) => {
              const selected = strategyType === preset.strategyType
                && Number(maxPositionPct) === Math.round(preset.maxPositionPct * 100)
                && Number(entryMinScore) === preset.params.entry_min_score;
              const toneClass = preset.tone === 'success'
                ? 'border-success/30 bg-success/10'
                : preset.tone === 'warning'
                  ? 'border-warning/30 bg-warning/10'
                  : 'border-cyan/30 bg-cyan/10';
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => applyPreset(preset)}
                  className={`rounded-lg border px-3 py-2 text-left transition-colors hover:bg-hover/45 ${
                    selected ? toneClass : 'border-border/55 bg-background/25'
                  }`}
                >
                  <span className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-foreground">{preset.label}</span>
                    <Tag color={preset.tone}>{preset.strategyType === 'momentum_follow' ? uiText('auto.components.2154') : uiText('auto.components.2155')}</Tag>
                  </span>
                  <span className="mt-1 block text-caption leading-4 text-secondary-text">
                    {preset.description}
                  </span>
                  <span className="mt-2 block font-mono text-caption text-muted-text">
                    {uiText('auto.components.2156')} {Math.round(preset.maxPositionPct * 100)}{uiText('auto.components.2157')} {Math.round(preset.maxTotalPositionPct * 100)}{uiText('auto.components.2158')} {Math.round(preset.takeProfitPct * 100)}%
                  </span>
                </button>
              );
            })}
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Select
            label={uiText('auto.components.2159')}
            value={strategyType}
            onChange={pickType}
            options={catalog.map((item) => ({ value: item.type, label: item.label }))}
          />
          <Input
            label={uiText('auto.components.2160')}
            type="number"
            min="1"
            max="50"
            value={universeSize}
            onChange={(event) => setUniverseSize(event.target.value)}
          />
          <Input
            label={uiText('auto.components.2161')}
            type="number"
            min="1"
            max="100"
            value={maxPositionPct}
            onChange={(event) => setMaxPositionPct(event.target.value)}
          />
          <Input
            label={uiText('auto.components.2162')}
            type="number"
            min="0"
            value={stopLossPct}
            onChange={(event) => setStopLossPct(event.target.value)}
          />
          <Input
            label={uiText('auto.components.2163')}
            type="number"
            min="0"
            value={takeProfitPct}
            onChange={(event) => setTakeProfitPct(event.target.value)}
          />
          <Input
            label={uiText('auto.components.2164')}
            type="number"
            min="1"
            step="0.5"
            value={maxAmplitudePct}
            onChange={(event) => setMaxAmplitudePct(event.target.value)}
            hint={uiText('auto.components.2165')}
          />
          <Input
            label={uiText('auto.components.2166')}
            type="number"
            min="1"
            step="0.5"
            value={maxTurnoverRate}
            onChange={(event) => setMaxTurnoverRate(event.target.value)}
            hint={uiText('auto.components.2167')}
          />
          <Input
            label={uiText('auto.components.2168')}
            type="number"
            min="1"
            step="0.5"
            value={maxChangePct}
            onChange={(event) => setMaxChangePct(event.target.value)}
            hint={uiText('auto.components.2169')}
          />
          <Input
            label={uiText('auto.components.2170')}
            type="number"
            min="5"
            max="100"
            value={maxTotalPositionPct}
            onChange={(event) => setMaxTotalPositionPct(event.target.value)}
            hint={uiText('auto.components.2171')}
          />
          <Select
            label={uiText('auto.components.2172')}
            value={entryTimingEnabled ? 'on' : 'off'}
            onChange={(value) => setEntryTimingEnabled(value === 'on')}
            options={[
              { value: 'on', label: '开启：等待回踩/低位' },
              { value: 'off', label: '关闭：策略信号即执行' },
            ]}
          />
          <Input
            label={uiText('auto.components.2173')}
            type="number"
            min="0"
            max="100"
            value={entryMinScore}
            onChange={(event) => setEntryMinScore(event.target.value)}
            hint={uiText('auto.components.2174')}
          />
          <Input
            label={uiText('auto.components.2175')}
            type="number"
            min="0"
            max="20"
            step="0.5"
            value={entryMaxDayGainPct}
            onChange={(event) => setEntryMaxDayGainPct(event.target.value)}
            hint={uiText('auto.components.2176')}
          />
          <Input
            label={uiText('auto.components.2177')}
            type="number"
            min="10"
            max="100"
            value={entryMaxPercentile}
            onChange={(event) => setEntryMaxPercentile(event.target.value)}
            hint={uiText('auto.components.2178')}
          />
          <Select
            label={uiText('auto.components.2179')}
            value={trailingEnabled ? 'on' : 'off'}
            onChange={(value) => setTrailingEnabled(value === 'on')}
            options={[
              { value: 'on', label: '开启' },
              { value: 'off', label: '关闭' },
            ]}
          />
          <Input
            label={uiText('auto.components.2180')}
            type="number"
            min="0"
            step="0.5"
            value={trailingTriggerPct}
            onChange={(event) => setTrailingTriggerPct(event.target.value)}
            hint={uiText('auto.components.2181')}
          />
          <Input
            label={uiText('auto.components.2182')}
            type="number"
            min="0.1"
            step="0.5"
            value={trailingDrawdownPct}
            onChange={(event) => setTrailingDrawdownPct(event.target.value)}
            hint={uiText('auto.components.2183')}
          />
          <Select
            label={uiText('auto.components.2184')}
            value={t0Enabled ? 'on' : 'off'}
            onChange={(value) => setT0Enabled(value === 'on')}
            options={[
              { value: 'off', label: '关闭' },
              { value: 'on', label: '开启' },
            ]}
          />
          <Input
            label={uiText('auto.components.2185')}
            type="number"
            min="51"
            max="100"
            value={t0HighPct}
            onChange={(event) => setT0HighPct(event.target.value)}
            hint={uiText('auto.components.2186')}
          />
          <Input
            label={uiText('auto.components.2187')}
            type="number"
            min="0"
            max="49"
            value={t0LowPct}
            onChange={(event) => setT0LowPct(event.target.value)}
            hint={uiText('auto.components.2188')}
          />
          <Input
            label={uiText('auto.components.2189')}
            type="number"
            min="1"
            max="100"
            value={t0Ratio}
            onChange={(event) => setT0Ratio(event.target.value)}
            hint={uiText('auto.components.2190')}
          />
          <Input
            label={uiText('auto.components.2191')}
            type="number"
            min="0.1"
            step="0.1"
            value={t0MinSpreadPct}
            onChange={(event) => setT0MinSpreadPct(event.target.value)}
            hint={uiText('auto.components.2192')}
          />
          <Input
            label={uiText('auto.components.2193')}
            value={t0SettlementHhmm}
            onChange={(event) => setT0SettlementHhmm(event.target.value)}
            hint={uiText('auto.components.2194')}
          />
          <Input
            label={uiText('auto.components.2195')}
            type="number"
            min="1"
            max="10"
            value={t0MaxRounds}
            onChange={(event) => setT0MaxRounds(event.target.value)}
          />
          <div className="col-span-2 lg:col-span-4">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-secondary-text">{uiText('auto.components.2196')}</span>
              <span className="text-caption text-muted-text">
                {uiText('auto.components.2197')}
              </span>
            </div>
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <Select
                label={uiText('auto.components.2198')}
                value={compositeGateEnabled ? 'on' : 'off'}
                onChange={(value) => setCompositeGateEnabled(value === 'on')}
                options={[
                  { value: 'off', label: '关闭' },
                  { value: 'on', label: '开启' },
                ]}
              />
              <Input
                label={uiText('auto.components.2199')}
                type="number"
                min="0"
                max="100"
                value={compositeMinScore}
                disabled={!compositeGateEnabled}
                onChange={(event) => setCompositeMinScore(event.target.value)}
                hint={uiText('auto.components.2200')}
              />
              <Input
                label={uiText('auto.components.2201')}
                type="number"
                min="0"
                max="100"
                value={compositeMinPredictionConfidence}
                disabled={!compositeGateEnabled}
                onChange={(event) => setCompositeMinPredictionConfidence(event.target.value)}
                hint={uiText('auto.components.2202')}
              />
              <Select
                label={uiText('auto.components.2203')}
                value={compositeRequirePrediction ? 'on' : 'off'}
                onChange={(value) => setCompositeRequirePrediction(value === 'on')}
                disabled={!compositeGateEnabled}
                options={[
                  { value: 'on', label: '要求（无预测四价不放行）' },
                  { value: 'off', label: '不要求' },
                ]}
              />
            </div>
          </div>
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
            label={uiText('auto.components.2204')}
            className="col-span-2"
            value={symbols}
            onChange={(event) => setSymbols(event.target.value)}
            hint={uiText('auto.components.2205')}
          />
        </div>
        {selectedMeta ? (
          <p className="mt-2 text-xs text-secondary-text">{selectedMeta.description}</p>
        ) : null}
        <div className="mt-3 flex justify-end">
          <Button variant="secondary" onClick={() => void saveConfig()} isLoading={busy}>
            {uiText('auto.components.2206')}
          </Button>
        </div>
        </div>
        ) : null}
      </SimSection>

      <SimSection
        title={uiText('auto.components.2207')}
        subtitle={`候选按振幅≤${maxAmplitudePct}% · 换手≤${maxTurnoverRate}% · |涨跌幅|≤${maxChangePct}% 过滤后综合排序`}
        icon={detailTab === 'tuning' ? Gauge : detailTab === 'signals' ? ScrollText : BarChart3}
      >
        <div className="mb-3">
          <SimSegmentedControl<AutoDetailTab>
            label={uiText('auto.components.2208')}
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
            <>
              {status?.compositeMeta?.generatedAt ? (
                <div className="mb-2 text-caption text-muted-text">
                  {uiText('auto.components.2209')}{' '}
                  <span className="font-mono font-semibold text-foreground/90">
                    {formatDateTimeIntl(status.compositeMeta.generatedAt, {
                      locale: 'zh-CN',
                      fields: {
                        timeZone: 'Asia/Shanghai',
                        month: '2-digit',
                        day: '2-digit',
                        hour: '2-digit',
                        minute: '2-digit',
                        hour12: false,
                      },
                      empty: '',
                    })}
                  </span>
                  {' '}{uiText('auto.components.2210')}
                </div>
              ) : null}
              <DataTable
                head={['代码', '名称', '现价', withModelEstimate('次日概率'), '买点分', '买点判断', '盈亏比', '趋势分', '成交额(亿)', '振幅%', '换手%', '入选理由', '综合分', '甲乙综合分/评级', 'ROE', '预测四价']}
                isEmpty={!status?.candidates?.length}
                empty="暂无候选，可能量化快照未就绪或全部被风控过滤"
                minWidthClass="min-w-[1620px]"
              >
                {(status?.candidates ?? []).map((item) => (
                  <Row key={item.code}>
                    <Cell><SymbolLink code={item.code} name={item.name} /></Cell>
                    <Cell className="text-secondary-text">{item.name}</Cell>
                    <Cell>{formatNumber(item.close)}</Cell>
                    <Cell>{item.probabilityPct.toFixed(1)}%</Cell>
                    <Cell>{(item.entryScore ?? 0).toFixed(1)}</Cell>
                    <Cell>
                      <Tag color={(item.entryScore ?? 0) >= 75 ? 'success' : (item.entryScore ?? 0) >= 55 ? 'processing' : 'default'}>
                        {item.entryLabel || uiText('auto.components.2211')}
                      </Tag>
                    </Cell>
                    <Cell>{item.riskRewardRatio.toFixed(2)}</Cell>
                    <Cell>{item.trendScore.toFixed(1)}</Cell>
                    <Cell>{formatNumber(item.amountYi)}</Cell>
                    <Cell>{formatNumber(item.amplitudePct)}</Cell>
                    <Cell>{formatNumber(item.turnoverRate)}</Cell>
                    <Cell className="max-w-[280px] truncate text-secondary-text">{item.reason}</Cell>
                    <Cell>{item.score}</Cell>
                    <Cell>
                      <JiayiScoreCard item={inlineScoreToItem(item, item.code, item.name)} compact />
                    </Cell>
                    <Cell>
                      <JiayiRoeCell fundamentals={item.fundamentals} />
                    </Cell>
                    <Cell>
                      <JiayiPredictionLine prediction={item.prediction} compact />
                    </Cell>
                  </Row>
                ))}
              </DataTable>
            </>
          )
        ) : null}

        {detailTab === 'signals' ? (
          <DataTable
            head={['时间', '代码', '动作', '买点分', '决策', '数量', '参考价', '依据', '执行']}
            isEmpty={!signals.length}
            empty="启动自动操盘后产生信号"
            minWidthClass="min-w-[1080px]"
          >
            {signals.map((item) => {
              const entry = (item.indicators?.entry_timing ?? {}) as Record<string, unknown>;
              const exit = (item.indicators?.exit_decision ?? {}) as Record<string, unknown>;
              const entryScore = Number(entry.entry_score ?? 0);
              const entryPassed = entry.passed === true;
              const exitTriggered = exit.triggered === true;
              return (
                <Row key={item.id}>
                  <Cell className="text-secondary-text">{formatDateTime(item.createdAt)}</Cell>
                  <Cell><SymbolLink code={item.symbol} /></Cell>
                  <Cell>
                    {item.action === 'hold' ? (
                      <Tag color="default">{uiText('auto.components.2212')}</Tag>
                    ) : (
                      <SideTag side={item.action} />
                    )}
                  </Cell>
                  <Cell>
                    {entry.entry_score === undefined ? '-' : (
                      <span className={entryPassed ? 'text-cyan' : 'text-muted-text'}>
                        {entryScore.toFixed(1)}
                      </span>
                    )}
                  </Cell>
                  <Cell>
                    {exitTriggered ? (
                      <Tag color="warning">{String(exit.condition || uiText('auto.components.2213'))}</Tag>
                    ) : entry.entry_score === undefined ? (
                      <Tag color="default">{uiText('auto.components.2214')}</Tag>
                    ) : entryPassed ? (
                      <Tag color="success">{uiText('auto.components.2215')}</Tag>
                    ) : (
                      <Tag color="default">{uiText('auto.components.2216')}</Tag>
                    )}
                  </Cell>
                  <Cell>{item.quantity || '-'}</Cell>
                  <Cell>{formatNumber(item.price)}</Cell>
                  <Cell className="max-w-[380px] truncate text-secondary-text">{item.reason}</Cell>
                  <Cell className="text-secondary-text">
                    {item.executedOrderId ? `#${item.executedOrderId}` : item.action === 'hold' ? uiText('auto.components.2217') : '-'}
                  </Cell>
                </Row>
              );
            })}
          </DataTable>
        ) : null}

        {detailTab === 'tuning' ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="secondary" onClick={() => void runTune(false)} isLoading={tuneBusy}>
                {uiText('auto.components.2218')}
              </Button>
              {tuneResult?.recommended && !tuneResult.applied ? (
                <Button size="sm" onClick={() => void runTune(true)} isLoading={tuneBusy}>
                  {uiText('auto.components.2219')}
                </Button>
              ) : null}
              {tuneResult ? (
                <span className="text-xs text-secondary-text">
                  {uiText('auto.components.2220')} {tuneResult.evaluated} {uiText('auto.components.2221')} {tuneResult.symbols.length} {uiText('auto.components.2222')} {tuneResult.inSampleBars} {uiText('auto.components.2223')}
                </span>
              ) : null}
              <Button
                size="sm"
                variant="ghost"
                className="ml-auto"
                onClick={() => setTuneExpanded((value) => !value)}
              >
                {tuneExpanded ? uiText('auto.components.2224') : uiText('auto.components.2225')}
                {tuneExpanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
              </Button>
            </div>
            {tuneExpanded ? (
              <p className="mt-3 text-xs leading-5 text-secondary-text">
                {uiText('auto.components.2226')}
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
                {uiText('auto.components.2227')}
              </p>
            )}
          </>
        ) : null}
      </SimSection>

      <ConfirmDialog
        isOpen={confirmStart}
        title={uiText('auto.components.2228')}
        message={`系统将在交易时段自动盯盘：按量化快照自动选股、按策略与风控自动下单（单标的仓位上限 ${maxPositionPct}%，止损 ${stopLossPct}%，止盈 ${takeProfitPct}%）。确认启动？`}
        confirmText={busy ? uiText('auto.components.2599') : uiText('auto.components.2600')}
        cancelText={uiText('auto.components.295')}
        onCancel={() => setConfirmStart(false)}
        onConfirm={() => void start()}
      />

      <ConfirmDialog
        isOpen={confirmStop}
        title={uiText('auto.components.2229')}
        message="停止后系统不再自动下单，已成交的持仓与记录都会保留。确认停止？"
        confirmText={busy ? uiText('auto.components.296') : uiText('auto.components.2601')}
        cancelText={uiText('auto.components.295')}
        isDanger
        onCancel={() => setConfirmStop(false)}
        onConfirm={() => void stop()}
      />
    </div>
  );
};
