import React from 'react';
import { BriefcaseBusiness, Flame, UserRound, UsersRound } from 'lucide-react';
import { Tooltip } from '../common';
import type { YouziHolding, YouziOverviewItem } from '../../api/youzi';
import { uiText } from '../../i18n/translate';

interface StockBarPeopleSignalProps {
  signal?: YouziOverviewItem | null;
}

const CHANGE_META: Record<string, { label: string; className: string }> = {
  新: { label: '新进', className: 'bg-danger/10 text-danger' },
  增: { label: '增持', className: 'bg-danger/10 text-danger' },
  减: { label: '减持', className: 'bg-success/10 text-success' },
  持: { label: '持有', className: 'bg-muted/40 text-muted-text' },
};

function formatShares(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '--';
  if (value >= 10000) return `${(value / 10000).toFixed(2)} 亿股`;
  if (value >= 1000) return `${value.toFixed(0)} 万股`;
  if (value >= 100) return `${value.toFixed(1)} 万股`;
  return `${value.toFixed(2)} 万股`;
}

function formatEntryDate(value?: string | null): string {
  const normalized = String(value || '').trim();
  if (!normalized) return '';
  const match = normalized.match(/^(\d{4})-(\d{2})-(\d{2})/);
  return match ? `${match[2]}/${match[3]}` : normalized;
}

function holdingCategory(holding: YouziHolding): { label: string; icon: React.ReactNode } {
  if (holding.investor.includes('牛散')) {
    return { label: '牛散', icon: <UserRound className="h-2.5 w-2.5" /> };
  }
  return { label: '私募', icon: <BriefcaseBusiness className="h-2.5 w-2.5" /> };
}

export const StockBarPeopleSignal: React.FC<StockBarPeopleSignalProps> = ({ signal }) => {
  if (!signal) return null;

  const holdings = signal.holdings || [];
  const youzis = signal.youzis || [];
  const totalParticipants = signal.youziCount + holdings.length;
  if (totalParticipants <= 0) return null;

  const firstDate = formatEntryDate(signal.firstDate);
  const latestDate = formatEntryDate(signal.latestDate);
  const entryText = firstDate && latestDate && firstDate !== latestDate
    ? `入场 ${firstDate} → ${latestDate}`
    : latestDate
      ? `最近入场 ${latestDate}`
      : '';

  return (
    <div
      data-testid="stock-bar-people-signal"
      className="rounded-md border border-violet-500/20 bg-violet-500/[0.04] px-2 py-1"
    >
      <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-microToken leading-none">
        <span className="inline-flex shrink-0 items-center gap-0.5 font-semibold text-violet-400">
          <UsersRound className="h-3 w-3" />
          {uiText('auto.components.1542')}
        </span>
        <span className="shrink-0 font-mono font-bold text-foreground">{totalParticipants} {uiText('auto.components.566')}</span>
        <span className="shrink-0 text-muted-text">{signal.capitalDirection}</span>
        {signal.system.available && signal.system.direction !== '待核验' ? (
          <span className={`ml-auto shrink-0 font-semibold ${
            signal.system.direction === '偏多'
              ? 'text-danger'
              : signal.system.direction === '偏空'
                ? 'text-success'
                : 'text-amber-400'
          }`}>
            {uiText('auto.components.1543')} {signal.system.direction}
            {signal.system.score != null ? ` ${Math.round(signal.system.score)}` : ''}
          </span>
        ) : null}
      </div>

      {holdings.length > 0 ? (
        <div className="mt-1 space-y-0.5">
          {youzis.length > 0 ? (
            <div className="flex min-w-0 items-center gap-1 text-microToken leading-tight">
              <Flame className="h-2.5 w-2.5 shrink-0 text-rose-400" />
              <span className="shrink-0 text-muted-text">{uiText('auto.components.1544')}</span>
              <Tooltip content={youzis.join(' · ')} className="min-w-0 flex-1">
                <span className="block truncate font-medium text-foreground/90">
                  {youzis.slice(0, 3).join(' · ')}
                  {youzis.length > 3 ? ` 等 ${youzis.length} 家` : ''}
                </span>
              </Tooltip>
            </div>
          ) : null}
          {holdings.slice(0, 3).map((holding, index) => {
            const change = CHANGE_META[holding.change] || CHANGE_META.持;
            const category = holdingCategory(holding);
            return (
              <div
                key={`${holding.investor}-${holding.period}-${index}`}
                className="flex min-w-0 items-center gap-1 text-microToken leading-tight"
              >
                <span className="inline-flex shrink-0 items-center gap-0.5 text-muted-text">
                  {category.icon}
                  {category.label}
                </span>
                <Tooltip content={`${holding.investor} · ${holding.period || uiText('auto.components.2567')} · ${holding.style || uiText('auto.components.2568')}`} className="min-w-0 flex-1">
                  <span className="block truncate font-medium text-foreground/90">{holding.investor}</span>
                </Tooltip>
                <span className={`shrink-0 rounded px-1 py-0.5 font-semibold ${change.className}`}>
                  {change.label}
                </span>
                <span className="shrink-0 font-mono font-semibold text-foreground/85">
                  {uiText('auto.components.1545')} {formatShares(holding.sharesTenThousand)}
                </span>
              </div>
            );
          })}
          {holdings.length > 3 ? (
            <Tooltip
              content={holdings.slice(3).map((holding) => (
                `${holding.investor} ${CHANGE_META[holding.change]?.label || uiText('auto.components.2212')} ${formatShares(holding.sharesTenThousand)}`
              )).join(' · ')}
            >
              <span className="inline-flex text-microToken text-muted-text">
                {uiText('auto.components.1501')} {holdings.length - 3} {uiText('auto.components.1546')}
              </span>
            </Tooltip>
          ) : null}
        </div>
      ) : (
        <div className="mt-1 flex min-w-0 items-center gap-1 text-microToken leading-tight text-foreground/85">
          <Flame className="h-2.5 w-2.5 shrink-0 text-rose-400" />
          <Tooltip content={youzis.join(' · ')} className="min-w-0 flex-1">
            <span className="block truncate">{youzis.join(' · ')}</span>
          </Tooltip>
        </div>
      )}

      {(entryText || holdings[0]?.period) ? (
        <div className="mt-0.5 truncate text-nanoToken text-muted-text">
          {entryText}
          {entryText && holdings[0]?.period ? ' · ' : ''}
          {holdings[0]?.period ? `披露期 ${holdings[0].period}` : ''}
        </div>
      ) : null}
    </div>
  );
};
