import React from 'react';
import { ArrowDownRight, ArrowUpRight, TrendingUp } from 'lucide-react';
import type { ForecastSummary } from '../../types/analysis';
import { formatDateTimeIntl } from '../../utils/format';

interface KronosNextDayProjectionProps {
  summary?: ForecastSummary;
  nextTradingDate?: string;
  asOfDate?: string;
  generatedAt?: string;
  className?: string;
}

const formatPrice = (value?: number): string => (
  Number.isFinite(value) ? Number(value).toFixed(2) : '--'
);

const formatDateLabel = (value?: string): string => {
  const text = String(value || '').slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return text || '待定';
  const weekday = formatDateTimeIntl(`${text}T00:00:00Z`, {
    locale: 'zh-CN',
    fields: { timeZone: 'UTC', weekday: 'short' },
    empty: '',
  });
  return `${text}（${weekday}）`;
};

const formatGeneratedAt = (value?: string): string =>
  formatDateTimeIntl(value, {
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
  });

type DirectionTone = 'up' | 'down' | 'flat' | 'unknown';

const directionTone = (value?: number, reference?: number): DirectionTone => {
  if (!Number.isFinite(value) || !Number.isFinite(reference)) return 'unknown';
  if (Number(value) > Number(reference)) return 'up';
  if (Number(value) < Number(reference)) return 'down';
  return 'flat';
};

const directionClass: Record<DirectionTone, string> = {
  up: 'text-danger',
  down: 'text-success',
  flat: 'text-muted-text',
  unknown: 'text-foreground',
};

const directionBadgeClass: Record<DirectionTone, string> = {
  up: 'border-danger/25 bg-danger/10 text-danger',
  down: 'border-success/25 bg-success/10 text-success',
  flat: 'border-border/50 bg-background/60 text-muted-text',
  unknown: 'border-border/50 bg-background/60 text-foreground',
};

