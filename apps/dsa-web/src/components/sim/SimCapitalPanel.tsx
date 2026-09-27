import type React from 'react';
import { Fragment, useEffect, useState } from 'react';
import {
  ArrowDownToLine,
  ArrowUpFromLine,
  ChevronDown,
  ChevronUp,
  RefreshCw,
  ScrollText,
  WalletCards,
} from 'lucide-react';
import { simApi } from '../../api/sim';
import { Button } from '../common/Button';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { InlineAlert } from '../common/InlineAlert';
import { Input } from '../common/Input';
import { Select } from '../common/Select';
import { Tag } from '../common/Tag';
import { formatDateTime, formatNumber, formatPercent } from '../../utils/format';
import type { SimAccount, SimLedgerEntry } from '../../types/sim';
import { Cell, cashEventLabel, DataTable, pnlClass, Row, SimSection } from './shared';
import { SymbolLink } from './SymbolLink';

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

/**
 * 资金管理：账户由登录账号自动开通，这里只做资金概览、出入金与流水。
 * 不再提供「新建账户 / 切换账户」，避免与注册登录账号重复。
 */
export const SimCapitalPanel: React.FC<SimCapitalPanelProps> = ({ account, onRefresh }) => {
  const [ledger, setLedger] = useState<SimLedgerEntry[]>([]);
  const [cashAmount, setCashAmount] = useState('10000');
  const [cashDirection, setCashDirection] = useState<'deposit' | 'withdraw'>('deposit');
  const [pendingCash, setPendingCash] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [expandedGroup, setExpandedGroup] = useState<string | null>(null);

  const loadLedger = async (accountId: number) => {
    try {
      setLedger(await simApi.listLedger(accountId, 200));
    } catch (err) {
      setError(err instanceof Error ? err.message : '资金流水加载失败');
    }
  };

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadLedger(account.id);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [account.id]);

  const confirmCash = async () => {
    if (pendingCash === null) return;
    setBusy(true);
    setError(null);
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
      setError(err instanceof Error ? err.message : '资金操作失败');
      setPendingCash(null);
    } finally {
      setBusy(false);
    }
  };

  const ledgerGroups = groupSimLedgerEntries(ledger);

  return (
    <div className="flex flex-col gap-4">
      {error ? <InlineAlert variant="danger" message={error} /> : null}
      {notice ? <InlineAlert variant="success" message={notice} /> : null}

      <SimSection
        title="资金账户与出入金"
        subtitle={`${account.name} · 随登录账号自动开通，模拟资金不涉及真实入账`}
        icon={WalletCards}
        tone="primary"
        actions={
          <>
            <Tag color="processing">
              {account.mode === 'manual' ? '人工模式' : account.mode === 'auto' ? '自动模式' : '人机协同'}
            </Tag>
            <Button size="sm" variant="ghost" onClick={() => void onRefresh()} isLoading={busy}>
              <RefreshCw className="h-3.5 w-3.5" /> 刷新
            </Button>
          </>
        }
      >
        <div className="rounded-lg border border-border/55 bg-background/28 p-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-[180px_180px_180px_auto] xl:items-end">
            <Select
              label="资金操作"
              value={cashDirection}
              onChange={(value) => setCashDirection(value as 'deposit' | 'withdraw')}
              options={[
                { value: 'deposit', label: '入金' },
                { value: 'withdraw', label: '出金' },
              ]}
            />
            <Input
              label="金额"
              type="number"
              min="0"
              step="1000"
              value={cashAmount}
              onChange={(event) => setCashAmount(event.target.value)}
            />
            <Button
              variant={cashDirection === 'deposit' ? 'primary' : 'danger'}
              onClick={() => {
                const value = Number(cashAmount);
                if (!Number.isFinite(value) || value <= 0) {
                  setError('金额必须大于 0');
                  return;
                }
                setError(null);
                setPendingCash(value);
              }}
            >
              {cashDirection === 'deposit'
                ? <ArrowDownToLine className="h-4 w-4" />
                : <ArrowUpFromLine className="h-4 w-4" />}
              确认{cashDirection === 'deposit' ? '入金' : '出金'}
            </Button>
            <div className="text-xs leading-5 text-muted-text sm:col-span-2 xl:col-span-1 xl:pb-2">
              提交后立即写入下方流水，账户余额由全局资产条同步展示。
            </div>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <span className="text-caption text-muted-text">常用金额</span>
            {CASH_AMOUNT_PRESETS.map((amount) => (
              <Button
                key={amount}
                size="xsm"
                variant="ghost"
                onClick={() => setCashAmount(String(amount))}
              >
                {amount >= 10000 ? `${amount / 10000} 万` : amount}
              </Button>
            ))}
            {cashDirection === 'withdraw' ? (
              <Button
                size="xsm"
                variant="ghost"
                onClick={() => setCashAmount(String(account.equity?.cashAvailable ?? account.cashAvailable))}
              >
                全部可用
              </Button>
            ) : null}
          </div>
        </div>
        <p className="mt-3 text-xs leading-5 text-secondary-text">
          出入金只改变模拟账户可用资金；后续买入、费用、冻结与释放都会按订单归并留痕。
        </p>
      </SimSection>

      <SimSection
        title="资金流水"
        subtitle="按订单归并冻结、成交与释放分支，可用余额和流水合计保持一致"
        icon={ScrollText}
        actions={
          <Button size="sm" variant="ghost" onClick={() => void loadLedger(account.id)} isLoading={busy}>
            <RefreshCw className="h-3.5 w-3.5" /> 刷新流水
          </Button>
        }
      >
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs text-secondary-text">
          <span>共 {ledgerGroups.length} 组资金变动</span>
          <span className="text-muted-text">
            可用 {formatNumber(account.equity?.cashAvailable ?? account.cashAvailable)}
            {' · '}净入金 {formatNumber(account.equity?.netDeposit ?? account.initialCapital)}
            {' · '}累计收益 {account.equity ? formatPercent(account.equity.totalReturnPct) : '-'}
          </span>
        </div>
        <DataTable
          head={['时间', '类型', '标的', '订单汇总', '资金净变化', '可用 / 冻结', '来源 / 说明', '明细']}
          isEmpty={!ledgerGroups.length}
          empty="暂无资金流水，完成一次入金或交易后会自动留痕"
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
                      {expanded ? '收起' : '查看分支'}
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
                              余 {formatNumber(entry.cashAfter)} / 冻 {formatNumber(entry.frozenAfter)}
                            </span>
                            {index === group.entries.length - 1 ? (
                              <span className="sm:col-span-5 text-caption text-muted-text">
                                分支完成后的账户余额已回写到上方订单汇总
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

      <ConfirmDialog
        isOpen={pendingCash !== null}
        title={`确认${cashDirection === 'deposit' ? '入金' : '出金'}金额`}
        message={`请确认对账户「${account.name}」${cashDirection === 'deposit' ? '入金' : '出金'} ${formatNumber(pendingCash ?? 0)} 元。`}
        confirmText={busy ? '处理中...' : '确认'}
        cancelText="取消"
        isDanger={cashDirection === 'withdraw'}
        onCancel={() => setPendingCash(null)}
        onConfirm={() => void confirmCash()}
      />
    </div>
  );
};
