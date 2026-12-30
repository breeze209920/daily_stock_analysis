import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

export interface ConsoleTab {
  /** 模块标识，与中控台面板一一对应 */
  id: string;
  /** TAB 文案（由调用方传入，便于统一走 i18n） */
  label: string;
  /** 窄屏缩写（emoji + 极简词，如「⏱T+0」）；缺省时退回 label */
  shortLabel?: string;
  /** 是否禁用：无权限或数据未就绪时置灰，不参与键盘循环 */
  disabled?: boolean;
  /** 徽标数字（例如待办条数），0 或省略时不显示 */
  badge?: number;
}

interface ConsoleTabBarProps {
  tabs: ConsoleTab[];
  activeId: string;
  onChange: (id: string) => void;
  /**
   * 悬停 / 触摸 / 聚焦时预热该 tab 的懒加载面板（可选）。
   * 只做一次性预取，不改变选中态；用于抹平「首次点开要等 chunk」的延迟。
   */
  onPrefetch?: (id: string) => void;
  /** tabpanel 的 id 前缀，用于 aria-controls 关联 */
  panelIdPrefix?: string;
  /** 卡片右端的常驻动作区：不参与 TAB 键盘循环，也不随 TAB 条横向滚动。 */
  trailing?: React.ReactNode;
  className?: string;
}

/**
 * 首页顶部的中控台 TAB 卡片条。
 *
 * 设计约定：
 * - 选中态只换描边与文字色，不填充色块，避免 8 个色块抢焦点；
 * - 窄屏横向滚动并隐藏滚动条，选中项自动滚入视野（键盘切换也看得见）；
 * - 键盘左右方向键 / Home / End 在「启用」的 TAB 间循环，跳过禁用项；
 * - 桌面与窄屏共用同一实现，不另做移动端分支。
 */
export const ConsoleTabBar: React.FC<ConsoleTabBarProps> = ({
  tabs,
  activeId,
  onChange,
  onPrefetch,
  panelIdPrefix = 'console-tabpanel',
  trailing,
  className = '',
}) => {
  const listRef = useRef<HTMLDivElement>(null);
  const [overflow, setOverflow] = useState({ left: false, right: false });

  const syncOverflow = useCallback(() => {
    const list = listRef.current;
    if (!list) return;
    const maxScrollLeft = Math.max(0, list.scrollWidth - list.clientWidth);
    const left = list.scrollLeft > 4;
    const right = list.scrollLeft < maxScrollLeft - 4;
    setOverflow((prev) => (prev.left === left && prev.right === right ? prev : { left, right }));
  }, []);

  // 选中项滚入视野：窄屏横向滚动时，键盘 / 代码切换后不能停在可视区外
  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    const active = list.querySelector<HTMLElement>('[data-console-tab-active="true"]');
    // jsdom 未实现 scrollIntoView，用可选调用兜底，避免测试环境报错
    active?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    syncOverflow();
  }, [activeId, syncOverflow]);

  // 窗口宽度变化会改变可滚动距离，补一次测量；窄屏溢出时显示左右渐隐提示
  useEffect(() => {
    const list = listRef.current;
    if (!list) return undefined;
    syncOverflow();
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', syncOverflow);
      return () => window.removeEventListener('resize', syncOverflow);
    }
    const observer = new ResizeObserver(syncOverflow);
    observer.observe(list);
    return () => observer.disconnect();
  }, [syncOverflow, tabs.length]);

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLDivElement>) => {
      const enabled = tabs.filter((tab) => !tab.disabled);
      if (enabled.length === 0) return;
      const currentIndex = enabled.findIndex((tab) => tab.id === activeId);
      let nextIndex: number | null = null;
      if (event.key === 'ArrowRight') {
        nextIndex = (currentIndex + 1) % enabled.length;
      } else if (event.key === 'ArrowLeft') {
        nextIndex = (currentIndex - 1 + enabled.length) % enabled.length;
      } else if (event.key === 'Home') {
        nextIndex = 0;
      } else if (event.key === 'End') {
        nextIndex = enabled.length - 1;
      }
      if (nextIndex === null) return;
      event.preventDefault();
      onChange(enabled[nextIndex].id);
    },
    [tabs, activeId, onChange],
  );

  return (
    <div
      data-testid="console-tab-bar"
      className={cn(
        'flex w-full items-center gap-1.5 overflow-hidden rounded-xl border border-border/60 bg-card/80 p-1.5',
        className,
      )}
    >
      <div className="relative min-w-0 flex-1">
        <div
          ref={listRef}
          role="tablist"
          aria-label={uiText('auto.components.558')}
          onKeyDown={handleKeyDown}
          onScroll={syncOverflow}
          className={cn(
            'flex min-w-0 flex-1 items-center gap-1.5 overflow-x-auto overscroll-x-contain',
            '[scrollbar-width:none] [&::-webkit-scrollbar]:hidden',
          )}
        >
        {tabs.map((tab) => {
          const active = tab.id === activeId;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              data-compact
              id={`${panelIdPrefix}-tab-${tab.id}`}
              aria-label={tab.label}
              aria-selected={active}
              aria-controls={`${panelIdPrefix}-${tab.id}`}
              data-console-tab-active={active ? 'true' : 'false'}
              disabled={tab.disabled}
              // 漫游 tabIndex：仅选中项可 Tab 聚焦，组内移动靠方向键
              tabIndex={active ? 0 : -1}
              onClick={() => onChange(tab.id)}
              onPointerEnter={() => onPrefetch?.(tab.id)}
              onTouchStart={() => onPrefetch?.(tab.id)}
              onFocus={() => onPrefetch?.(tab.id)}
              className={cn(
                'relative flex h-8 shrink-0 items-center gap-1.5 rounded-lg border px-2 text-xs transition-colors duration-200 md:px-3',
                'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                active
                  ? 'border-primary/60 bg-hover font-semibold text-primary'
                  : 'border-transparent text-muted-text hover:bg-hover hover:text-foreground',
                tab.disabled && 'cursor-not-allowed opacity-45 hover:bg-transparent hover:text-muted-text',
              )}
            >
              {/* 窄屏用 emoji + 缩写，避免 6 个 TAB 挤成两行或被裁掉；桌面端保留完整名称 */}
              <span className="whitespace-nowrap md:hidden">{tab.shortLabel ?? tab.label}</span>
              <span className="hidden whitespace-nowrap md:inline">{tab.label}</span>
              {typeof tab.badge === 'number' && tab.badge > 0 ? (
                <span className="rounded-full bg-primary/15 px-1.5 font-mono text-caption leading-4 text-primary">
                  {tab.badge > 99 ? '99+' : tab.badge}
                </span>
              ) : null}
            </button>
          );
        })}
        </div>
        {overflow.left ? (
          <span
            aria-hidden="true"
            data-testid="console-tab-overflow-left"
            className="pointer-events-none absolute inset-y-0 left-0 w-6 rounded-l-lg bg-gradient-to-r from-card to-transparent"
          />
        ) : null}
        {overflow.right ? (
          <span
            aria-hidden="true"
            data-testid="console-tab-overflow-right"
            className="pointer-events-none absolute inset-y-0 right-0 w-6 rounded-r-lg bg-gradient-to-l from-card to-transparent"
          />
        ) : null}
      </div>
      {trailing ? <div className="flex shrink-0 items-center">{trailing}</div> : null}
    </div>
  );
};

export default ConsoleTabBar;
