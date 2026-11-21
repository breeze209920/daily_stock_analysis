import type React from 'react';
import { Fragment, useEffect, useState } from 'react';
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  ChevronDown,
  ChevronUp,
  Power,
  PowerOff,
  RefreshCw,
  RotateCcw,
  ScrollText,
  WalletCards,
  Wrench,
} from 'lucide-react';
import { simApi } from '../../api/sim';
import { useOptionalAuth } from '../../contexts/AuthContext';
import { Button } from '../common/Button';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { InlineAlert } from '../common/InlineAlert';
import { Input } from '../common/Input';
import { Tag } from '../common/Tag';
import { cn } from '../../utils/cn';
import { formatDateTime, formatNumber, formatPercent } from '../../utils/format';
import type { SimAccount, SimLedgerEntry } from '../../types/sim';
import { Cell, cashEventLabel, DataTable, pnlClass, Row, SimSection } from './shared';
import { SymbolLink } from './SymbolLink';
import { uiText } from '../../i18n/translate';

interface SimCapitalPanelProps {
  account: SimAccount;
  onRefresh: () => Promise<void> | void;
}

const sourceLabel = (source: string): string => {
  if (source === 'auto') return '自动';
  if (source === 'manual') return '人工';
  return '';
};

const CASH_AMOUNT_PRESETS = [10000, 50000, 100000, 500000];

const ledgerDetail = (item: SimLedgerEntry): string => {
  const side = item.side === 'buy' ? '买入' : item.side === 'sell' ? '卖出' : '';
  if (item.eventType === 'freeze') {
    return `计划${side} ${formatNumber(item.quantity, 0)} 股 @ ${formatNumber(item.referencePrice)}`;
  }
  if (item.eventType === 'unfreeze') {
    return `释放${side || '买入'}冻结资金`;
  }
  if (item.eventType === 'buy') {
    return `买入成交 ${formatNumber(item.quantityFilled || item.quantity, 0)} 股 @ ${formatNumber(item.avgFillPrice || item.referencePrice)}`;
  }
  if (item.eventType === 'sell') {
    return `卖出成交 ${formatNumber(item.quantityFilled || item.quantity, 0)} 股 @ ${formatNumber(item.avgFillPrice || item.referencePrice)}`;
  }
  if (item.eventType === 'deposit') return '模拟资金入账';
  if (item.eventType === 'withdraw') return '模拟资金出账';
  return item.note || '-';
};

export interface SimLedgerGroup {
  key: string;
  orderId: number | null;
  entries: SimLedgerEntry[];
  typeLabel: string;
  symbol: string;
  name: string;
  side: string;
  cashDelta: number;
  cashAfter: number;
  frozenAfter: number;
  source: string;
  reason: string;
  statusLabel: string;
  summary: string;
}

const groupTypeLabel = (entries: SimLedgerEntry[]): string => {
  const types = new Set(entries.map((item) => item.eventType));
  if (types.has('buy') && types.has('freeze')) return '买入 / 买入冻结';
  if (types.has('sell')) return '卖出 / 资金回款';
  if (types.has('freeze') && types.has('unfreeze')) return '买入冻结 / 冻结释放';
  if (types.has('freeze')) return '买入冻结';
  if (types.has('unfreeze')) return '冻结释放';
  return entries[0] ? cashEventLabel(entries[0].eventType) : '资金变动';
};

const groupStatusLabel = (entries: SimLedgerEntry[]): string => {
  const types = new Set(entries.map((item) => item.eventType));
  if (types.has('buy')) return '已成交';
  if (types.has('sell')) return '已回款';
  if (types.has('unfreeze') && !types.has('buy')) return '已释放';
  if (types.has('freeze')) return '冻结中';
  if (types.has('deposit')) return '已入账';
  if (types.has('withdraw')) return '已出账';
  return '已记账';
};

