import type React from 'react';
import { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, ListChecks, RefreshCw, ScrollText, Target, Trash2, TrendingUp } from 'lucide-react';
import { simApi } from '../../api/sim';
import { Button } from '../common/Button';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { InlineAlert } from '../common/InlineAlert';
import { Input } from '../common/Input';
import { Modal } from '../common/Modal';
import { formatDateTime, formatNumber } from '../../utils/format';
import type { SimFollowPayload, SimFollowPlanItem, SimFollowPreset } from '../../types/sim';
import { Cell, DataTable, pnlClass, Row, SimMetricStrip, SimSection } from './shared';
import { SymbolLink } from './SymbolLink';
import { uiText } from '../../i18n/translate';

interface SimFollowPanelProps {
  accountId: number | null;
  onChanged: () => Promise<void> | void;
  /** 外部刷新信号：变化时重新拉取清单（用于中控台页签的刷新按钮） */
  refreshToken?: number;
}

const STATUS_TONE: Record<string, string> = {
  following: 'border-cyan/40 bg-cyan/10 text-cyan',
  holding: 'border-warning/40 bg-warning/10 text-warning',
  selling: 'border-primary/40 bg-primary/10 text-primary',
  closed: 'border-success/40 bg-success/10 text-success',
  cancelled: 'border-border/60 bg-muted/40 text-muted-text',
};

const fmtPrice = (value: number | null | undefined): string =>
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '--';

const fmtPct = (value: number | null | undefined, digits = 2): string =>
  typeof value === 'number' && Number.isFinite(value) ? `${value > 0 ? '+' : ''}${value.toFixed(digits)}%` : '--';

const planDate = (value?: string | null): string => String(value || '').slice(0, 10) || '--';

/**
 * 标的单元格：代码（可点开走势图）+ 中文名称。
 *
 * SymbolLink 本身只渲染代码（名称只用于跳转与悬停），清单里必须把名称显式写出来，
 * 否则一屏全是可以点但认不出的六位数字。
 */
const SymbolCell: React.FC<{ code: string; name?: string | null }> = ({ code, name }) => (
  <span className="inline-flex flex-wrap items-center gap-x-1.5">
    <SymbolLink code={code} name={name} />
    {name ? <span className="text-xs text-secondary-text">{name}</span> : null}
  </span>
);

/** 明细行：标签 + 值（表单式对齐，读数不跳）。 */
const Field: React.FC<{ label: string; value: React.ReactNode; hint?: React.ReactNode; tone?: string }> = ({
  label,
  value,
  hint,
  tone = '',
}) => (
  <div className="min-w-0 rounded-md border border-border/50 bg-background/35 px-3 py-2">
    <div className="truncate text-labelToken text-muted-text">{label}</div>
    <div className={`mt-0.5 font-mono text-sm font-semibold tabular-nums ${tone || 'text-foreground'}`}>{value}</div>
    {hint ? <div className="mt-0.5 text-caption leading-4 text-muted-text">{hint}</div> : null}
  </div>
);

/**
 * 交易计划明细（确认跟随前必读）。
 *
 * 需求：跟随前要把「标的名+代码、计划买入价、计划买入数量、计划卖出价、交易逻辑、
 * 风险提示」等全部交易细节摆清楚，再让用户一键确认。这里把预设参数、预测口径与
 * 数据时间一并摊开，避免用户只看到一个「跟随」按钮就下单。
 */
