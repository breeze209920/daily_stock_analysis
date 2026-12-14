import React from 'react';

import { cn } from '../../../utils/cn';

/** 数值色调：默认中性；涨跌语义由调用方决定（本仓库红涨绿跌）。 */
export type ForecastAccuracyTone = 'default' | 'primary' | 'danger' | 'success' | 'muted';

export interface ForecastAccuracyItem {
  key: string;
  label: React.ReactNode;
  value: React.ReactNode;
  tone?: ForecastAccuracyTone;
}

/** 定级徽标（精准 / 标准 / 偏离 / 错误等）：各面板的档位定义不同，由调用方传入。 */
export interface ForecastAccuracyGrade {
  key: string;
  label: React.ReactNode;
  count: number;
  className?: string;
}

export interface ForecastAccuracySummaryProps {
  items: ForecastAccuracyItem[];
  grades?: ForecastAccuracyGrade[];
  /** 额外徽标（待核对 / 不可用等，语义只在某个面板成立）。 */
  extras?: React.ReactNode;
  title?: React.ReactNode;
  icon?: React.ReactNode;
  /** 无任何指标时的占位文案。 */
  emptyText?: React.ReactNode;
  /**
   * 结果报告主结论槽：放在统计数字之前，用高对比区块凸出显示。
   * 只在调用方确实有「可下的结论」时传入；其他面板不传则外观完全不变。
   */
  headline?: React.ReactNode;
  layout?: 'grid' | 'inline';
  columns?: 2 | 3;
  className?: string;
  testId?: string;
}

const TONE_CLASS: Record<ForecastAccuracyTone, string> = {
  default: 'text-foreground/80',
  primary: 'text-primary',
  danger: 'text-danger',
  success: 'text-success',
  muted: 'text-muted-text',
};

/**
 * 预测质量统计的统一表达：把「已验证数 / MAPE / 命中率 / 区间覆盖 / 定级分布」
 * 这类指标收敛成同一个视觉单元。
 *
 * 只做展示，不聚合数据——各面板的统计口径与数据源仍由各自负责，避免把
 * 「交易胜率」「预测命中率」「台账定级」混成一套语义。
 */
export const ForecastAccuracySummary: React.FC<ForecastAccuracySummaryProps> = ({
  items,
  grades,
  extras,
  title,
  icon,
  emptyText,
  headline,
  layout = 'grid',
  columns = 3,
  className,
  testId,
}) => {
  const visibleGrades = (grades ?? []).filter((grade) => grade.count > 0);
  const hasAny = items.length > 0 || visibleGrades.length > 0 || Boolean(extras) || Boolean(headline);
  const headlineNode = headline ? (
    <div className="rounded-md border border-primary/25 bg-primary/[0.04] px-2 py-1.5">
      {headline}
    </div>
  ) : null;

  if (!hasAny) {
    if (!emptyText) return null;
    return (
      <div
        data-testid={testId}
        className={cn('rounded-lg border border-border/40 bg-background/30 px-2 py-1.5', className)}
      >
        {' '}
        <p className="text-caption text-muted-text">{emptyText}</p>
      </div>
    );
  }

  if (layout === 'inline') {
    return (
      <div
        data-testid={testId}
        className={cn('flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-muted-text', className)}
      >
        {headlineNode ? <div className="w-full">{headlineNode}</div> : null}
        {items.map((item) => (
          <span key={item.key} className="inline-flex items-baseline gap-1 whitespace-nowrap">
            <span>{item.label}</span>
            <span className={cn('font-mono font-semibold tabular-nums', TONE_CLASS[item.tone ?? 'default'])}>
              {item.value}
            </span>
          </span>
        ))}
        {visibleGrades.map((grade) => (
          <span
            key={grade.key}
            className={cn(
              'inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-caption font-bold',
              grade.className ?? 'border-border/50 bg-background/60 text-muted-text',
            )}
          >
            {grade.label}
            <span className="tabular-nums">{grade.count}</span>
          </span>
        ))}
        {extras}
      </div>
    );
  }

  return (
    <div
      data-testid={testId}
      className={cn('rounded-lg border border-border/40 bg-background/30 px-2 py-1.5', className)}
    >
      {title ? (
        <div className="mb-1 flex items-center gap-1 text-caption font-medium text-foreground/80">
          {icon}
          {title}
        </div>
      ) : null}
      {headlineNode ? <div className="mb-1.5">{headlineNode}</div> : null}
      {items.length > 0 ? (
        <div
          className={cn(
            'grid gap-x-3 gap-y-0.5 text-caption text-muted-text',
            columns === 2 ? 'grid-cols-2' : 'grid-cols-2 sm:grid-cols-3',
          )}
        >
          {items.map((item) => (
            <span key={item.key} className="whitespace-nowrap">
              {item.label}{' '}
              <b className={cn('font-mono font-semibold tabular-nums', TONE_CLASS[item.tone ?? 'default'])}>
                {item.value}
              </b>
            </span>
          ))}
        </div>
      ) : null}
      {visibleGrades.length > 0 ? (
        <div className="mt-1 flex flex-wrap items-center gap-1">
          {visibleGrades.map((grade) => (
            <span
              key={grade.key}
              className={cn(
                'inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-caption font-bold',
                grade.className ?? 'border-border/50 bg-background/60 text-muted-text',
              )}
            >
              {grade.label}
              <span className="tabular-nums">{grade.count}</span>
            </span>
          ))}
        </div>
      ) : null}
      {extras ? <div className="mt-1">{extras}</div> : null}
    </div>
  );
};
