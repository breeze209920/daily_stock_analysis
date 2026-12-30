import React from 'react';

import { cn } from '../../utils/cn';
import { daysSinceShanghaiDate } from '../../utils/format';

/**
 * 统一的数据过期口径：快照/交易日数据距今超过 3 个自然日即视为过期。
 * 市场势力图、行业热力图、量化雷达、四价强弱榜等面板共用这一阈值，
 * 避免各面板自行写死天数导致同一份旧快照在一处标红、另一处静默展示。
 */
export const DATA_STALE_THRESHOLD_DAYS = 3;

export interface DataFreshnessInfo {
  /** 数据日期距今天数（Asia/Shanghai 自然日）；空值或非法日期为 null */
  days: number | null;
  /** 是否超过阈值 */
  stale: boolean;
}

/** 按 Asia/Shanghai 自然日判断数据日期是否过期。 */
export const evaluateDataFreshness = (
  date?: string | null,
  thresholdDays: number = DATA_STALE_THRESHOLD_DAYS,
): DataFreshnessInfo => {
  const days = daysSinceShanghaiDate(date);
  return { days, stale: days != null && days > thresholdDays };
};

export interface DataFreshnessBadgeProps {
  /** 数据日期（YYYY-MM-DD 或带时间的 ISO 字符串）；空值 / 非法日期不渲染 */
  date?: string | null;
  thresholdDays?: number;
  testId?: string;
  className?: string;
}

/**
 * 统一的「数据过期」徽标。
 * 数据日期超过阈值时渲染「距今 N 天 · 过期」，未过期或日期不可解析时不占位，
 * 调用方无需再自行判断与拼接文案。
 */
export const DataFreshnessBadge: React.FC<DataFreshnessBadgeProps> = ({
  date,
  thresholdDays = DATA_STALE_THRESHOLD_DAYS,
  testId,
  className,
}) => {
  const { days, stale } = evaluateDataFreshness(date, thresholdDays);
  if (!stale || days == null) return null;
  const dayText = String(date).slice(0, 10);
  return (
    <span
      data-testid={testId}
      data-tooltip={`数据日期 ${dayText} 距今 ${days} 天，已过期（阈值 ${thresholdDays} 天）`}
      role="status"
      aria-label={`数据距今 ${days} 天，已过期`}
      className={cn(
        'inline-flex shrink-0 items-center rounded border border-amber-500/40 bg-amber-500/10 px-1 py-0.5 font-mono text-caption font-semibold text-amber-600 dark:text-amber-400',
        className,
      )}
    >
      距今 {days} 天 · 过期
    </span>
  );
};
