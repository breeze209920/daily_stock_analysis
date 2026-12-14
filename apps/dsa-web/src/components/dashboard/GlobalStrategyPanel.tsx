/**
 * 全局最优策略 · 周期控制台
 *
 * 面向 P0–P4 量化内核的只读预览面板。刻意不提供「一键落地」开关：
 *   · 运行周期固定 dryRun=true / authorized=false，只校验、不建规则、不下单；
 *   · 真正落地必须服务端 GLOBAL_STRATEGY_DISPATCH_ENABLED=1 且由调用方显式授权，
 *     属于部署/API 侧决策，不放进浏览页面；
 *   · 实际行情只能通过「事后回填」区提交，预览输入里没有 outcome。
 *
 * 逐票参数（止损/止盈/吊灯）以表格录入，运行时合成 features[code].params，
 * 由 back-end adapt_positions → evaluate_dynamic_exit 消费。
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Activity, CircleHelp, Play, RefreshCw } from 'lucide-react';

import {
  globalStrategyApi,
  type GlobalStrategyConfig,
  type GlobalStrategyCycleResult,
  type GlobalStrategyReview,
} from '../../api/globalStrategy';
import { DashboardPanelHeader } from './DashboardPanelHeader';
import { Modal, Tooltip } from '../common';
import { cn } from '../../utils/cn';

interface ParamRow {
  code: string;
  stopLossPct: string;
  takeProfitPct: string;
  chandelierStopPct: string;
}

const EMPTY_PARAM: ParamRow = { code: '', stopLossPct: '', takeProfitPct: '', chandelierStopPct: '' };

const fmtPct = (value?: number | null, digits = 2): string =>
  typeof value === 'number' && Number.isFinite(value)
    ? `${(value * 100).toFixed(digits)}%`
    : '--';

const num = (value?: number | null): string =>
  typeof value === 'number' && Number.isFinite(value) ? String(value) : '--';

const asRecord = (value: unknown): Record<string, any> =>
  value && typeof value === 'object' ? (value as Record<string, any>) : {};

function parseJsonArray(text: string): Array<Record<string, unknown>> {
  const parsed: unknown = JSON.parse(text || '[]');
  if (!Array.isArray(parsed)) throw new Error('需为 JSON 数组');
  return parsed as Array<Record<string, unknown>>;
}

function parseJsonObject(text: string): Record<string, Record<string, unknown>> {
  const parsed: unknown = JSON.parse(text || '{}');
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('需为 JSON 对象');
  }
  return parsed as Record<string, Record<string, unknown>>;
}

/** 把逐票参数表格合并进 features，不改动用户输入的其它特征。 */
function mergeParamsIntoFeatures(
  features: Record<string, Record<string, unknown>>,
  rows: ParamRow[],
): Record<string, Record<string, unknown>> {
  const out: Record<string, Record<string, unknown>> = { ...features };
  for (const row of rows) {
    const code = row.code.trim();
    if (!code) continue;
    const params: Record<string, number> = {};
    for (const [key, value] of Object.entries({
      stop_loss_pct: row.stopLossPct,
      take_profit_pct: row.takeProfitPct,
      chandelier_stop_pct: row.chandelierStopPct,
    })) {
      const parsed = Number(value);
      if (value.trim() !== '' && Number.isFinite(parsed)) params[key] = parsed;
    }
    if (Object.keys(params).length === 0) continue;
    const existing = out[code] || {};
    out[code] = { ...existing, params: { ...asRecord(existing.params), ...params } };
  }
  return out;
}

export interface GlobalStrategyPanelProps {
  className?: string;
}

