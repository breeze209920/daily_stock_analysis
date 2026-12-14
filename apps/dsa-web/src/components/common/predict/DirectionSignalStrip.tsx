import React, { useState } from 'react';
import { ChevronDown, ChevronRight, Compass, TriangleAlert } from 'lucide-react';

import type { OhlcDirection } from '../../../api/dashboard';
import { cn } from '../../../utils/cn';

export interface DirectionSignalStripProps {
  direction?: OhlcDirection;
}

const pct = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : `${value.toFixed(1)}%`
);

const STATE_LABEL: Record<string, string> = {
  high_score_reversal: '高分区反转校准',
  low_zone: '低位/超跌',
  neutral: '中性无稳定证据',
};

/**
 * 次日方向信号区（与四价精度区、技术因子区并列，内容互不重复）：
 * 四价区讲「价格是多少」，因子区讲「因子怎么算」，本区只讲「方向判断值不值得信」。
 *
 * 默认仅一行：方向 / 经验命中率 / 置信度 / 校准状态 / 是否建议按方向行动；
 * 展开后才给校准依据与「恒定看跌」基线，避免把弱信号包装成确定性结论。
 */
export const DirectionSignalStrip: React.FC<DirectionSignalStripProps> = ({ direction }) => {
  const [open, setOpen] = useState(false);
  if (!direction?.available) return null;

  const { calibration, evidence, confidence } = direction;
  const calibrated = direction.label !== direction.baseLabel && !direction.abstain;
  // 涨红跌绿（A 股口径）：偏多用 rose，偏空用 emerald，观望用中性色。
  const tone = direction.label === 'up'
    ? 'text-rose-500 border-rose-500/30 bg-rose-500/10'
    : direction.label === 'down'
      ? 'text-emerald-500 border-emerald-500/30 bg-emerald-500/10'
      : 'text-muted-text border-border/50 bg-border/10';

  return (
    <div data-testid="dashboard-ohlc-direction" className="mb-2 rounded border border-amber-500/20 bg-amber-500/5 px-2 py-1.5">
      <button
        type="button"
        data-testid="dashboard-ohlc-direction-toggle"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 text-left text-caption text-muted-text"
      >
        {open
          ? <ChevronDown className="h-3 w-3 shrink-0 text-amber-500" />
          : <ChevronRight className="h-3 w-3 shrink-0 text-amber-500" />}
        <Compass className="h-3 w-3 shrink-0 text-amber-500" />
        <span className="shrink-0 font-semibold text-foreground">次日方向</span>
        <span className={cn('shrink-0 rounded border px-1.5 py-px font-semibold', tone)}>
          {direction.labelCn}
        </span>
        <span className="shrink-0 font-mono">经验命中 {pct(evidence.empiricalHitRatePct)}</span>
        <span className="shrink-0">置信 {confidence.level} {Math.round(confidence.score * 100)}%</span>
        {calibration.applied ? (
          <span className="shrink-0 text-amber-500">{STATE_LABEL[calibration.state] ?? calibration.state}</span>
        ) : (
          <span>中性状态</span>
        )}
        {!direction.actionable ? (
          <span className="inline-flex shrink-0 items-center gap-1 text-amber-500">
            <TriangleAlert className="h-3 w-3" />不建议按方向行动
          </span>
        ) : null}
      </button>

      {open ? (
        <div className="mt-1.5 space-y-1 border-t border-amber-500/15 pt-1.5 text-caption text-muted-text">
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            <span>四价隐含 <b className="font-semibold text-foreground">{direction.baseLabelCn}</b></span>
            <span>校准后 <b className="font-semibold text-foreground">{direction.labelCn}</b></span>
            <span className="font-mono">方向概率 {pct(direction.probability * 100)}</span>
            <span className="font-mono">弃权 {direction.abstain ? '是' : '否'}</span>
            <span>口径 {direction.mode === 'off' ? '四价反推（旧）' : '状态校准'}</span>
          </div>
          {calibrated ? (
            <div className="text-amber-500">
              已发生方向校准：高分区看涨外推在训练段与样本外段均系统性失效。
            </div>
          ) : null}
          <ul className="space-y-0.5">
            {calibration.reasons.map((reason, index) => (
              <li key={`${index}-${reason}`}>· {reason}</li>
            ))}
          </ul>
          <div className="flex flex-wrap gap-x-3 gap-y-1 font-mono">
            <span>长期上涨率 {pct(evidence.baseUpRatePct)}</span>
            <span>恒定看跌基线 {pct(evidence.alwaysDownHitRatePct)}</span>
            <span>本状态经验命中 {pct(evidence.empiricalHitRatePct)}</span>
          </div>
          <div className="text-muted-text/80">{evidence.note}</div>
        </div>
      ) : null}
    </div>
  );
};
