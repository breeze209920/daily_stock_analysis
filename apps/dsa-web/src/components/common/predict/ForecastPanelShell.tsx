import React from 'react';
import { Loader2, RefreshCw } from 'lucide-react';

import { cn } from '../../../utils/cn';

/**
 * 预测面板的公共状态：
 *
 * - `disabled`：功能被服务端开关关掉；
 * - `loading`：首次取数，还没有任何可渲染内容；
 * - `error`：取数失败；
 * - `empty`：取数成功但后端明确「不可用 / 无数据」；
 * - `ready`：有内容可渲染。
 */
export type ForecastPanelState = 'disabled' | 'loading' | 'error' | 'empty' | 'ready';

export interface ForecastPanelStateText {
  disabled?: React.ReactNode;
  loading?: React.ReactNode;
  error?: React.ReactNode;
  empty?: React.ReactNode;
}

export interface ForecastPanelShellProps {
  title: React.ReactNode;
  icon?: React.ReactNode;
  code?: string;
  /** 口径 / 来源徽标（例如「目标日」「基准口径」）。 */
  badge?: React.ReactNode;
  /** 数据时效（asOf / 最后更新）。 */
  meta?: React.ReactNode;
  onRefresh?: () => void;
  refreshing?: boolean;
  refreshLabel?: React.ReactNode;
  refreshDisabled?: boolean;
  refreshTestId?: string;
  state: ForecastPanelState;
  stateText?: ForecastPanelStateText;
  children?: React.ReactNode;
  /** 底部质量统计区（ForecastAccuracySummary 之类）。 */
  footer?: React.ReactNode;
  className?: string;
  testId?: string;
}

/**
 * 预测面板的统一外壳：标题栏（标题 / 标的 / 口径 / 时效 / 刷新）+ 状态机 + 内容槽。
 *
 * 只统一「怎么表达状态」，不接管取数。各面板仍是自己的数据源与刷新策略，
 * 避免把盘中轮询、缓存、Kronos 推理这些差异硬塞进一个通用 hook。
 */
export const ForecastPanelShell: React.FC<ForecastPanelShellProps> = ({
  title,
  icon,
  code,
  badge,
  meta,
  onRefresh,
  refreshing = false,
  refreshLabel,
  refreshDisabled = false,
  refreshTestId,
  state,
  stateText,
  children,
  footer,
  className,
  testId,
}) => {
  const body = (() => {
    if (state === 'disabled') {
      return stateText?.disabled ? (
        <p className="text-xs text-muted-text">{stateText.disabled}</p>
      ) : null;
    }
    if (state === 'error') {
      return stateText?.error ? <p className="text-xs text-amber-500">{stateText.error}</p> : null;
    }
    if (state === 'loading') {
      return (
        <p className="inline-flex items-center gap-1 text-xs text-muted-text">
          <Loader2 className="h-3 w-3 animate-spin" />
          {stateText?.loading}
        </p>
      );
    }
    if (state === 'empty') {
      return stateText?.empty ? <p className="text-xs text-muted-text">{stateText.empty}</p> : null;
    }
    return children;
  })();

  return (
    <section
      data-testid={testId}
      className={cn('flex min-w-0 flex-col rounded-xl border border-border/45 bg-background/25 p-3', className)}
    >
      <header className="mb-2 flex flex-wrap items-center gap-2">
        {icon}
        <h3 className="text-sm font-semibold text-foreground">{title}</h3>
        {code ? (
          <span className="rounded border border-border/50 px-1.5 py-px font-mono text-caption text-muted-text">
            {code}
          </span>
        ) : null}
        {badge}
        {onRefresh ? (
          <button
            type="button"
            data-testid={refreshTestId}
            onClick={onRefresh}
            disabled={refreshDisabled || refreshing}
            className="ml-auto inline-flex items-center gap-1 rounded-md border border-border/50 px-2 py-1 text-caption text-muted-text transition hover:border-primary/40 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
          >
            {refreshing ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
            {refreshLabel}
          </button>
        ) : null}
        {meta ? <span className={cn('text-caption text-muted-text', onRefresh ? '' : 'ml-auto')}>{meta}</span> : null}
      </header>

      {state === 'ready' ? <div className="min-w-0">{body}</div> : body}

      {footer ? <div className="mt-auto pt-2">{footer}</div> : null}
    </section>
  );
};