const groupSummary = (entries: SimLedgerEntry[]): string => {
  const latest = entries[entries.length - 1];
  const types = new Set(entries.map((item) => item.eventType));
  if (types.has('buy')) {
    return `成交 ${formatNumber(latest.quantityFilled || latest.quantity, 0)} 股 @ ${formatNumber(latest.avgFillPrice || latest.referencePrice)}`;
  }
  if (types.has('sell')) {
    return `卖出 ${formatNumber(latest.quantityFilled || latest.quantity, 0)} 股 @ ${formatNumber(latest.avgFillPrice || latest.referencePrice)}`;
  }
  if (types.has('freeze') && types.has('unfreeze')) {
    return `订单未成交，冻结资金已释放`;
  }
  if (types.has('freeze')) {
    return `计划买入 ${formatNumber(latest.quantity, 0)} 股 @ ${formatNumber(latest.referencePrice)}，等待成交`;
  }
  return latest.note || '资金变动';
};

export const groupSimLedgerEntries = (entries: SimLedgerEntry[]): SimLedgerGroup[] => {
  const grouped = new Map<string, SimLedgerEntry[]>();
  entries.forEach((item) => {
    const key = item.orderId ? `order:${item.orderId}` : `entry:${item.id}`;
    const current = grouped.get(key) ?? [];
    current.push(item);
    grouped.set(key, current);
  });
  return Array.from(grouped.entries())
    .map(([key, items]) => {
      const ordered = [...items].sort((left, right) => left.id - right.id);
      const latest = ordered[ordered.length - 1];
      return {
        key,
        orderId: latest.orderId ?? null,
        entries: ordered,
        typeLabel: groupTypeLabel(ordered),
        symbol: latest.symbol,
        name: latest.name,
        side: latest.side,
        cashDelta: ordered.reduce((total, item) => total + item.amount, 0),
        cashAfter: latest.cashAfter,
        frozenAfter: latest.frozenAfter,
        source: latest.source,
        reason: latest.reason || latest.note,
        statusLabel: groupStatusLabel(ordered),
        summary: groupSummary(ordered),
      };
    })
    .sort((left, right) => {
      const cashPriority = (group: SimLedgerGroup) =>
        group.entries.some((item) => item.eventType === 'deposit' || item.eventType === 'withdraw')
          ? 1
          : 0;
      const cashDiff = cashPriority(right) - cashPriority(left);
      if (cashDiff !== 0) return cashDiff;
      const leftId = Math.max(...left.entries.map((item) => item.id));
      const rightId = Math.max(...right.entries.map((item) => item.id));
      return rightId - leftId;
    });
};

/** 概览指标：小标签 + 等宽数值，单条边框承载 6 个数字，比 6 张卡片紧凑 */
const MetricTile: React.FC<{ label: string; value: React.ReactNode; hint?: string; tone?: string }> = ({
  label,
  value,
  hint,
  tone = 'text-foreground',
}) => (
  <div className="bg-card/60 px-3 py-2">
    <p className="text-caption text-muted-text">{label}</p>
    <p className={cn('mt-0.5 font-mono text-sm tabular-nums', tone)}>{value}</p>
    {hint ? <p className="mt-0.5 text-caption text-muted-text">{hint}</p> : null}
  </div>
);

/**
 * 资金管理：账户由登录账号自动开通，这里只做资金概览、出入金与流水。
 * 不再提供「新建账户 / 切换账户」，避免与注册登录账号重复。
 *
 * 布局按操作频次分层：① 概览 + 出入金（高频，置顶）② 资金流水（核对）
 * ③ 账户维护与全局操作（低频且不可逆，默认收起置底）。
 */
