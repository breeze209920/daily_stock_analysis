import type React from 'react';
import { useLayoutEffect, useState } from 'react';
import { createPortal } from 'react-dom';

interface AnchoredPortalProps {
  open: boolean;
  /** 触发元素（定位锚点） */
  anchorRef: React.RefObject<HTMLElement | null>;
  /** 与锚点右对齐 / 左对齐 */
  align?: 'left' | 'right';
  /** 与锚点底部的间距（px） */
  offset?: number;
  className?: string;
  /**
   * 关闭时是否仍保留在 DOM（display:none）。
   * `<details>` 这类原生展开菜单需要保留（外部按钮直接点击菜单项的测试/交互依赖 DOM 常驻）。
   */
  keepMounted?: boolean;
  children: React.ReactNode;
}

/**
 * 锚定浮层：把下拉菜单 / 选择器通过 portal 挂到 body，避免被祖先 `overflow-hidden`
 * （`.dashboard-card` / `.glass-card` / `.terminal-card`）裁剪。
 * 定位使用 `position: fixed` + 锚点 `getBoundingClientRect()`，滚动或缩放时自动跟随。
 */
export const AnchoredPortal: React.FC<AnchoredPortalProps> = ({
  open,
  anchorRef,
  align = 'right',
  offset = 4,
  className,
  keepMounted = false,
  children,
}) => {
  const [coords, setCoords] = useState<{ top: number; left?: number; right?: number } | null>(null);

  useLayoutEffect(() => {
    if (!open) return undefined;
    const update = () => {
      const anchor = anchorRef.current;
      if (!anchor) return;
      const rect = anchor.getBoundingClientRect();
      setCoords(
        align === 'right'
          ? { top: rect.bottom + offset, right: Math.max(8, window.innerWidth - rect.right) }
          : { top: rect.bottom + offset, left: Math.max(8, rect.left) },
      );
    };
    update();
    window.addEventListener('resize', update);
    window.addEventListener('scroll', update, true);
    return () => {
      window.removeEventListener('resize', update);
      window.removeEventListener('scroll', update, true);
    };
  }, [open, anchorRef, align, offset]);

  if (typeof document === 'undefined') return null;
  if (!open && !keepMounted) return null;

  const style: React.CSSProperties = open && coords
    ? {
      position: 'fixed',
      top: coords.top,
      left: coords.left,
      right: coords.right,
      display: 'block',
    }
    : { display: 'none' };

  return createPortal(
    <div style={style} className={className}>
      {children}
    </div>,
    document.body,
  );
};