const PlanDetail: React.FC<{
  preset: Partial<SimFollowPreset> & { symbol: string; name?: string };
  lotSize: number;
  lots: number;
  onLots?: (lots: number) => void;
  editable: boolean;
}> = ({ preset, lotSize, lots, onLots, editable }) => {
  const buyPrice = Number(preset.buyPrice || 0);
  const quantity = lots * lotSize;
  const buyAmount = buyPrice * quantity;
  const sellPrice = Number(preset.sellPrice || 0);
  const profit = (sellPrice - buyPrice) * quantity;
  const profitPct = buyPrice > 0 ? ((sellPrice / buyPrice - 1) * 100) : 0;
  const budget = Number(preset.budget || 0);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-mono text-lg font-bold text-foreground">{preset.symbol}</span>
        <span className="text-base font-semibold text-foreground">{preset.name || '--'}</span>
        <span className="rounded border border-border/60 bg-background/50 px-1.5 py-0.5 text-caption text-muted-text">
          {uiText('auto.components.2286')} {preset.predSourceLabel || '--'}
        </span>
        {preset.grade ? (
          <span className="rounded border border-cyan/40 bg-cyan/10 px-1.5 py-0.5 text-caption text-cyan">
            {uiText('auto.components.2287')} {preset.grade}
          </span>
        ) : null}
      </div>

      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        <Field label={uiText('auto.components.2288')} value={`${fmtPrice(buyPrice)} 元`} hint={`预测最低 ${fmtPrice(preset.predLow)} × (1+容差)`} />
        <Field label={uiText('auto.components.2289')} value={`${fmtPrice(sellPrice)} 元`} hint={`预测最高 ${fmtPrice(preset.predHigh)} × (1−容差)`} />
        <Field
          label={uiText('auto.components.2290')}
          value={`${formatNumber(quantity, 0)} 股`}
          hint={`${lots} 手 · 每手 ${lotSize} 股`}
        />
        <Field label={uiText('auto.components.2291')} value={`${formatNumber(buyAmount, 2)} 元`} hint={`单笔预算 ${formatNumber(budget, 0)} 元`} />
        <Field
          label={uiText('auto.components.2292')}
          value={`${formatNumber(sellPrice * quantity, 2)} 元`}
          tone="text-danger"
        />
        <Field
          label={uiText('auto.components.1953')}
          value={`${fmtPct(profitPct)} · ${formatNumber(profit, 2)} 元`}
          hint={uiText('auto.components.2293')}
          tone={pnlClass(profit)}
        />
        <Field label={uiText('auto.components.2294')} value={`${fmtPrice(preset.stopPrice)} 元`} hint={uiText('auto.components.2295')} />
        <Field label={uiText('auto.components.2296')} value={`${fmtPrice(preset.close)} · ${fmtPct(preset.changePct)}`} tone={pnlClass(preset.changePct)} />
        <Field label={uiText('auto.components.2297')} value={preset.entryLabel || '--'} hint={`时机分 ${formatNumber(preset.entryScore, 1)}`} />
        <Field label={uiText('auto.components.2298')} value={`${formatNumber(preset.score, 1)} · ${formatNumber(preset.riskRewardRatio, 2)}`} />
        <Field label={uiText('auto.components.1103')} value={`${formatNumber(preset.probabilityPct, 1)}%`} hint={uiText('auto.components.2299')} />
        <Field
          label={uiText('auto.components.2300')}
          value={`${formatNumber(preset.amplitudePct, 1)}% · ${formatNumber(preset.turnoverRate, 1)}%`}
          hint={`趋势分 ${formatNumber(preset.trendScore, 1)}`}
        />
      </div>

      {editable && onLots ? (
        <div className="flex flex-wrap items-end gap-2 rounded-md border border-border/50 bg-background/35 px-3 py-2">
          <div className="w-40">
            <Input
              label={`跟随手数（每手 ${lotSize} 股）`}
              type="number"
              min="1"
              step="1"
              value={String(lots)}
              onChange={(event) => {
                const parsed = Number.parseInt(event.target.value || '0', 10);
                onLots(Number.isFinite(parsed) && parsed > 0 ? parsed : 1);
              }}
            />
          </div>
          <p className="pb-2 text-caption leading-5 text-muted-text">
            {uiText('auto.components.2301')}
          </p>
        </div>
      ) : null}

      <div className="rounded-md border border-border/50 bg-background/35 px-3 py-2">
        <div className="flex items-center gap-1.5 text-labelToken font-semibold text-secondary-text">
          <Target className="h-3.5 w-3.5" /> {uiText('auto.components.2302')}
        </div>
        <p className="mt-1 whitespace-pre-wrap text-xs leading-5 text-secondary-text">{preset.logic || '--'}</p>
        {(preset.entryReasons || []).length ? (
          <p className="mt-1 text-caption leading-5 text-muted-text">{uiText('auto.components.2303')}{(preset.entryReasons || []).join('；')}</p>
        ) : null}
      </div>

      <div className="rounded-md border border-warning/40 bg-warning/10 px-3 py-2">
        <div className="flex items-center gap-1.5 text-labelToken font-semibold text-warning">
          <AlertTriangle className="h-3.5 w-3.5" /> {uiText('auto.components.1136')}
        </div>
        <p className="mt-1 whitespace-pre-wrap text-xs leading-5 text-secondary-text">{preset.risk || '--'}</p>
      </div>

      <p className="text-caption leading-5 text-muted-text">
        {uiText('auto.components.2304')} {preset.generatedAt ? formatDateTime(preset.generatedAt) : '--'}{uiText('auto.components.2305')}
      </p>
    </div>
  );
};

/**
 * 跟随交易清单。
 *
 * 一眼看到「跟什么、买在哪、卖在哪、为什么、多大风险」，确认后一键按预设参数执行：
 * 买入 → 次一交易日自动挂卖单（详见后端 src/sim_trading/follow_plans.py）。
 */
