import type React from 'react';
import { useCallback, useState } from 'react';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

/** 折叠状态记忆前缀（按分区标题存，跨页/刷新保持） */
const STORAGE_PREFIX = 'dsa:settings-section-collapsed:';

interface SettingsSectionCardProps {
  title: string;
  description?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  /** 是否可折叠（默认开启） */
  collapsible?: boolean;
  /** 宽屏初始是否展开（默认展开） */
  defaultOpen?: boolean;
  /** 窄屏（<1024px）是否默认收起：默认收起，手机上首屏即为分区索引，点开才展开 */
  collapsedOnNarrow?: boolean;
}

/** 是否窄屏；matchMedia 不可用时按「非窄屏」处理（测试/老环境不受影响） */
const isNarrowViewport = (): boolean => {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  return window.matchMedia('(max-width: 1023px)').matches;
};

const readCollapsed = (title: string): boolean | null => {
  try {
    const raw = window.localStorage.getItem(STORAGE_PREFIX + title);
    return raw === null ? null : raw === '1';
  } catch {
    return null;
  }
};

export const SettingsSectionCard: React.FC<SettingsSectionCardProps> = ({
  title,
  description,
  actions,
  children,
  className = '',
  collapsible = true,
  defaultOpen = true,
  collapsedOnNarrow = true,
}) => {
  const [open, setOpen] = useState(() => {
    const saved = collapsible ? readCollapsed(title) : null;
    if (saved !== null) {
      return !saved;
    }
    if (collapsible && collapsedOnNarrow && isNarrowViewport()) {
      return false;
    }
    return defaultOpen;
  });

  const toggle = useCallback(() => {
    setOpen((prev) => {
      const next = !prev;
      if (collapsible) {
        try {
          window.localStorage.setItem(STORAGE_PREFIX + title, next ? '0' : '1');
        } catch {
          // 记忆失败不影响折叠本身
        }
      }
      return next;
    });
  }, [collapsible, title]);

  return (
    <div className={cn('rounded-[1.5rem] border settings-border bg-card/94 p-5 shadow-soft-card-strong backdrop-blur-sm', className)}>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1">
          <h2 className="text-sm font-semibold tracking-tight text-foreground uppercase tracking-wider">{title}</h2>
          {description ? <p className="text-xs leading-6 text-muted-text">{description}</p> : null}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {actions}
          {collapsible ? (
            <button
              type="button"
              onClick={toggle}
              aria-expanded={open}
              aria-label={`${open ? uiText('auto.components.102') : uiText('auto.components.1936')}「${title}」`}
              className="flex h-7 w-7 items-center justify-center rounded-lg border border-transparent text-secondary-text transition-colors hover:border-border hover:bg-hover hover:text-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
            >
              <svg
                className={cn('h-4 w-4 transition-transform duration-200', open && 'rotate-180')}
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
              </svg>
            </button>
          ) : null}
        </div>
      </div>
      {open ? <div className="mt-5 space-y-5">{children}</div> : null}
    </div>
  );
};
