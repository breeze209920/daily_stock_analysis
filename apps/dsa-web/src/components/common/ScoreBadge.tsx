import React from 'react';
import type { JiayiRating } from '../../api/jiayiScore';
import { cn } from '../../utils/cn';

/** A/B/C/D 评级配色：A=红（强）→ D=绿（偏弱），沿用 A 股红涨绿跌惯例。 */
export const RATING_TONE: Record<JiayiRating, string> = {
  A: 'border-danger/40 bg-danger/12 text-danger',
  B: 'border-amber-500/40 bg-amber-500/12 text-amber-500',
  C: 'border-sky-500/40 bg-sky-500/12 text-sky-500',
  D: 'border-success/40 bg-success/12 text-success',
};

export interface ScoreBadgeProps {
  rating?: JiayiRating | null;
  label?: string | null;
  compact?: boolean;
  className?: string;
}

/** 甲乙综合评分的 A/B/C/D 徽章；紧凑/常规两档共用同一配色来源。 */
export const ScoreBadge: React.FC<ScoreBadgeProps> = ({ rating, label, compact = false, className }) => {
  const tone = rating ? RATING_TONE[rating] : RATING_TONE.D;
  if (compact) {
    return (
      <span className={cn('rounded border px-1 py-px text-microToken font-bold', tone, className)}>
        {rating ?? '--'}
      </span>
    );
  }
  if (!rating) return null;
  return (
    <span className={cn('rounded-md border px-2 py-0.5 text-caption font-bold', tone, className)}>
      {rating} · {label || '—'}
    </span>
  );
};