export const SimFollowPanel: React.FC<SimFollowPanelProps> = ({ accountId, onChanged, refreshToken = 0 }) => {
  const [payload, setPayload] = useState<SimFollowPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<SimFollowPreset | null>(null);
  const [lots, setLots] = useState(1);
  const [detail, setDetail] = useState<SimFollowPlanItem | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<SimFollowPlanItem | null>(null);
  const [clearOpen, setClearOpen] = useState(false);
  const load = useCallback(async () => {
    if (!accountId) {
      setPayload(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const data = await simApi.listFollowPlans(accountId);
      setPayload(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : '跟随清单加载失败');
    } finally {
      setLoading(false);
    }
  }, [accountId]);

  useEffect(() => {
    void load();
  }, [load, refreshToken]);

  const openConfirm = (plan: SimFollowPreset) => {
    setNotice(null);
    setConfirming(plan);
    const size = plan.lotSize || 100;
    setLots(Math.max(1, Math.round((plan.buyQuantity || size) / size)));
  };

  const submitFollow = async () => {
    if (!accountId || !confirming) return;
    setBusy(true);
    try {
      const lotSize = confirming.lotSize || 100;
      const result = await simApi.followPlan(accountId, confirming.symbol, lots * lotSize);
      setConfirming(null);
      setNotice(
        `${confirming.symbol} ${confirming.name} 已跟随：${fmtPrice(result.order.limitPrice)} 限价买入 `
        + `${formatNumber(result.order.quantity, 0)} 股，成交后次日自动挂 ${fmtPrice(confirming.sellPrice)} 卖出。`,
      );
      await load();
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '跟随下单失败');
    } finally {
      setBusy(false);
    }
  };

  const cancelPlan = async (plan: SimFollowPlanItem) => {
    if (!accountId) return;
    setBusy(true);
    try {
      await simApi.cancelFollowPlan(accountId, plan.id);
      setNotice(`${plan.symbol} 的跟随计划已取消。`);
      await load();
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '取消失败');
    } finally {
      setBusy(false);
    }
  };

  const deletePlan = async () => {
    if (!accountId || !deleteTarget) return;
    setBusy(true);
    try {
      await simApi.deleteFollowPlan(accountId, deleteTarget.id);
      setNotice(`${deleteTarget.symbol} 的跟随记录已删除。`);
      setDeleteTarget(null);
      await load();
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '删除失败');
      setDeleteTarget(null);
    } finally {
      setBusy(false);
    }
  };

  const clearFinished = async () => {
    if (!accountId) return;
    setBusy(true);
    try {
      const result = await simApi.clearFollowPlans(accountId);
      setNotice(result.deleted ? `已清除 ${result.deleted} 条已结束记录。` : '没有可清除的已结束记录。');
      setClearOpen(false);
      await load();
      await onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : '清除失败');
      setClearOpen(false);
    } finally {
      setBusy(false);
    }
  };

  if (!accountId) {
    return (
      <SimSection title={uiText('auto.components.2306')} subtitle={uiText('auto.components.2307')} icon={ListChecks}>
        <p className="text-xs text-muted-text">{uiText('auto.components.2308')}</p>
      </SimSection>
    );
  }

  const equity = payload?.equity || {};
  const activeCount = (payload?.followed || []).filter((item) =>
    ['following', 'holding', 'selling'].includes(item.status),
  ).length;
  const finishedCount = (payload?.followed || []).length - activeCount;

  return (
    <div className="space-y-3">
      <SimMetricStrip
        metrics={[
          { label: '可用资金', value: formatNumber(Number(equity.cash_available || 0), 2), tone: 'primary' },
          {
            label: '单笔预算',
            value: formatNumber(payload?.budgetPerPlan || 0, 0),
            hint: `总权益 ${payload?.budgetPct ?? 12}%`,
          },
          { label: '清单标的', value: `${payload?.plans.length ?? 0} 只`, hint: '每轮刷新候选' },
          { label: '进行中跟随', value: `${activeCount} 笔` },
        ]}
      />

      {error ? <InlineAlert variant="danger" message={error} /> : null}
      {notice ? <InlineAlert variant="success" message={notice} /> : null}

      <SimSection
        title={uiText('auto.components.2309')}
        subtitle={uiText('auto.components.2310')}
        icon={ListChecks}
        actions={
          <div className="flex items-center gap-2">
            <span className="text-caption text-muted-text">
              {payload?.tradeDate ? `行情 ${payload.tradeDate}` : ''}
              {payload?.generatedAt ? ` · 生成 ${formatDateTime(payload.generatedAt)}` : ''}
            </span>
            <Button size="sm" variant="secondary" onClick={() => void load()} isLoading={loading}>
              <RefreshCw className="mr-1 h-3.5 w-3.5" /> 刷新
            </Button>
          </div>
        }
      >
        <DataTable
          head={['标的', '现价', '计划买入', '计划数量', '计划卖出', '预期空间', '买点时机', '口径', '状态', '操作']}
          isEmpty={!payload?.plans.length}
          empty={
            loading
              ? '清单加载中…'
              : payload?.candidatesReady === false
                ? '清单正在后台生成（首次约 1 分钟），完成后会自动显示，也可点右上角「刷新」。'
                : '当前没有可跟随的预设标的，稍后刷新重试。'
          }
          minWidthClass="min-w-[980px]"
        >
          {(payload?.plans || []).map((plan) => {
            const tracked = plan.followed || null;
            const canFollow = !tracked || !['following', 'holding', 'selling'].includes(tracked.status);
            return (
              <Row key={plan.symbol}>
                <Cell>
                  <SymbolCell code={plan.symbol} name={plan.name} />
                </Cell>
                <Cell className="font-mono tabular-nums">{fmtPrice(plan.close)}</Cell>
                <Cell className="font-mono font-semibold tabular-nums text-cyan">{fmtPrice(plan.buyPrice)}</Cell>
                <Cell className="font-mono tabular-nums">{formatNumber(plan.buyQuantity, 0)}</Cell>
                <Cell className="font-mono font-semibold tabular-nums text-danger">{fmtPrice(plan.sellPrice)}</Cell>
                <Cell className={`font-mono tabular-nums ${pnlClass(plan.expectedProfitPct)}`}>
                  {fmtPct(plan.expectedProfitPct)}
                </Cell>
                <Cell>
                  <span className="text-xs text-secondary-text">{plan.entryLabel}</span>
                  <span className="ml-1 font-mono text-caption text-muted-text">{formatNumber(plan.entryScore, 0)}</span>
                </Cell>
                <Cell>
                  <span className="rounded border border-border/60 bg-background/50 px-1.5 py-0.5 text-caption text-muted-text">
                    {plan.predSourceLabel}
                  </span>
                </Cell>
                <Cell>
                  {tracked ? (
                    <span className={`rounded border px-1.5 py-0.5 text-caption ${STATUS_TONE[tracked.status] || ''}`}>
                      {tracked.statusLabel}
                    </span>
                  ) : (
                    <span className="text-caption text-muted-text">{uiText('auto.components.2311')}</span>
                  )}
                </Cell>
                <Cell>
                  {canFollow ? (
                    <Button size="xsm" variant="primary" onClick={() => openConfirm(plan)}>
                      {uiText('auto.components.2154')}
                    </Button>
                  ) : (
                    <Button size="xsm" variant="ghost" onClick={() => tracked && setDetail(tracked)}>
                      {uiText('auto.components.2240')}
                    </Button>
                  )}
                </Cell>
              </Row>
            );
          })}
        </DataTable>
      </SimSection>

      <SimSection
        title={uiText('auto.components.2312')}
        subtitle={uiText('auto.components.2313')}
        icon={TrendingUp}
        bodyClassName="pt-2"
        actions={
          <Button
            size="sm"
            variant="ghost"
            disabled={busy || finishedCount <= 0}
            onClick={() => setClearOpen(true)}
          >
            <Trash2 className="mr-1 h-3.5 w-3.5" /> 清除已结束{finishedCount > 0 ? `（${finishedCount}）` : ''}
          </Button>
        }
      >
        <DataTable
          head={['标的', '状态', '买入（计划 / 成交）', '卖出（计划 / 成交）', '买入日 / 卖出日', '已实现盈亏', '备注', '操作']}
          isEmpty={!payload?.followed.length}
          empty="还没有跟随记录；在上方清单点「跟随」即可按预设参数执行。"
          minWidthClass="min-w-[860px]"
        >
          {(payload?.followed || []).map((item) => (
            <Row key={item.id}>
              <Cell>
                <SymbolCell code={item.symbol} name={item.name} />
              </Cell>
              <Cell>
                <span className={`rounded border px-1.5 py-0.5 text-caption ${STATUS_TONE[item.status] || ''}`}>
                  {item.statusLabel}
                </span>
              </Cell>
              <Cell className="font-mono tabular-nums">
                {fmtPrice(item.buyPrice)}
                {item.filledBuyPrice ? <span className="text-muted-text"> → {fmtPrice(item.filledBuyPrice)}</span> : null}
              </Cell>
              <Cell className="font-mono tabular-nums">
                {fmtPrice(item.sellPrice)}
                {item.filledSellPrice ? <span className="text-muted-text"> → {fmtPrice(item.filledSellPrice)}</span> : null}
              </Cell>
              <Cell className="font-mono text-caption tabular-nums">
                {planDate(item.buyTargetDate)} / {planDate(item.sellTargetDate)}
              </Cell>
              <Cell className={`font-mono tabular-nums ${pnlClass(item.realizedPnl)}`}>
                {item.realizedPnl ? formatNumber(item.realizedPnl, 2) : '--'}
              </Cell>
              <Cell className="max-w-[220px] truncate text-caption text-muted-text" >{item.note || '--'}</Cell>
              <Cell>
                <div className="flex items-center gap-1.5">
                  <Button size="xsm" variant="ghost" onClick={() => setDetail(item)}>
                    <ScrollText className="h-3.5 w-3.5" />
                  </Button>
                  {['following', 'holding', 'selling'].includes(item.status) ? (
                    <Button size="xsm" variant="secondary" disabled={busy} onClick={() => void cancelPlan(item)}>
                      {uiText('auto.components.295')}
                    </Button>
                  ) : (
                    <Button
                      size="xsm"
                      variant="ghost"
                      disabled={busy}
                      aria-label={`删除 ${item.symbol} 跟随记录`}
                      onClick={() => setDeleteTarget(item)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  )}
                </div>
              </Cell>
            </Row>
          ))}
        </DataTable>
      </SimSection>

      {/* ── 跟随前确认：完整交易明细（需求 2/3）──────────────────────────── */}
      <Modal
        open={Boolean(confirming)}
        size="large"
        title={`跟随确认 · ${confirming?.symbol || ''} ${confirming?.name || ''}`}
        onCancel={() => setConfirming(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setConfirming(null)}>
              取消
            </Button>
            <Button variant="primary" isLoading={busy} onClick={() => void submitFollow()}>
              确认跟随并下单
            </Button>
          </>
        }
      >
        {confirming ? (
          <PlanDetail
            preset={confirming}
            lotSize={confirming.lotSize || 100}
            lots={lots}
            onLots={setLots}
            editable
          />
        ) : null}
      </Modal>

      {/* ── 已跟随计划回看（参数为跟随那一刻冻结的版本）──────────────────── */}
      <Modal
        open={Boolean(detail)}
        size="large"
        title={`跟随明细 · ${detail?.symbol || ''} ${detail?.name || ''}`}
        onCancel={() => setDetail(null)}
        footer={
          <Button variant="secondary" onClick={() => setDetail(null)}>
            关闭
          </Button>
        }
      >
        {detail ? (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-caption text-muted-text">
              <span className={`rounded border px-1.5 py-0.5 ${STATUS_TONE[detail.status] || ''}`}>
                {detail.statusLabel}
              </span>
              <span>{uiText('auto.components.2314')} {detail.createdAt ? formatDateTime(detail.createdAt) : '--'}</span>
              {detail.note ? <span>· {detail.note}</span> : null}
            </div>
            <PlanDetail
              preset={{ ...(detail.preset || {}), symbol: detail.symbol, name: detail.name }}
              lotSize={detail.preset?.lotSize || 100}
              lots={Math.max(1, Math.round(detail.buyQuantity / (detail.preset?.lotSize || 100)))}
              editable={false}
            />
          </div>
        ) : null}
      </Modal>

      <ConfirmDialog
        isOpen={Boolean(deleteTarget)}
        title={uiText('auto.components.2735')}
        message={`确认删除 ${deleteTarget?.symbol || ''} ${deleteTarget?.name || ''} 这条跟随记录？只清掉记录列表，历史委托与成交仍保留。`}
        confirmText={busy ? uiText('auto.components.2736') : uiText('auto.components.1284')}
        isDanger
        confirmDisabled={busy}
        onCancel={() => {
          if (!busy) setDeleteTarget(null);
        }}
        onConfirm={() => void deletePlan()}
      />

      <ConfirmDialog
        isOpen={clearOpen}
        title={uiText('auto.components.2737')}
        message={`确认清除 ${finishedCount} 条已完成 / 已取消的跟随记录？进行中的计划会保留，历史委托与成交不受影响。`}
        confirmText={busy ? uiText('auto.components.2738') : uiText('auto.components.1991')}
        isDanger
        confirmDisabled={busy}
        onCancel={() => {
          if (!busy) setClearOpen(false);
        }}
        onConfirm={() => void clearFinished()}
      />
    </div>
  );
};

export default SimFollowPanel;
