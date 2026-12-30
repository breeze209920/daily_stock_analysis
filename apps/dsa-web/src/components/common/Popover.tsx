import React, { useState, useRef, useEffect, useLayoutEffect } from 'react';
import { createPortal } from 'react-dom';
import { cn } from '../../utils/cn';

interface PopoverProps {
  content: React.ReactNode;
  title?: React.ReactNode;
  children: React.ReactNode;
  trigger?: 'hover' | 'click';
  placement?: 'top' | 'bottom' | 'bottomRight' | 'bottomLeft';
  className?: string;
  /**
   * 菜单模式：点击浮层内任意内容后自动收起。
   *
   * 用于「更多」这类把多个操作折叠进浮层的场景；正文型浮层（如指标说明）
   * 应保持默认 false，避免用户点到正文就把内容关了。
   */
  closeOnSelect?: boolean;
}

/**
 * 是否为粗指针（触屏）设备。
 *
 * 触屏没有 hover 语义：hover 型浮层在移动端会「点一下自动弹出、再点外部才消失」，
 * 且在 iOS 上从 hover 切到 tap 的兼容事件顺序不稳定。这里统一降级为点击切换，
 * 让鼠标端与触屏端都只有「点开 / 点关」一种交互。
 */
const isCoarsePointer = (): boolean => {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  return window.matchMedia('(hover: none)').matches;
};

export const Popover: React.FC<PopoverProps> = ({
  content,
  title,
  children,
  trigger = 'hover',
  placement = 'bottom',
  className,
  closeOnSelect = false,
}) => {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [coords, setCoords] = useState({ top: 0, left: 0 });

  const handleMouseEnter = () => {
    if (trigger !== 'hover' || isCoarsePointer()) return;
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    setOpen(true);
  };

  const handleMouseLeave = () => {
    if (trigger !== 'hover' || isCoarsePointer()) return;
    timeoutRef.current = setTimeout(() => setOpen(false), 150);
  };

  const handleClick = (_e: React.MouseEvent) => {
    // 触屏设备上 hover 型浮层退化为点击切换，避免「能点开、点不关」
    if (trigger !== 'click' && !isCoarsePointer()) return;
    setOpen((prev) => !prev);
  };

  const updatePosition = () => {
    if (!containerRef.current || !popoverRef.current) return;
    const rect = containerRef.current.getBoundingClientRect();
    const popRect = popoverRef.current.getBoundingClientRect();

    let top = 0;
    let left = 0;

    if (placement === 'top') {
      top = rect.top - popRect.height - 8;
      left = rect.left + rect.width / 2 - popRect.width / 2;
    } else if (placement === 'bottom') {
      top = rect.bottom + 8;
      left = rect.left + rect.width / 2 - popRect.width / 2;
    } else if (placement === 'bottomLeft') {
      top = rect.bottom + 8;
      left = rect.left;
    } else if (placement === 'bottomRight') {
      top = rect.bottom + 8;
      left = rect.right - popRect.width;
    }

    // Boundary checks (basic)
    if (left < 10) left = 10;
    if (left + popRect.width > window.innerWidth - 10) {
      left = window.innerWidth - popRect.width - 10;
    }
    // 垂直方向同样收敛：移动端首屏高度有限，浮层若溢出底部会挡住底部导航
    if (top + popRect.height > window.innerHeight - 10) {
      top = window.innerHeight - popRect.height - 10;
    }
    if (top < 10) top = 10;

    setCoords({ top, left });
  };

  useLayoutEffect(() => {
    if (open) {
      updatePosition();
      window.addEventListener('resize', updatePosition);
      window.addEventListener('scroll', updatePosition, true);
      return () => {
        window.removeEventListener('resize', updatePosition);
        window.removeEventListener('scroll', updatePosition, true);
      };
    }
  }, [open, placement]);

  // 打开后统一处理「点外部 / Esc 关闭」：
  // 用 pointerdown 而不是 mousedown，触屏点按才能稳定关闭；且只在打开时挂监听，
  // 避免未打开的浮层把点击吞掉。
  useEffect(() => {
    if (!open) return undefined;
    const handlePointerDown = (e: PointerEvent) => {
      const target = e.target as Node;
      if (containerRef.current?.contains(target)) return;
      if (popoverRef.current?.contains(target)) return;
      setOpen(false);
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open]);

  useEffect(() => {
    return () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
    };
  }, []);

  const popoverContent = open ? createPortal(
    <div
      ref={popoverRef}
      className={cn(
        "fixed z-popover w-max min-w-0 max-w-[min(320px,calc(100vw-20px))] bg-elevated border border-border/70 rounded-lg shadow-xl shadow-black/25 animate-in fade-in zoom-in-95 duration-150",
        className
      )}
      style={{
        top: `${coords.top}px`,
        left: `${coords.left}px`,
        opacity: coords.top === 0 ? 0 : 1 // hide until positioned
      }}
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      onClick={(e) => {
        e.stopPropagation();
        if (closeOnSelect) setOpen(false);
      }}
    >
      {title && (
        <div className="px-4 py-2 border-b border-border/70 font-medium text-foreground">
          {title}
        </div>
      )}
      <div className="p-4 text-sm text-secondary-text">{content}</div>
    </div>,
    document.body
  ) : null;

  return (
    <>
      <div
        ref={containerRef}
        className="relative inline-block"
        onMouseEnter={handleMouseEnter}
        onMouseLeave={handleMouseLeave}
        onClick={handleClick}
      >
        {children}
      </div>
      {popoverContent}
    </>
  );
};