export const GlobalStrategyPanel: React.FC<GlobalStrategyPanelProps> = ({ className = '' }) => {
  const [config, setConfig] = useState<GlobalStrategyConfig | null>(null);
  const [review, setReview] = useState<GlobalStrategyReview | null>(null);
  const [state, setState] = useState<Record<string, Record<string, any>>>({});
  const [audit, setAudit] = useState<Array<Record<string, any>>>([]);
  const [rowsText, setRowsText] = useState('[]');
  const [positionsText, setPositionsText] = useState('[]');
  const [featuresText, setFeaturesText] = useState('{}');
  const [paramRows, setParamRows] = useState<ParamRow[]>([{ ...EMPTY_PARAM }]);
  const [result, setResult] = useState<GlobalStrategyCycleResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [settleCycleId, setSettleCycleId] = useState('');
  const [settleText, setSettleText] = useState('{}');
  const [settleNote, setSettleNote] = useState<string | null>(null);

  const refreshReadonly = useCallback(async () => {
    const [cfg, rv, st, au] = await Promise.allSettled([
      globalStrategyApi.getConfig(),
      globalStrategyApi.getReview(),
      globalStrategyApi.getState(),
      globalStrategyApi.getAudit(),
    ]);
    if (cfg.status === 'fulfilled') setConfig(cfg.value);
    if (rv.status === 'fulfilled') setReview(rv.value);
    if (st.status === 'fulfilled') setState(st.value);
    if (au.status === 'fulfilled') setAudit(au.value);
  }, []);

  useEffect(() => {
    void refreshReadonly();
  }, [refreshReadonly]);

  useEffect(() => {
    if (!helpOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setHelpOpen(false);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [helpOpen]);

  const updateParam = (index: number, patch: Partial<ParamRow>) => {
    setParamRows((prev) => prev.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  };

  const handleRun = async () => {
    setError(null);
    setRunning(true);
    try {
      const fourPriceRows = parseJsonArray(rowsText);
      const positions = parseJsonArray(positionsText);
      const features = parseJsonObject(featuresText);
      const merged = mergeParamsIntoFeatures(features, paramRows);
      const res = await globalStrategyApi.runCycle({
        fourPriceRows,
        positions,
        features: merged,
        dryRun: true,
        authorized: false,
      });
      setResult(res);
      setSettleCycleId(res.cycleId);
      await refreshReadonly();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setRunning(false);
    }
  };

  const handleSettle = async () => {
    setSettleNote(null);
    if (!settleCycleId.trim()) {
      setSettleNote('请先填写周期 ID');
      return;
    }
    try {
      const actualByCode = parseJsonObject(settleText);
      const res = await globalStrategyApi.settleCycle(settleCycleId.trim(), { actualByCode });
      setSettleNote(`已回填 ${res.settled} 只，剩余 pending ${res.pending} 只`);
      await refreshReadonly();
    } catch (exc) {
      setSettleNote(exc instanceof Error ? exc.message : String(exc));
    }
  };

  /** 真实 T+1 回填：前端只触发，判定口径由后端证据模块负责；默认不回填当日。 */
  const handleAutoSettle = async () => {
    setSettleNote(null);
    try {
      const res = await globalStrategyApi.runSettlement({});
      setSettleNote(
        `真实回填：处理 ${res.processedCycles} 周期 / 回填 ${res.settledRecords} 只，` +
        `pending ${res.pendingRecords} 只（严格 T+1）`,
      );
      await refreshReadonly();
    } catch (exc) {
      setSettleNote(exc instanceof Error ? exc.message : String(exc));
    }
  };

  const selection = useMemo(() => asRecord(result?.pipeline?.selection), [result]);
  const signals = useMemo(() => asRecord(result?.review?.signals), [result]);
  const exits = useMemo(() => asRecord(result?.review?.exits), [result]);
  const dispatchReview = useMemo(() => asRecord(result?.review?.dispatch), [result]);
  const stateCodes = Object.keys(state).sort();
  const auditRows = audit.slice(0, 8);

  return (
    <section className={cn('rounded-xl border border-border/60 bg-card/70 p-4', className)} data-testid="global-strategy-panel">
      <DashboardPanelHeader
        eyebrow="QUANT STRATEGY"
        title="全局最优策略 · 周期控制台"
        actions={
          <>
            <Tooltip content="口径 / 安全边界 / 参数说明">
              <span className="inline-flex">
                <button
                  type="button"
                  data-testid="global-strategy-help-trigger"
                  aria-label="查看策略口径说明"
                  aria-expanded={helpOpen}
                  onClick={() => setHelpOpen(true)}
                  className="rounded-md border border-border/50 bg-background/60 p-1.5 text-muted-text transition-colors hover:border-primary/50 hover:text-primary"
                >
                  <CircleHelp aria-hidden="true" className="h-3.5 w-3.5" />
                </button>
              </span>
            </Tooltip>
            <button
              type="button"
              onClick={() => void refreshReadonly()}
              className="inline-flex items-center gap-1 rounded-md border border-border/50 px-2 py-1 text-caption text-muted-text hover:text-foreground"
            >
              <RefreshCw aria-hidden="true" className="h-3 w-3" /> 刷新
            </button>
          </>
        }
      />

      <p className="mb-3 rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-caption leading-5 text-amber-500/90">
        固定预览模式：不建提醒规则、不下单。真正落地需服务端总闸与显式授权，只能在 API/部署侧完成。
        {config?.serverDispatchGate === false ? ' 当前服务端总闸关闭。' : ''}
      </p>

      <div className="grid gap-3 lg:grid-cols-3">
        <label className="block text-caption text-muted-text">
          四价榜行（JSON 数组）
          <textarea
            data-testid="gs-rows-input"
            value={rowsText}
            onChange={(e) => setRowsText(e.target.value)}
            rows={6}
            spellCheck={false}
            className="mt-1 w-full rounded-lg border border-border/60 bg-background/60 p-2 font-mono text-caption text-foreground"
          />
        </label>
        <label className="block text-caption text-muted-text">
          持仓行（JSON 数组）
          <textarea
            data-testid="gs-positions-input"
            value={positionsText}
            onChange={(e) => setPositionsText(e.target.value)}
            rows={6}
            spellCheck={false}
            className="mt-1 w-full rounded-lg border border-border/60 bg-background/60 p-2 font-mono text-caption text-foreground"
          />
        </label>
        <label className="block text-caption text-muted-text">
          衍生特征（JSON 对象）
          <textarea
            data-testid="gs-features-input"
            value={featuresText}
            onChange={(e) => setFeaturesText(e.target.value)}
            rows={6}
            spellCheck={false}
            className="mt-1 w-full rounded-lg border border-border/60 bg-background/60 p-2 font-mono text-caption text-foreground"
          />
        </label>
      </div>

      <div className="mt-3 rounded-lg border border-border/50 bg-background/40 p-3">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-caption font-semibold text-foreground">逐票止盈止损参数（覆盖全局配置）</span>
          <button
            type="button"
            onClick={() => setParamRows((prev) => [...prev, { ...EMPTY_PARAM }])}
            className="rounded border border-border/60 px-2 py-0.5 text-caption text-muted-text hover:text-primary"
          >
            + 添加
          </button>
        </div>
        <div className="space-y-1.5">
          {paramRows.map((row, index) => (
            <div key={index} className="flex flex-wrap items-center gap-1.5">
              <input
                aria-label={`标的 ${index + 1} 代码`}
                placeholder="股票代码"
                value={row.code}
                onChange={(e) => updateParam(index, { code: e.target.value })}
                className="w-28 rounded border border-border/60 bg-background/60 px-2 py-1 font-mono text-caption"
              />
              <input
                aria-label={`标的 ${index + 1} 止损百分比`}
                placeholder="止损%"
                value={row.stopLossPct}
                onChange={(e) => updateParam(index, { stopLossPct: e.target.value })}
                className="w-24 rounded border border-border/60 bg-background/60 px-2 py-1 font-mono text-caption"
              />
              <input
                aria-label={`标的 ${index + 1} 止盈百分比`}
                placeholder="止盈%"
                value={row.takeProfitPct}
                onChange={(e) => updateParam(index, { takeProfitPct: e.target.value })}
                className="w-24 rounded border border-border/60 bg-background/60 px-2 py-1 font-mono text-caption"
              />
              <input
                aria-label={`标的 ${index + 1} 吊灯止损百分比`}
                placeholder="吊灯%"
                value={row.chandelierStopPct}
                onChange={(e) => updateParam(index, { chandelierStopPct: e.target.value })}
                className="w-24 rounded border border-border/60 bg-background/60 px-2 py-1 font-mono text-caption"
              />
              {paramRows.length > 1 ? (
                <button
                  type="button"
                  aria-label={`删除标的 ${index + 1}`}
                  onClick={() => setParamRows((prev) => prev.filter((_, i) => i !== index))}
                  className="text-caption text-muted-text hover:text-danger"
                >
                  删除
                </button>
              ) : null}
            </div>
          ))}
        </div>
      </div>

      <div className="mt-3 flex items-center gap-2">
        <button
          type="button"
          data-testid="gs-run-button"
          onClick={() => void handleRun()}
          disabled={running}
          className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-1.5 text-caption font-medium text-primary-foreground disabled:opacity-50"
        >
          <Play aria-hidden="true" className="h-3 w-3" /> {running ? '运行中…' : '运行预览'}
        </button>
        {error ? <span data-testid="gs-error" className="text-caption text-danger">{error}</span> : null}
      </div>

      {result ? (
        <div data-testid="gs-result" className="mt-3 rounded-lg border border-border/50 bg-background/40 p-3">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-caption text-muted-text">
            <span className="font-mono text-foreground">{result.cycleId}</span>
            <span>状态：<span className="text-foreground">{result.status}</span></span>
            <span>候选 {num(selection.evaluated)} → 入选 {num(selection.selected)}</span>
            <span>信号 {num(signals.total)}</span>
            <span>退出动作 {JSON.stringify(asRecord(exits.byAction))}</span>
            <span data-testid="gs-dispatch-state">
              落地：请求 {String(result.dispatchRequested)} / 执行 {String(result.dispatchExecuted)}
              {dispatchReview.byMode ? ` · ${JSON.stringify(dispatchReview.byMode)}` : ''}
            </span>
          </div>
        </div>
      ) : null}

      <div className="mt-4 grid gap-3 lg:grid-cols-2">
        <div className="rounded-lg border border-border/50 bg-background/40 p-3" data-testid="gs-review">
          <h4 className="mb-2 flex items-center gap-1.5 text-caption font-semibold text-foreground">
            <Activity aria-hidden="true" className="h-3.5 w-3.5" /> 影子复盘
          </h4>
          <p className="text-caption leading-5 text-muted-text">
            已结算 {num(asRecord(review?.records).settled)} / 触发 {num(asRecord(review?.signals).triggered)} ·
            命中 {num(asRecord(review?.signals).hit)} · 误报 {num(asRecord(review?.signals).falseAlarm)} ·
            漏报 {num(asRecord(review?.signals).missed)}
          </p>
          <p className="mt-1 text-caption text-muted-text">
            命中率 {fmtPct(asRecord(review?.signals).hitRate)} ·
            误报率 {fmtPct(asRecord(review?.signals).falseAlarmRate)}
          </p>
          {(review?.calibrationSuggestions || []).length > 0 ? (
            <ul className="mt-2 space-y-1 text-caption text-amber-500/90">
              {review?.calibrationSuggestions?.map((s, i) => <li key={i}>· {s}</li>)}
            </ul>
          ) : null}
        </div>

        <div className="rounded-lg border border-border/50 bg-background/40 p-3">
          <div className="mb-2 flex items-center justify-between gap-2">
            <h4 className="text-caption font-semibold text-foreground">事后回填（T+1 真实结果）</h4>
            <button
              type="button"
              data-testid="gs-auto-settle-button"
              onClick={() => void handleAutoSettle()}
              className="rounded-md border border-border/60 px-2 py-1 text-caption text-muted-text hover:text-primary"
            >
              真实 T+1 回填
            </button>
          </div>
          <div className="flex gap-1.5">
            <input
              aria-label="周期 ID"
              placeholder="周期 ID"
              value={settleCycleId}
              onChange={(e) => setSettleCycleId(e.target.value)}
              className="min-w-0 flex-1 rounded border border-border/60 bg-background/60 px-2 py-1 font-mono text-caption"
            />
          </div>
          <textarea
            data-testid="gs-settle-input"
            aria-label="实际行情"
            value={settleText}
            onChange={(e) => setSettleText(e.target.value)}
            rows={3}
            spellCheck={false}
            placeholder={'{"600000":{"open":10.2,"high":10.9,"low":10.1,"close":10.55}}'}
            className="mt-1.5 w-full rounded border border-border/60 bg-background/60 p-2 font-mono text-caption"
          />
          <button
            type="button"
            data-testid="gs-settle-button"
            onClick={() => void handleSettle()}
            className="mt-1.5 rounded-md border border-border/60 px-2 py-1 text-caption text-muted-text hover:text-primary"
          >
            回填结果
          </button>
          {settleNote ? <span className="ml-2 text-caption text-muted-text">{settleNote}</span> : null}
        </div>
      </div>

      <div className="mt-3 grid gap-3 lg:grid-cols-2">
        <div className="rounded-lg border border-border/50 bg-background/40 p-3">
          <h4 className="mb-2 text-caption font-semibold text-foreground">峰值与动态线（{stateCodes.length}）</h4>
          <div className="max-h-36 overflow-y-auto text-caption text-muted-text">
            {stateCodes.length === 0 ? <p>暂无状态</p> : stateCodes.map((code) => {
              const s = state[code] || {};
              return (
                <div key={code} className="flex flex-wrap gap-x-3 border-b border-border/30 py-1">
                  <span className="font-mono text-foreground">{code}</span>
                  <span>峰值 {num(s.peakPrice)}</span>
                  <span>止损 {num(s.dynamicStop)}</span>
                  <span>目标 {num(s.dynamicTarget)}</span>
                </div>
              );
            })}
          </div>
        </div>
        <div className="rounded-lg border border-border/50 bg-background/40 p-3">
          <h4 className="mb-2 text-caption font-semibold text-foreground">落地审计（{audit.length}）</h4>
          <div className="max-h-36 overflow-y-auto text-caption text-muted-text">
            {auditRows.length === 0 ? <p>暂无审计记录</p> : auditRows.map((row, i) => (
              <div key={i} className="flex flex-wrap gap-x-3 border-b border-border/30 py-1">
                <span className="font-mono">{String(row.cycleId || '').slice(-12)}</span>
                <span>{String(row.stockCode || '')}</span>
                <span>{String(row.mode || '')}</span>
                <span>{String(row.alertType || '')}</span>
              </div>
            ))}
          </div>
        </div>
      </div>

      <Modal
        open={helpOpen}
        onCancel={() => setHelpOpen(false)}
        title="全局最优策略 · 口径与安全边界"
        width={640}
        footer={null}
        bodyClassName="sm:px-6"
      >
        <div className="space-y-3 text-caption leading-6 text-secondary-text" data-testid="gs-help-content">
          <p>本面板运行完整链路：四价榜候选 → 多因子选股 → 盯盘信号 → HLC 动态止盈止损 → 冷却去重 → 影子记录 → 迭代复盘。</p>
          {(config?.principles || []).map((p, i) => <p key={i}>· {p}</p>)}
          <p>逐票参数以小数填写（如止损 0.05 表示 5%），会合并进对应标的的 features.params，仅影响该票止盈止损判定。</p>
          <p className="rounded-lg border border-border/60 bg-muted/20 px-3 py-2">
            命中率只有在用真实行情完成「事后回填」后才有意义；未回填时显示 --，不臆造战绩。
          </p>
        </div>
      </Modal>
    </section>
  );
};

export default GlobalStrategyPanel;
