import React from 'react';
import { TriangleAlert } from 'lucide-react';

import type { OhlcDirection } from '../../../api/dashboard';
import { cn } from '../../../utils/cn';

export interface ForecastResultHeadlineProps {
  close: number;
  changePct: number;
  target: string;
  confidence: { level: string; score: number };
  /** 独立方向信号；旧后端缺省时退化为「四价隐含方向」并如实标注。 */
  direction?: OhlcDirection;
  testId?: string;
}

const price = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : value.toFixed(2)
);
const pct = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : `${value.toFixed(1)}%`
);
const change = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
);

/**
 * 预测结果主视觉：整个面板唯一「大字」区域。
 *
 * 设计取舍（极简 + 结果凸出显眼）：
 * - 默认只保留三个结论：预测收盘、次日方向、方向值不值得信；
 * - 四价明细 / 推理依据 / 因子明细全部收进折叠区，不与结果抢视觉；
 * - 证据行直接给出「经验命中 vs 恒定基线」，避免孤立的 52.9% 被误读成方向能力。
 * 涨红跌绿（A 股口径）。
 */
export const ForecastResultHeadline: React.FC<ForecastResultHeadlineProps> = ({
  close,
  changePct,
  target,
  confidence,
  direction,
  testId = 'dashboard-ohlc-headline',
}) => {
  const up = changePct >= 0;
  const priceTone = up ? 'text-rose-500' : 'text-emerald-500';
  const hasDirection = Boolean(direction?.available);
  const dirLabel = hasDirection
    ? direction!.label
    : (up ? 'up' : 'down');
  const dirText = hasDirection
    ? direction!.labelCn
    : (up ? '偏多' : '偏空');
  const dirTone = dirLabel === 'up'
    ? 'border-rose-500/40 bg-rose-500/10 text-rose-500'
    : dirLabel === 'down'
      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-500'
      : 'border-border/60 bg-background/60 text-muted-text';
  const actionable = hasDirection ? direction!.actionable : false;
  const evidence = direction?.evidence;

  return (
    <div
      data-testid={testId}
      className="mb-2 rounded-lg border border-primary/25 bg-primary/[0.04] px-3 py-2.5"
    >
      <div className="mb-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption text-muted-text">
        <span className="font-semibold text-foreground">预测结果</span>
        <span>{target ? `目标 ${target}` : '目标日 --'}</span>
        <span className="ml-auto">置信 {confidence.level} {Math.round(confidence.score * 100)}%</span>
      </div>

      <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2">
        <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
          <span className={cn('font-mono text-3xl font-bold leading-none tabular-nums sm:text-4xl', priceTone)}>
            {price(close)}
          </span>
          <span className={cn('font-mono text-base font-bold tabular-nums', priceTone)}>
            {change(changePct)}
          </span>
        </div>

        <div className="flex flex-col items-start gap-1 sm:items-end">
          <span className={cn('rounded-md border px-2 py-0.5 text-sm font-bold', dirTone)}>
            次日方向 · {dirText}
          </span>
          <span className="inline-flex items-center gap-1 text-caption text-muted-text">
            {!hasDirection ? (
              '四价隐含方向（旧口径）'
            ) : actionable ? (
              '方向可作参考'
            ) : (
              <span className="inline-flex items-center gap-1 font-semibold text-amber-500">
                <TriangleAlert className="h-3 w-3" />不建议按方向行动
              </span>
            )}
          </span>
        </div>
      </div>

      {hasDirection && evidence ? (
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-0.5 border-t border-border/40 pt-1.5 font-mono text-caption text-muted-text">
          <span>经验命中 <b className="font-semibold text-foreground">{pct(evidence.empiricalHitRatePct)}</b></span>
          <span>恒定看跌基线 <b className="font-semibold text-foreground">{pct(evidence.alwaysDownHitRatePct)}</b></span>
          <span>长期上涨率 <b className="font-semibold text-foreground">{pct(evidence.baseUpRatePct)}</b></span>
          {direction!.abstain ? <span className="text-amber-500">方向已弃权</span> : null}
        </div>
      ) : null}
    </div>
  );
};