export const SimCapitalPanel: React.FC<SimCapitalPanelProps> = ({ account, onRefresh }) => {
  const [ledger, setLedger] = useState<SimLedgerEntry[]>([]);
  const [cashAmount, setCashAmount] = useState('10000');
  const [cashDirection, setCashDirection] = useState<'deposit' | 'withdraw'>('deposit');
  const [pendingCash, setPendingCash] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [cashError, setCashError] = useState<string | null>(null);
  const [cashBusy, setCashBusy] = useState(false);
  const [ledgerBusy, setLedgerBusy] = useState(false);
  const [ledgerLoading, setLedgerLoading] = useState(true);
  const [expandedGroup, setExpandedGroup] = useState<string | null>(null);
  const [capitalDraft, setCapitalDraft] = useState('');
  const [confirmInitAccount, setConfirmInitAccount] = useState(false);
  const [confirmInitAll, setConfirmInitAll] = useState(false);
  const [maintainBusy, setMaintainBusy] = useState(false);
  const [maintainNotice, setMaintainNotice] = useState<string | null>(null);
  const [maintainOpen, setMaintainOpen] = useState(false);

  // 当前登录用户的平台角色：只有管理员才渲染跨账户的全局入口（全部账户初始化 / 全局自动交易）。
  // 角色取不到（未登录或状态未就绪）时按非管理员处理，不渲染任何全局入口。
  const auth = useOptionalAuth();
  const isAdmin = auth?.platformUser?.role === 'admin';

  const equity = account.equity ?? null;
  const cashAvailable = equity?.cashAvailable ?? account.cashAvailable;
  const cashFrozen = equity?.cashFrozen ?? account.cashFrozen;

  const loadLedger = async (accountId: number) => {
    setLedgerLoading(true);
    try {
      setLedger(await simApi.listLedger(accountId, 200));
    } catch (err) {
      setError(err instanceof Error ? err.message : '资金流水加载失败');
    } finally {
      setLedgerLoading(false);
    }
  };

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadLedger(account.id);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [account.id]);

  useEffect(() => {
    setCapitalDraft(account.initialCapital != null ? String(account.initialCapital) : '');
  }, [account.id, account.initialCapital]);

  const refreshAll = async () => {
    setLedgerBusy(true);
    try {
      await onRefresh();
      await loadLedger(account.id);
    } finally {
      setLedgerBusy(false);
    }
  };

  /** 出入金前置校验：金额为正；出金不得超过当前可用资金（与后端同口径，提前给出可操作提示） */
  const validateAmount = (value: number): string | null => {
    if (!Number.isFinite(value) || value <= 0) return '金额必须大于 0';
    if (cashDirection === 'withdraw' && value > cashAvailable) {
      return `超出可用资金 ${formatNumber(cashAvailable)}，可点「全部可用」`;
    }
    return null;
  };

  const submitCash = () => {
    const value = Number(cashAmount);
    const message = validateAmount(value);
    if (message) {
      setCashError(message);
      return;
    }
    setCashError(null);
    setPendingCash(value);
  };

  const confirmCash = async () => {
    if (pendingCash === null) return;
    setCashBusy(true);
    setError(null);
    setCashError(null);
    setNotice(null);
    try {
      if (cashDirection === 'deposit') {
        await simApi.deposit(account.id, pendingCash);
      } else {
        await simApi.withdraw(account.id, pendingCash);
      }
      setNotice(`${cashDirection === 'deposit' ? '入金' : '出金'}成功：${formatNumber(pendingCash)}`);
      setPendingCash(null);
      await onRefresh();
      await loadLedger(account.id);
    } catch (err) {
      // 资金操作失败贴近表单展示，避免用户在主视区外找原因
      setCashError(err instanceof Error ? err.message : '资金操作失败');
      setPendingCash(null);
    } finally {
      setCashBusy(false);
    }
  };

  /** 修改初始资金：只改口径，不动可用资金 */
  const saveInitialCapital = async () => {
    const value = Number(capitalDraft);
    if (!Number.isFinite(value) || value <= 0) {
      setError('初始资金必须大于 0');
      return;
    }
    setMaintainBusy(true);
    setError(null);
    setMaintainNotice(null);
    try {
      await simApi.updateAccount(account.id, {}, { initialCapital: value });
      setMaintainNotice(`初始资金已更新为 ${formatNumber(value)}（仅修改口径，不改变可用资金）`);
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : '修改初始资金失败');
    } finally {
      setMaintainBusy(false);
    }
  };

  /** 初始化本账户（不可逆），成功后刷新账户与流水 */
  const resetAccount = async () => {
    setMaintainBusy(true);
    setError(null);
    setMaintainNotice(null);
    try {
      await simApi.initAccount(account.id, { stopAuto: true });
      setConfirmInitAccount(false);
      setMaintainNotice(
        '账户已初始化：资金恢复初始资金，交易数据已清空（策略与自动操盘配置保留，自动操盘已关闭）',
      );
      await onRefresh();
      await loadLedger(account.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : '账户初始化失败');
      setConfirmInitAccount(false);
    } finally {
      setMaintainBusy(false);
    }
  };

  /** 一键初始化全部账户（管理员），展示处理清单摘要 */
  const resetAllAccounts = async () => {
    setMaintainBusy(true);
    setError(null);
    setMaintainNotice(null);
    try {
      const result = await simApi.initAllAccounts();
      setConfirmInitAll(false);
      const failedText = result.failed.length
        ? `，失败 ${result.failed.length} 个（${result.failed
            .map((item) => `#${item.accountId} ${item.error}`)
            .join('；')}）`
        : '';
      setMaintainNotice(
        `全部账户初始化完成：共 ${result.total} 个，成功 ${result.reset.length} 个${failedText}`,
      );
      await onRefresh();
      await loadLedger(account.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : '全部账户初始化失败');
      setConfirmInitAll(false);
    } finally {
      setMaintainBusy(false);
    }
  };

  /** 全局自动交易总开关（管理员），展示变更数量 */
  const toggleAllAuto = async (enabled: boolean) => {
    setMaintainBusy(true);
    setError(null);
    setMaintainNotice(null);
    try {
      const result = await simApi.setAllAutoEnabled(enabled);
      setMaintainNotice(
        `全局自动交易已${enabled ? '启动' : '暂停'}：共 ${result.total} 个账户，实际变更 ${result.changed} 个`,
      );
      await onRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : '全局自动交易开关操作失败');
    } finally {
      setMaintainBusy(false);
    }
  };

  const ledgerGroups = groupSimLedgerEntries(ledger);
  const isDeposit = cashDirection === 'deposit';

  return (
    <div className="flex flex-col gap-3">
      {error ? <InlineAlert variant="danger" message={error} /> : null}
      {notice ? <InlineAlert variant="success" message={notice} /> : null}

      <SimSection
        title={uiText('auto.components.2241')}
        subtitle={`${account.name} · 随登录账号自动开通，模拟资金不涉及真实入账`}
        icon={WalletCards}
        tone="primary"
        actions={
          <>
            <Tag color="processing">
              {account.mode === 'manual' ? '人工模式' : account.mode === 'auto' ? '自动模式' : '人机协同'}
            </Tag>
            <Button size="sm" variant="ghost" onClick={() => void refreshAll()} isLoading={ledgerBusy}>
              <RefreshCw className="h-3.5 w-3.5" /> 刷新
            </Button>
          </>
        }
      >
        {/* 概览：可用 / 冻结 / 总资产 / 持仓市值 / 净入金 / 累计收益（原先埋在流水区的数字提到首屏） */}
        <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border/55 bg-border/40 sm:grid-cols-3 xl:grid-cols-6">
          <MetricTile label={uiText('auto.components.2242')} value={equity ? formatNumber(equity.equity) : '-'} />
          <MetricTile label={uiText('auto.components.680')} value={formatNumber(cashAvailable)} />
          <MetricTile label={uiText('auto.components.2243')} value={formatNumber(cashFrozen)} />
          <MetricTile
            label={uiText('auto.components.681')}
            value={equity ? formatNumber(equity.marketValue) : '-'}
            hint={equity ? `成本 ${formatNumber(equity.costValue)}` : undefined}
          />
          <MetricTile
            label={uiText('auto.components.2244')}
            value={formatNumber(equity?.netDeposit ?? account.initialCapital)}
            hint={`初始 ${formatNumber(account.initialCapital)}`}
          />
          <MetricTile
            label={uiText('auto.components.2245')}
            value={equity ? formatPercent(equity.totalReturnPct) : '-'}
            hint={equity ? `盈亏 ${formatNumber(equity.totalPnl)}` : undefined}
            tone={equity ? pnlClass(equity.totalPnl) : 'text-foreground'}
          />
        </div>

        <div className="mt-3 rounded-lg border border-border/55 bg-background/25 p-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-lg border border-border/60 bg-background/40 p-0.5" role="group" aria-label={uiText('auto.components.2246')}>
              {(['deposit', 'withdraw'] as const).map((direction) => {
                const active = cashDirection === direction;
                return (
                  <button
                    key={direction}
                    type="button"
                    aria-pressed={active}
                    onClick={() => {
                      setCashDirection(direction);
                      setCashError(null);
                    }}
                    className={cn(
                      'rounded-md px-3 py-1.5 text-xs font-medium transition-colors',
                      active
                        ? direction === 'deposit'
                          ? 'bg-success/15 text-success'
                          : 'bg-danger/15 text-danger'
                        : 'text-secondary-text hover:text-foreground',
                    )}
                  >
                    {direction === 'deposit' ? uiText('auto.components.2247') : uiText('auto.components.2248')}
                  </button>
                );
              })}
            </div>
            <span className="text-caption text-muted-text">{uiText('auto.components.2249')}</span>
            {CASH_AMOUNT_PRESETS.map((amount) => (
              <Button
                key={amount}
                size="xsm"
                variant="ghost"
                onClick={() => {
                  setCashAmount(String(amount));
                  setCashError(null);
                }}
              >
                {amount >= 10000 ? `${amount / 10000} 万` : amount}
              </Button>
            ))}
            {!isDeposit ? (
              <Button
                size="xsm"
                variant="ghost"
                onClick={() => {
                  setCashAmount(String(cashAvailable));
                  setCashError(null);
                }}
              >
                {uiText('auto.components.2250')}
              </Button>
            ) : null}
          </div>

          <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start">
            <Input
              label={`${isDeposit ? uiText('auto.components.2247') : uiText('auto.components.2248')}金额（元）`}
              type="number"
              min="0"
              step="1000"
              inputMode="decimal"
              value={cashAmount}
              error={cashError ?? undefined}
              hint={isDeposit ? undefined : `可用 ${formatNumber(cashAvailable)}`}
              onChange={(event) => {
                setCashAmount(event.target.value);
                if (cashError) setCashError(null);
              }}
              onKeyDown={(event) => {
                if (event.key === 'Enter') submitCash();
              }}
            />
            <Button
              className="sm:mt-7"
              variant={isDeposit ? 'primary' : 'danger'}
              onClick={submitCash}
            >
              {isDeposit ? <ArrowDownToLine className="h-4 w-4" /> : <ArrowUpFromLine className="h-4 w-4" />}
              {uiText('auto.components.2251')}{isDeposit ? uiText('auto.components.2247') : uiText('auto.components.2248')}
            </Button>
          </div>

          <p className="mt-2 text-caption leading-5 text-muted-text">
            {uiText('auto.components.2252')}
          </p>
        </div>
      </SimSection>

      <SimSection
        title={uiText('auto.components.2253')}
        subtitle={uiText('auto.components.2254')}
        icon={ScrollText}
        actions={
          <Button size="sm" variant="ghost" onClick={() => void loadLedger(account.id)} isLoading={ledgerBusy}>
            <RefreshCw className="h-3.5 w-3.5" /> 刷新流水
          </Button>
        }
      >
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-caption text-secondary-text">
          <span>{uiText('auto.components.541')} {ledgerGroups.length} {uiText('auto.components.2255')}</span>
          <span className="font-mono tabular-nums text-muted-text">
            {uiText('auto.components.2256')} {formatNumber(cashAvailable)}
            {' · '}{uiText('auto.components.2244')} {formatNumber(equity?.netDeposit ?? account.initialCapital)}
            {' · '}{uiText('auto.components.2245')} {equity ? formatPercent(equity.totalReturnPct) : '-'}
          </span>
        </div>
        <DataTable
          head={['时间', '类型', '标的', '订单汇总', '资金净变化', '可用 / 冻结', '来源 / 说明', '明细']}
          isEmpty={!ledgerLoading && !ledgerGroups.length}
          empty={ledgerLoading ? '资金流水加载中…' : '暂无资金流水，完成一次入金或交易后会自动留痕'}
          minWidthClass="min-w-[1120px]"
        >
          {ledgerGroups.map((group) => {
            const expanded = expandedGroup === group.key;
            const latest = group.entries[group.entries.length - 1];
            return (
              <Fragment key={group.key}>
                <Row className="cursor-pointer">
                  <Cell className="text-secondary-text">{formatDateTime(latest.createdAt)}</Cell>
                  <Cell>
                    <div className="flex items-center gap-1.5">
                      <Tag color={group.side === 'buy' ? 'red' : group.side === 'sell' ? 'green' : 'blue'}>
                        {group.typeLabel}
                      </Tag>
                      <span className="text-caption text-muted-text">{group.statusLabel}</span>
                    </div>
                  </Cell>
                  <Cell>
                    {group.symbol ? (
                      <SymbolLink code={group.symbol} name={group.name} />
                    ) : (
                      <span className="text-secondary-text">-</span>
                    )}
                  </Cell>
                  <Cell className="max-w-[300px] text-secondary-text">{group.summary}</Cell>
                  <Cell className={pnlClass(group.cashDelta)}>
                    {group.cashDelta > 0 ? '+' : ''}{formatNumber(group.cashDelta)}
                  </Cell>
                  <Cell className="font-mono text-xs">
                    {formatNumber(group.cashAfter)} / {formatNumber(group.frozenAfter)}
                  </Cell>
                  <Cell className="max-w-[260px] truncate text-secondary-text">
                    {sourceLabel(group.source) ? `${sourceLabel(group.source)} · ` : ''}
                    {group.reason || '-'}
                  </Cell>
                  <Cell>
                    <button
                      type="button"
                      onClick={() => setExpandedGroup(expanded ? null : group.key)}
                      className="inline-flex items-center gap-1 rounded-md border border-border/60 px-2 py-1 text-xs text-secondary-text hover:text-foreground"
                      aria-expanded={expanded}
                    >
                      {expanded ? uiText('auto.components.102') : uiText('auto.components.2257')}
                      {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                    </button>
                  </Cell>
                </Row>
                {expanded ? (
                  <tr className="border-t border-border/40 bg-background/35">
                    <td colSpan={8} className="px-4 py-3">
                      <div className="relative ml-3 border-l border-dashed border-border/70 pl-4">
                        {group.entries.map((entry, index) => (
                          <div
                            key={entry.id}
                            className="relative grid gap-2 py-2 text-xs sm:grid-cols-[118px_92px_minmax(180px,1fr)_120px_170px] sm:items-center"
                          >
                            <span className="absolute -left-[21px] top-4 h-2 w-2 rounded-full bg-cyan" />
                            <span className="text-muted-text">{formatDateTime(entry.createdAt)}</span>
                            <span>
                              <Tag color={entry.eventType === 'freeze' ? 'warning' : entry.eventType === 'buy' ? 'red' : entry.eventType === 'sell' ? 'green' : 'blue'}>
                                {cashEventLabel(entry.eventType)}
                              </Tag>
                            </span>
                            <span className="text-foreground">{ledgerDetail(entry)}</span>
                            <span className={entry.eventType === 'freeze' ? 'text-warning' : pnlClass(entry.amount)}>
                              {entry.amount > 0 ? '+' : ''}{formatNumber(entry.amount)}
                            </span>
                            <span className="font-mono text-muted-text">
                              {uiText('auto.components.2258')} {formatNumber(entry.cashAfter)} {uiText('auto.components.2259')} {formatNumber(entry.frozenAfter)}
                            </span>
                            {index === group.entries.length - 1 ? (
                              <span className="sm:col-span-5 text-caption text-muted-text">
                                {uiText('auto.components.2260')}
                              </span>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </DataTable>
      </SimSection>

      <SimSection
        title={uiText('auto.components.2261')}
        subtitle={uiText('auto.components.2262')}
        icon={Wrench}
        tone="warning"
        actions={
          <button
            type="button"
            onClick={() => setMaintainOpen((open) => !open)}
            aria-expanded={maintainOpen}
            className="inline-flex items-center gap-1 rounded-md border border-border/60 px-2 py-1 text-xs text-secondary-text hover:text-foreground"
          >
            {maintainOpen ? '收起' : '展开'}
            {maintainOpen ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
          </button>
        }
      >
        {/* 低频且不可逆的操作默认收起，避免占据主视区 */}
        <div className={maintainOpen ? '' : 'hidden'}>
          {maintainNotice ? <InlineAlert variant="success" message={maintainNotice} /> : null}

          <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-[220px_auto_1fr] lg:items-end">
            <Input
              label={uiText('auto.components.2263')}
              type="number"
              min="0"
              step="1000"
              value={capitalDraft}
              onChange={(event) => setCapitalDraft(event.target.value)}
              hint={uiText('auto.components.2264')}
            />
            <Button
              variant="secondary"
              onClick={() => void saveInitialCapital()}
              isLoading={maintainBusy}
            >
              {uiText('auto.components.2265')}
            </Button>
            <div className="text-caption leading-5 text-muted-text lg:pb-2">
              {uiText('auto.components.2266')} {formatNumber(account.initialCapital)} {uiText('auto.components.2267')} {formatNumber(cashAvailable)}
            </div>
          </div>

          <div className={`mt-4 grid grid-cols-1 gap-3 ${isAdmin ? 'md:grid-cols-3' : 'md:grid-cols-1'}`}>
            <div className="rounded-lg border border-danger/40 bg-danger/5 p-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-danger">
                <RotateCcw className="h-4 w-4" /> {uiText('auto.components.2268')}
              </div>
              <p className="mt-1 text-caption leading-4 text-secondary-text">
                {uiText('auto.components.2269')}
              </p>
              <Button
                size="sm"
                variant="danger-subtle"
                className="mt-2"
                onClick={() => setConfirmInitAccount(true)}
                disabled={maintainBusy}
              >
                {uiText('auto.components.2270')}
              </Button>
            </div>

            {isAdmin ? (
              <>
                <div className="rounded-lg border border-border/55 bg-background/25 p-3">
                  <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
                    <Power className="h-4 w-4" /> {uiText('auto.components.2271')}
                  </div>
                  <p className="mt-1 text-caption leading-4 text-secondary-text">
                    {uiText('auto.components.2272')}
                  </p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => void toggleAllAuto(true)}
                      disabled={maintainBusy}
                    >
                      <Power className="h-3.5 w-3.5" /> {uiText('auto.components.2273')}
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => void toggleAllAuto(false)}
                      disabled={maintainBusy}
                    >
                      <PowerOff className="h-3.5 w-3.5" /> {uiText('auto.components.2274')}
                    </Button>
                  </div>
                </div>

                <div className="rounded-lg border border-danger/40 bg-danger/5 p-3">
                  <div className="flex items-center gap-2 text-sm font-semibold text-danger">
                    <RotateCcw className="h-4 w-4" /> {uiText('auto.components.2275')}
                  </div>
                  <p className="mt-1 text-caption leading-4 text-secondary-text">
                    {uiText('auto.components.2276')}
                  </p>
                  <Button
                    size="sm"
                    variant="danger-subtle"
                    className="mt-2"
                    onClick={() => setConfirmInitAll(true)}
                    disabled={maintainBusy}
                  >
                    {uiText('auto.components.2275')}
                  </Button>
                </div>
              </>
            ) : null}
          </div>
        </div>
      </SimSection>

      <ConfirmDialog
        isOpen={pendingCash !== null}
        title={`确认${isDeposit ? uiText('auto.components.2247') : uiText('auto.components.2248')}金额`}
        message={`请确认对账户「${account.name}」${isDeposit ? '入金' : '出金'} ${formatNumber(pendingCash ?? 0)} 元。`}
        confirmText={cashBusy ? uiText('auto.components.296') : uiText('auto.components.2251')}
        cancelText={uiText('auto.components.295')}
        isDanger={!isDeposit}
        onCancel={() => setPendingCash(null)}
        onConfirm={() => void confirmCash()}
      />

      <ConfirmDialog
        isOpen={confirmInitAccount}
        title={uiText('auto.components.2277')}
        message={`将把账户「${account.name}」的资金恢复到初始资金 ${formatNumber(
          account.initialCapital,
        )} 元，并清空全部交易数据：持仓、委托、成交、做T记录、资金流水、自动操盘日志、净值快照、信号与干预记录。策略与自动操盘配置会保留，但自动操盘将被关闭。此操作不可逆，确认继续？`}
        confirmText={maintainBusy ? uiText('auto.components.296') : uiText('auto.components.2602')}
        cancelText={uiText('auto.components.295')}
        isDanger
        onCancel={() => setConfirmInitAccount(false)}
        onConfirm={() => void resetAccount()}
      />

      {isAdmin ? (
        <ConfirmDialog
          isOpen={confirmInitAll}
          title={uiText('auto.components.2278')}
          message="将初始化系统中全部账户（跨用户）：资金恢复到各自初始资金，并清空所有账户的交易数据（持仓、委托、成交、做T、流水、日志、净值、信号、干预）。策略与自动操盘配置保留，自动操盘将被关闭。此操作影响所有账户且不可逆，确认继续？"
          confirmText={maintainBusy ? uiText('auto.components.296') : uiText('auto.components.2603')}
          cancelText={uiText('auto.components.295')}
          isDanger
          onCancel={() => setConfirmInitAll(false)}
          onConfirm={() => void resetAllAccounts()}
        />
      ) : null}
    </div>
  );
};
