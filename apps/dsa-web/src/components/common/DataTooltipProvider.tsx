import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

/** 原生 title 只接管交互元素，避免影响信息型 title（如热力图单元格） */
const TITLE_TARGET_SELECTOR = 'button, a, input, select, textarea, [role="button"]';
const DATA_ATTR = 'data-tooltip';

interface AnchorState {
  text: string;
  top: number;
  bottom: number;
  left: number;
  width: number;
}

const resolveAnchor = (target: EventTarget | null): HTMLElement | null => {
  if (!(target instanceof Element)) return null;
  return (
    (target.closest(`[${DATA_ATTR}]`) as HTMLElement | null)
    ?? (target.closest(TITLE_TARGET_SELECTOR) as HTMLElement | null)
  );
};

/**
 * 全局悬停提示 Provider（挂在 App 根部一次即可，不改变任何现有布局）：
 * 1) `data-tooltip="…"`：此前项目里写了 8 处，但没有任何实现或 CSS 消费它，
 *    用户悬停时看不到任何提示 —— 这里把它接上主题化气泡；
 * 2) 交互元素上的原生 `title`：系统气泡不跟随深浅主题、样式割裂，这里在悬停时
 *    暂存并移除该属性，改由主题化气泡展示，移出后还原，读屏与自动化断言不受影响。
 */
export const DataTooltipProvider: React.FC = () => {
  const [anchor, setAnchor] = useState<AnchorState | null>(null);
  const bubbleRef = useRef<HTMLSpanElement | null>(null);
  const anchorElRef = useRef<HTMLElement | null>(null);
  const anchorTextRef = useRef<string | null>(null);
  const stashedTitleRef = useRef<{ el: HTMLElement; title: string } | null>(null);
  const [coords, setCoords] = useState({ top: 0, left: 0 });

  useEffect(() => {
    const restoreTitle = () => {
      const stashed = stashedTitleRef.current;
      if (stashed && stashed.el.isConnected) {
        stashed.el.setAttribute('title', stashed.title);
      }
      stashedTitleRef.current = null;
    };

    const hide = () => {
      restoreTitle();
      anchorElRef.current = null;
      anchorTextRef.current = null;
      setAnchor(null);
    };

    const show = (target: EventTarget | null) => {
      const el = resolveAnchor(target);
      if (!el) return;

      const dataText = el.getAttribute(DATA_ATTR);
      let text = dataText;
      if (!text) {
        const nativeTitle = el.getAttribute('title');
        if (nativeTitle) {
          // 暂存并移除原生 title，避免系统气泡与主题化气泡同时出现
          stashedTitleRef.current = { el, title: nativeTitle };
          el.removeAttribute('title');
          text = nativeTitle;
        }
      }
      if (!text) return;

      // 同一元素重复触发（内部子节点冒泡）时不重复渲染
      if (anchorElRef.current === el && anchorTextRef.current === text) return;
      anchorElRef.current = el;
      anchorTextRef.current = text;
      const rect = el.getBoundingClientRect();
      setAnchor({
        text,
        top: rect.top,
        bottom: rect.bottom,
        left: rect.left,
        width: rect.width,
      });
    };

    const handleOver = (event: MouseEvent) => show(event.target);

    const handleOut = (event: MouseEvent) => {
      const el = resolveAnchor(event.target);
      if (!el) return;
      const related = event.relatedTarget;
      if (related instanceof Node && el.contains(related)) return; // 仍在同一元素内
      hide();
    };

    const handleFocusIn = (event: FocusEvent) => show(event.target);
    const handleFocusOut = () => hide();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') hide();
    };

    document.addEventListener('mouseover', handleOver, true);
    document.addEventListener('mouseout', handleOut, true);
    document.addEventListener('focusin', handleFocusIn, true);
    document.addEventListener('focusout', handleFocusOut, true);
    document.addEventListener('keydown', handleKeyDown);
    window.addEventListener('scroll', hide, true);
    window.addEventListener('resize', hide);

    return () => {
      document.removeEventListener('mouseover', handleOver, true);
      document.removeEventListener('mouseout', handleOut, true);
      document.removeEventListener('focusin', handleFocusIn, true);
      document.removeEventListener('focusout', handleFocusOut, true);
      document.removeEventListener('keydown', handleKeyDown);
      window.removeEventListener('scroll', hide, true);
      window.removeEventListener('resize', hide);
      restoreTitle();
    };
  }, []);

  useLayoutEffect(() => {
    const bubble = bubbleRef.current;
    if (!anchor || !bubble) return;

    const gap = 10;
    const margin = 8;
    const bubbleWidth = bubble.offsetWidth;
    const bubbleHeight = bubble.offsetHeight;
    const centered = anchor.left + anchor.width / 2 - bubbleWidth / 2;
    const left = Math.max(margin, Math.min(centered, window.innerWidth - bubbleWidth - margin));
    let top = anchor.top - bubbleHeight - gap;
    if (top < margin) {
      top = anchor.bottom + gap;
    }
    setCoords({ top, left });
  }, [anchor]);

  if (!anchor || typeof document === 'undefined') {
    return null;
  }

  return createPortal(
    <span
      ref={bubbleRef}
      role="tooltip"
      style={{
        position: 'fixed',
        top: coords.top,
        left: coords.left,
        opacity: coords.top === 0 ? 0 : 1,
      }}
      className="pointer-events-none z-tooltip w-max tooltip-bubble-max rounded-xl border border-border/70 bg-elevated/95 px-3 py-1.5 text-xs leading-5 text-foreground shadow-[0_16px_40px_rgba(3,8,20,0.18)] backdrop-blur-xl"
    >
      {anchor.text}
    </span>,
    document.body,
  );
};

export default DataTooltipProvider;
