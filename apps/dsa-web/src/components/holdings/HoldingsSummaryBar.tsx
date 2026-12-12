import { useState, type ReactNode } from 'react';
import { ChevronDown, ChevronRight, RefreshCw } from 'lucide-react';
import type { HoldingsOverview, HoldingsSummary, HoldingView } from '../../hooks/useHoldingsOverview';
import { cn } from '../../utils/cn';
import { Button } from '../common/Button';
import { PositionQuickActions } from './PositionQuickActions';
import { HoldingAlertBanner } from './HoldingAlertBanner';
import { alertRowClass, fmtCompactMoney, fmtPct, fmtPrice, fmtQty, pctToneClass } from './formatters';
import { uiText } from '../../i18n/translate';
import { portfolioApi } from '../../api/portfolio';
import { toApiErrorMessage } from '../../api/error';
import { RealHoldingTradeDialog, type RealTradeMode } from './RealHoldingTradeDialog';
import { RealHoldingCashDialog } from './RealHoldingCashDialog';

function todayStr(): string {
  const d = new Date();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

export interface HoldingsSummaryBarProps {
  overview: HoldingsOverview;
  /** 是否显示加仓/减仓/止盈止损/卖出快捷操作 */
  showActions?: boolean;
  defaultOpen?: boolean;
  title?: string;
  /** 右侧附加内容，例如未读告警角标 */
  extra?: ReactNode;
  className?: string;
  /** 点击持仓行股票名/代码 → 中控台切到该股浏览态（2026-11-23 用户反馈） */
  onSelectStock?: (code: string, name?: string) => void;
}

function ThresholdChip({
  label,
  value,
  state,
}: {
  label: string;
  value: number | null;
  state: HoldingView['stopState'];
  }) {
  const tone =
    state === 'breach' ? 'border-danger/50 text-danger' : state === 'near' ? 'border-warning/50 text-warning' : 'border-border/60 text-muted-text';
  return (
    <span className={cn('rounded border px-1 py-0.5 text-[10px] tabular-nums', tone)}>
      {label} {value != null ? fmtPrice(value) : '--'}
      {state === 'breach' ? ' ' + uiText('auto.components.2706') : state === 'near' ? ' ' + uiText('auto.components.2707') : ''}
    </span>
  );
}

/** 单组汇总指标：模拟与真实两段各自按市值加权，不做合并 */
function GroupMetrics({ summary }: { summary: HoldingsSummary }) {
  return (
    <>
      <span className="text-[11px] text-muted-text">
        {uiText('auto.components.1859')} <span className={cn('font-mono tabular-nums', pctToneClass(summary.dayChangePct))}>{fmtPct(summary.dayChangePct)}</span>
      </span>
      <span className="text-[11px] text-muted-text">
        {uiText('auto.components.2708')} <span className={cn('font-mono tabular-nums', pctToneClass(summary.pnlPct))}>{fmtPct(summary.pnlPct)}</span>
      </span>
      <span className="text-[11px] text-muted-text">
        {uiText('auto.components.707')} <span className="font-mono tabular-nums text-foreground">{fmtCompactMoney(summary.marketValue)}</span>
      </span>
      {summary.alertCount > 0 ? (
        <span className="rounded border border-danger/40 bg-danger/10 px-1.5 py-0.5 text-[10px] font-medium text-danger">
          {summary.alertCount} {uiText('auto.components.2709')}
        </span>
      ) : null}
    </>
  );
}

/** 真实持仓行的快捷动作：portfolio 背书 → 平仓/做T/增仓；未导入 → 导入 */
function RealHoldingRowActions({
  holding,
  onTrade,
  onImport,
  importBusy,
}: {
  holding: HoldingView;
  onTrade: (mode: RealTradeMode, holding: HoldingView) => void;
  onImport: (holding: HoldingView) => void;
  importBusy: boolean;
}) {
  if (holding.pendingImport) {
    return (
      <Button variant="outline" size="xsm" onClick={() => onImport(holding)} isLoading={importBusy} title="把这条标记买入导入为 portfolio 持仓">
        导入
      </Button>
    );
  }
  if (!holding.portfolioBacked) return null;
  return (
    <div className="flex flex-wrap items-center gap-1">
      <Button variant="outline" size="xsm" onClick={() => onTrade('close', holding)}>平仓</Button>
      <Button variant="outline" size="xsm" onClick={() => onTrade('t0', holding)}>做T</Button>
      <Button variant="outline" size="xsm" onClick={() => onTrade('add', holding)}>增仓</Button>
    </div>
  );
}

/**
 * 持仓汇总条：四个盯盘模块共用。
 * 「我的持仓」按来源拆成两段——模拟账户仓位与持仓盯盘里标记的真实买入，
 * 两段各自汇总（不混算），收起时只看汇总，展开后是各自的持仓表。
 */
export function HoldingsSummaryBar({
  overview,
  showActions = true,
  defaultOpen = false,
  title = '我的持仓',
  extra,
  className,
  onSelectStock,
}: HoldingsSummaryBarProps) {
  const [open, setOpen] = useState(defaultOpen);
  const {
    holdings,
    realHoldings,
    summary,
    realSummary,
    accountId,
    positions,
    account,
    refresh,
    loading,
    realAccount,
    realAccountId,
    realAccountReady,
  } = overview;

  const [tradeState, setTradeState] = useState<{ mode: RealTradeMode; holding: HoldingView | null } | null>(null);
  const [cashOpen, setCashOpen] = useState(false);
  const [createBusy, setCreateBusy] = useState(false);
  const [importBusy, setImportBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const groups = [
    {
      key: 'sim',
      label: '模拟持仓',
      badgeClass: 'bg-cyan/10 text-cyan',
      items: holdings,
      groupSummary: summary,
      allowActions: showActions,
    },
    {
      key: 'real',
      label: '真实持仓',
      badgeClass: 'bg-warning/10 text-warning',
      items: realHoldings,
      groupSummary: realSummary,
      // 真实持仓走 portfolio 手工记账，行内提供 平仓/做T/增仓/导入
      allowActions: true,
    },
  ].filter((group) => group.groupSummary.count > 0 || (group.key === 'real' && realAccount != null));

  const totalCount = summary.count + realSummary.count;
  // 无任何持仓、也无真实账户时不渲染；有真实账户（仅现金）时保留面板以便资金管理
  if (totalCount === 0 && !realAccount) return null;

  const totalAlertCount = summary.alertCount + realSummary.alertCount;
  const availableCash = account?.cashAvailable ?? 0;
  const realCash = realAccount?.totalCash ?? 0;
  const pendingImportCount = realHoldings.filter((item) => item.pendingImport).length;

  const openTrade = (mode: RealTradeMode, holding: HoldingView | null) => {
    setActionError(null);
    setTradeState({ mode, holding });
  };

  const createRealAccount = async () => {
    setCreateBusy(true);
    setActionError(null);
    try {
      await portfolioApi.createAccount({ name: '真实持仓账户', market: 'cn', baseCurrency: 'CNY' });
      await refresh();
    } catch (err) {
      setActionError(toApiErrorMessage(err, '创建真实账户失败'));
    } finally {
      setCreateBusy(false);
    }
  };

  const importHolding = async (holding: HoldingView) => {
    if (!realAccountId) {
      setActionError('请先创建真实账户，再导入标记买入');
      return;
    }
    setImportBusy(true);
    setActionError(null);
    try {
      const price = holding.avgCost > 0 ? holding.avgCost : holding.price;
      await portfolioApi.createTrade({
        accountId: realAccountId,
        symbol: holding.portfolioSymbol ?? holding.code,
        tradeDate: todayStr(),
        side: 'buy',
        quantity: holding.quantity,
        price: price > 0 ? price : 0,
        market: (holding.portfolioMarket as 'cn') ?? 'cn',
        note: `导入标记买入 ${holding.name || holding.code}`,
      });
      await refresh();
    } catch (err) {
      setActionError(toApiErrorMessage(err, `导入 ${holding.name || holding.code} 失败`));
    } finally {
      setImportBusy(false);
    }
  };

  return (
    <section className={cn('rounded-xl border border-border/70 bg-card/70', className)}>
      <HoldingAlertBanner overview={overview} />
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2">
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          className="flex items-center gap-1 text-xs font-semibold text-foreground"
          aria-expanded={open}
        >
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
          {title}
          <span className="rounded bg-cyan/10 px-1.5 py-0.5 font-mono text-[10px] text-cyan">
            {totalCount} {uiText('auto.components.292')}
          </span>
        </button>
        {totalAlertCount > 0 ? (
          <span className="rounded border border-danger/40 bg-danger/10 px-1.5 py-0.5 text-[10px] font-medium text-danger">
            {uiText('auto.components.541')} {totalAlertCount} {uiText('auto.components.2709')}
          </span>
        ) : null}
        <div className="ml-auto flex items-center gap-2">
          {extra}
          <Button
            variant="ghost"
            size="xsm"
            onClick={() => void refresh()}
            disabled={loading}
            title={uiText('auto.components.2710')}
          >
            <RefreshCw className={cn('h-3 w-3', loading && 'animate-spin')} />
          </Button>
        </div>
      </header>

      {open ? (
        <div className="hidden grid-cols-[minmax(0,1.6fr)_repeat(4,minmax(0,0.9fr))_minmax(0,1.6fr)] gap-2 border-t border-border/60 px-3 py-1.5 text-[10px] text-muted-text sm:grid">
          <span>{uiText('auto.components.702')}</span>
          <span className="text-right">{uiText('auto.components.2711')}</span>
          <span className="text-right">{uiText('auto.components.2712')}</span>
          <span className="text-right">{uiText('auto.components.1859')}</span>
          <span className="text-right">{uiText('auto.components.2708')}</span>
          <span>{uiText('auto.components.2713')}</span>
        </div>
      ) : null}

      {groups.map((group) => (
        <div key={group.key} className="border-t border-border/60">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5">
            <span className={cn('rounded px-1.5 py-0.5 text-[10px] font-medium', group.badgeClass)}>{group.label}</span>
            <span className="font-mono text-[10px] text-muted-text">{group.groupSummary.count} {uiText('auto.components.292')}</span>
            <GroupMetrics summary={group.groupSummary} />
            {group.key === 'real' ? (
              <>
                {realAccount ? (
                  <>
                    <span className="text-[11px] text-muted-text">总资金 <span className="font-mono tabular-nums text-foreground">{fmtCompactMoney(realAccount.totalEquity)}</span></span>
                    <span className="text-[11px] text-muted-text">可用现金 <span className="font-mono tabular-nums text-foreground">{fmtCompactMoney(realCash)}</span></span>
                    <span className="text-[11px] text-muted-text">
                      已实现{' '}
                      <span className={cn('font-mono tabular-nums', realAccount.realizedPnl >= 0 ? 'text-emerald-400' : 'text-danger')}>
                        {realAccount.realizedPnl >= 0 ? '+' : ''}
                        {fmtCompactMoney(realAccount.realizedPnl)}
                      </span>
                    </span>
                  </>
                ) : null}
                <span className="ml-auto flex items-center gap-1.5">
                  {!realAccountReady ? (
                    <Button variant="primary" size="xsm" onClick={() => void createRealAccount()} isLoading={createBusy}>
                      创建账户
                    </Button>
                  ) : (
                    <>
                      <Button variant="outline" size="xsm" onClick={() => setCashOpen(true)}>
                        资金管理
                      </Button>
                      <Button variant="outline" size="xsm" onClick={() => openTrade('new', null)}>
                        新增持仓
                      </Button>
                      {pendingImportCount > 0 ? (
                        <Button
                          variant="outline"
                          size="xsm"
                          onClick={() => {
                            const first = realHoldings.find((h) => h.pendingImport);
                            if (first) void importHolding(first);
                          }}
                          isLoading={importBusy}
                        >
                          导入标记买入（{pendingImportCount}）
                        </Button>
                      ) : null}
                    </>
                  )}
                </span>
              </>
            ) : null}
          </div>

          {open ? (
            <ul className="divide-y divide-border/40">
              {group.items.map((holding) => (
                <li
                  key={`${holding.source}-${holding.code}-${holding.lockedStockId ?? 'sim'}`}
                  className={cn(
                    'grid grid-cols-2 gap-x-2 gap-y-1 px-3 py-2 text-[11px] sm:grid-cols-[minmax(0,1.6fr)_repeat(4,minmax(0,0.9fr))_minmax(0,1.6fr)] sm:items-center',
                    alertRowClass(holding.alertState),
                  )}
                >
                  <button
                    type="button"
                    onClick={() => onSelectStock?.(holding.code, holding.name)}
                    className="min-w-0 text-left cursor-pointer hover:text-primary transition-colors sm:col-span-1"
                  >
                    <div className="truncate text-xs font-medium text-foreground">{holding.name}</div>
                    <div className="font-mono text-[10px] text-muted-text">{holding.code}</div>
                  </button>
                  <div className="text-right font-mono tabular-nums">
                    <div className="text-foreground">{fmtPrice(holding.avgCost)}</div>
                    <div className="text-[10px] text-muted-text">{fmtPrice(holding.price)}</div>
                  </div>
                  <div className="text-right font-mono tabular-nums text-foreground">
                    {fmtQty(holding.quantity)}
                    <span className="ml-1 text-[10px] text-muted-text">({fmtQty(holding.availableQuantity)})</span>
                  </div>
                  <div className={cn('text-right font-mono tabular-nums', pctToneClass(holding.dayChangePct))}>
                    {fmtPct(holding.dayChangePct)}
                  </div>
                  <div className={cn('text-right font-mono tabular-nums', pctToneClass(holding.pnlPct))}>
                    {fmtPct(holding.pnlPct)}
                  </div>
                  <div className="col-span-2 flex flex-wrap items-center gap-1 sm:col-span-1 sm:justify-end">
                    <ThresholdChip label={uiText('auto.components.2715')} value={holding.stopLoss} state={holding.stopState} />
                    <ThresholdChip label={uiText('auto.components.2716')} value={holding.takeProfit} state={holding.takeState} />
                    {group.key === 'sim' && group.allowActions ? (
                      <PositionQuickActions
                        compact
                        className="flex flex-wrap items-center gap-1"
                        holding={holding}
                        accountId={accountId}
                        positions={positions}
                        availableCash={availableCash}
                        onChanged={() => void refresh()}
                      />
                    ) : group.key === 'real' ? (
                      <RealHoldingRowActions
                        holding={holding}
                        onTrade={openTrade}
                        onImport={(h) => void importHolding(h)}
                        importBusy={importBusy}
                      />
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ))}

      {actionError ? (
        <div className="border-t border-danger/30 bg-danger/5 px-3 py-2 text-[11px] text-danger">{actionError}</div>
      ) : null}

      <RealHoldingTradeDialog
        open={tradeState != null}
        accountId={realAccountId}
        holding={tradeState?.holding ?? null}
        mode={tradeState?.mode ?? 'add'}
        onClose={() => setTradeState(null)}
        onDone={() => void refresh()}
      />
      <RealHoldingCashDialog
        open={cashOpen}
        accountId={realAccountId}
        currentCash={realCash}
        onClose={() => setCashOpen(false)}
        onDone={() => void refresh()}
      />
    </section>
  );
}