export const KronosNextDayProjection: React.FC<KronosNextDayProjectionProps> = ({
  summary,
  nextTradingDate,
  asOfDate,
  generatedAt,
  className = '',
}) => {
  const hasQuote = [
    summary?.nextDayOpen,
    summary?.nextDayHigh,
    summary?.nextDayLow,
    summary?.nextDayClose,
  ].some((value) => Number.isFinite(value));
  const changePct = summary?.nextDayChangePct;
  const changeTone: DirectionTone = changePct == null
    ? 'unknown'
    : changePct > 0
      ? 'up'
      : changePct < 0
        ? 'down'
        : 'flat';
  const probabilityTone = summary?.nextDayProbUp == null || summary.nextDayProbUp === 50
    ? 'flat'
    : summary.nextDayProbUp > 50
      ? 'up'
      : 'down';
  const confidence = summary?.nextDayConfidence;
  const confidenceClass = confidence == null
    ? 'text-muted-text'
    : confidence >= 60
      ? 'text-cyan-500 bg-cyan-500/10'
      : confidence >= 40
        ? 'text-amber-500 bg-amber-500/10'
        : 'text-orange-500 bg-orange-500/10';
  const actionLabel = summary?.nextDayActionLabel || '';
  const actionClass = /买|多|涨/.test(actionLabel)
    ? 'border-danger/25 bg-danger/10 text-danger'
    : /卖|空|跌/.test(actionLabel)
      ? 'border-success/25 bg-success/10 text-success'
      : 'border-amber-500/25 bg-amber-500/10 text-amber-500';
  const cells = [
    { label: '开盘', value: summary?.nextDayOpen },
    { label: '最高', value: summary?.nextDayHigh },
    { label: '最低', value: summary?.nextDayLow },
    { label: '收盘', value: summary?.nextDayClose },
  ];
  const predictionDateText = formatDateLabel(nextTradingDate);
  const dataDateText = formatDateLabel(asOfDate);
  const generatedText = formatGeneratedAt(generatedAt);
  const switchedToNextDay = Boolean(
    nextTradingDate
    && asOfDate
    && String(nextTradingDate).slice(0, 10) > String(asOfDate).slice(0, 10),
  );

  return (
    <div
      data-testid="kronos-next-day-strip"
      className={`rounded-xl border border-border/45 bg-background/35 px-3 py-2.5 shadow-sm ${className}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <TrendingUp className="h-3.5 w-3.5 shrink-0 text-primary" />
          <span className="text-[11px] font-semibold text-foreground">
            甲乙K线分析
          </span>
          <span className="rounded border border-primary/25 bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary">
            “{predictionDateText}”预测
          </span>
        </div>
        <div className="flex items-center gap-1.5 text-[9px] text-muted-text">
          {summary?.nextDayProbUp != null ? (
            <span
              data-tone={probabilityTone}
              className={`rounded border px-1.5 py-0.5 font-mono font-semibold ${directionBadgeClass[probabilityTone]}`}
            >
              {summary.nextDayProbUp.toFixed(0)}%
            </span>
          ) : null}
        </div>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[9px] text-muted-text">
        <span>
          数据截至 <span className="font-mono text-foreground/85">{dataDateText}</span>
        </span>
        {generatedText ? (
          <span>
            生成 <span className="font-mono text-foreground/85">{generatedText}</span>
          </span>
        ) : null}
        <span className={switchedToNextDay ? 'font-semibold text-danger' : ''}>
          {switchedToNextDay ? '收盘后已切换至下一交易日' : '采用最近交易日收盘数据'}
        </span>
      </div>

      {hasQuote ? (
        <>
          <div className="mt-2 grid grid-cols-4 divide-x divide-border/35 overflow-hidden">
            {cells.map((cell) => {
              const tone = directionTone(cell.value, summary?.lastClose);
              return (
                <div key={cell.label} className="min-w-0 px-1 first:pl-0 last:pr-0">
                  <div className="text-[9px] text-muted-text">{cell.label}</div>
                  <div
                    data-tone={tone}
                    className={`mt-0.5 truncate font-mono text-[13px] font-bold tabular-nums ${directionClass[tone]}`}
                  >
                    {formatPrice(cell.value)}
                  </div>
                </div>
              );
            })}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-border/30 pt-2 text-[9px]">
            <span
              data-tone={changeTone}
              className={`inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 font-mono font-bold ${
                changeTone === 'up'
                  ? 'border-danger/25 bg-danger/10 text-danger'
                  : changeTone === 'down'
                    ? 'border-success/25 bg-success/10 text-success'
                    : 'border-border/50 bg-background/60 text-muted-text'
              }`}
            >
              {changePct != null
                ? changePct > 0
                  ? <ArrowUpRight className="h-3 w-3" />
                  : changePct < 0
                    ? <ArrowDownRight className="h-3 w-3" />
                    : null
                : null}
              {changePct == null ? '--' : `${changePct > 0 ? '+' : ''}${changePct.toFixed(2)}%`}
            </span>
            {summary?.nextDayConfidence != null ? (
              <span className="text-muted-text">
                置信度 <span className={`rounded px-1 py-0.5 font-mono font-semibold ${confidenceClass}`}>{summary.nextDayConfidence.toFixed(0)}%</span>
              </span>
            ) : null}
            {summary?.nextDayRangeLow != null && summary?.nextDayRangeHigh != null ? (
              <span className="text-muted-text">
                预测区间 <span className="font-mono text-foreground">{formatPrice(summary.nextDayRangeLow)}~{formatPrice(summary.nextDayRangeHigh)}</span>
              </span>
            ) : null}
            {summary?.nextDayActionLabel ? (
              <span
                data-action-tone={actionClass.includes('danger') ? 'up' : actionClass.includes('success') ? 'down' : 'neutral'}
                className={`ml-auto rounded border px-1.5 py-0.5 font-semibold ${actionClass}`}
              >
                {summary.nextDayActionLabel}
              </span>
            ) : null}
          </div>
        </>
      ) : (
        <div className="mt-3 flex items-center justify-center rounded-lg border border-dashed border-border/50 py-3 text-[10px] text-muted-text">
          等待 Kronos 预测
        </div>
      )}
    </div>
  );
};
