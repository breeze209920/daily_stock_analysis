import type React from 'react';
import { ArrowDownRight, ArrowUpRight, Info } from 'lucide-react';
import { formatDateTimeIntl } from '../../utils/format';
import { formatTradingDateLabel } from '../../utils/nextDayProjection';
import { uiText } from '../../i18n/translate';

export interface KronosSecondDayProjectionProps {
  open?: number | null;
  high?: number | null;
  low?: number | null;
  close?: number | null;
  previousClose?: number | null;
  targetDate?: string | null;
  anchorDate?: string | null;
  generatedAt?: string | null;
  marketPhase?: string | null;
  className?: string;
}

const PRICE_FIELDS = [
  { key: 'open', label: '开盘' },
  { key: 'high', label: '最高' },
  { key: 'low', label: '最低' },
  { key: 'close', label: '收盘' },
] as const;

const phaseLabel = (phase?: string | null) => {
  const value = String(phase || '').toLowerCase();
  if (value.includes('pre')) return '盘前';
  if (value.includes('post') || value === 'closed') return '盘后';
  if (value === 'intraday') return '盘中';
  return '';
};

const formatGenerated = (value?: string | null) => (
  formatDateTimeIntl(value ?? undefined, {
    locale: 'zh-CN',
    fields: {
      timeZone: 'Asia/Shanghai',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    },
    empty: '--',
  })
);

const priceText = (value?: number | null) => (
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '--'
);

const pctText = (value?: number | null, reference?: number | null) => {
  if (
    typeof value !== 'number'
    || typeof reference !== 'number'
    || !Number.isFinite(value)
    || !Number.isFinite(reference)
    || reference <= 0
  ) {
    return '--';
  }
  const pct = ((value - reference) / reference) * 100;
  return `${pct > 0 ? '+' : ''}${pct.toFixed(2)}%`;
};

/**
 * Shows the second future bar from the same forecast batch.
 *
 * It is deliberately labelled as a rolling extrapolation rather than a
 * "forecast made on the target day": the timestamp belongs to the current
 * batch, and percentages describe the target bar's internal move from its
 * predicted open, without borrowing the previous trading day's close.
 */
export const KronosSecondDayProjection: React.FC<KronosSecondDayProjectionProps> = ({
  open,
  high,
  low,
  close,
  targetDate,
  anchorDate,
  generatedAt,
  marketPhase,
  className = '',
}) => {
  const values = { open, high, low, close };
  const generatedText = formatGenerated(generatedAt);
  const phase = phaseLabel(marketPhase);
  const targetLabel = targetDate ? formatTradingDateLabel(targetDate) : '--';

  return (
    <section
      data-testid="kronos-second-day-projection"
      className={`rounded-xl border border-indigo-500/30 bg-indigo-500/[0.045] px-3 py-2.5 ${className}`}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-sm font-extrabold text-foreground">{uiText('auto.components.279')}</span>
        <span className="rounded border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 text-caption font-bold text-indigo-400">
          {uiText('auto.components.280')}
        </span>
        <span
          data-testid="second-day-not-then"
          className="rounded border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-caption font-bold text-amber-500"
        >
          {uiText('auto.components.281')}
        </span>
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-muted-text">
        <span>
          {uiText('auto.components.282')} <span className="rounded border border-border/50 bg-background/60 px-1.5 py-0.5 font-mono font-semibold text-foreground">“{targetLabel}”</span>
        </span>
        <span data-testid="second-day-generation-label">
          {uiText('auto.components.246')} {generatedText}{phase ? ` ${phase}` : ''}
        </span>
        {anchorDate ? <span>{uiText('auto.components.283')} {anchorDate} {uiText('auto.components.284')}</span> : null}
      </div>

      <div className="mt-2 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
        {PRICE_FIELDS.map((field) => {
          const value = values[field.key];
          const pct = pctText(value, open);
          const positive = pct.startsWith('+');
          const negative = pct.startsWith('-');
          return (
            <div key={field.key} className="rounded-lg border border-border/40 bg-background/40 px-2 py-1.5">
              <div className="text-microToken font-bold tracking-wider text-muted-text">{field.label}</div>
              <div className="mt-0.5 font-mono text-base font-extrabold tabular-nums text-foreground">
                {priceText(value)}
              </div>
              <div
                className={`mt-0.5 inline-flex items-center gap-0.5 font-mono text-caption font-bold ${
                  positive ? 'text-danger' : negative ? 'text-success' : 'text-muted-text'
                }`}
              >
                {positive ? <ArrowUpRight className="h-3 w-3" /> : null}
                {negative ? <ArrowDownRight className="h-3 w-3" /> : null}
                {pct}
              </div>
            </div>
          );
        })}
      </div>

      <div className="mt-1 text-microToken text-muted-text">
        {uiText('auto.components.285')}
      </div>

      <div className="mt-2 flex items-start gap-1.5 rounded-md border border-amber-500/25 bg-amber-500/[0.06] px-2 py-1.5 text-caption leading-snug text-muted-text">
        <Info className="mt-px h-3 w-3 shrink-0 text-amber-500" />
        <span>
          {uiText('auto.components.286')}{generatedText}{phase ? `（${phase}）` : ''}{uiText('auto.components.287')}
          <span className="font-semibold text-foreground">{uiText('auto.components.288')} {targetDate || uiText('auto.components.289')} {uiText('auto.components.290')}</span>{uiText('auto.components.291')}
        </span>
      </div>
    </section>
  );
};
