import type React from 'react';
import { cn } from '../../utils/cn';

interface PageHeaderProps {
  eyebrow?: string;
  title: string;
  description?: string;
  actions?: React.ReactNode;
  className?: string;
  /**
   * 紧凑模式（内嵌在「工具」页控制台等容器内）：
   * 只保留一行标题 + 操作区，不再渲染 eyebrow / description / 大标题，避免双重页眉。
   */
  compact?: boolean;
}

export const PageHeader: React.FC<PageHeaderProps> = ({
  eyebrow,
  title,
  description,
  actions,
  className = '',
  compact = false,
}) => {
  if (compact) {
    return (
      <div className={cn('flex w-full flex-wrap items-center justify-between gap-2', className)}>
        <h2 className="min-w-0 truncate text-base font-semibold text-foreground">{title}</h2>
        {actions ? (
          <div className="flex flex-wrap items-center gap-2">{actions}</div>
        ) : null}
      </div>
    );
  }

  return (
    <header className={cn('ui-page-header', className)}>
      <div className="flex flex-col gap-2 md:flex-row md:items-end md:justify-between">
        <div className="min-w-0 flex-1">
          {eyebrow ? <span className="label-uppercase">{eyebrow}</span> : null}
          <h1>{title}</h1>
          {description ? <p className="max-w-3xl">{description}</p> : null}
        </div>
        {actions ? (
          <div className="flex w-full flex-wrap items-center gap-2 md:w-auto md:justify-end">
            {actions}
          </div>
        ) : null}
      </div>
    </header>
  );
};
