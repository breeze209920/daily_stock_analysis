import type React from 'react';
import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { ArrowUp } from 'lucide-react';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

interface BackToTopOrbProps {
  /** 需要监听的滚动容器（如个股栏 ScrollArea 的 viewport） */
  scrollRef: React.RefObject<HTMLDivElement | null>;
  /** 垂直滚动超过该距离后才显示悬浮球 */
  threshold?: number;
  className?: string;
  testId?: string;
}

const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

const prefersReducedMotion = () =>
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(REDUCED_MOTION_QUERY).matches
    : false;

/**
 * 左下角悬浮「回到顶部」球。
 *
 * - 默认隐藏；滚动超过阈值后从左侧滑入，回到顶部区域后自动滑出；
 * - 通过 portal 挂到 body，避免被带 `transform` / `overflow-hidden` 的祖先裁剪；
 * - 滚动监听使用 rAF 合并，只在「显示/隐藏」切换时 setState，不随每像素滚动重渲染。
 */
export const BackToTopOrb: React.FC<BackToTopOrbProps> = ({
  scrollRef,
  threshold = 480,
  className,
  testId = 'back-to-top-orb',
}) => {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const host = scrollRef.current;
    if (!host) return undefined;

    let frame = 0;
    const sync = () => {
      frame = 0;
      const next = host.scrollTop > threshold;
      setVisible((prev) => (prev === next ? prev : next));
    };
    const onScroll = () => {
      if (frame) return;
      frame = requestAnimationFrame(sync);
    };

    host.addEventListener('scroll', onScroll, { passive: true });
    sync();

    return () => {
      host.removeEventListener('scroll', onScroll);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [scrollRef, threshold]);

  const handleClick = () => {
    const host = scrollRef.current;
    if (!host) return;
    host.scrollTo?.({ top: 0, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  };

  if (typeof document === 'undefined') return null;

  return createPortal(
    <button
      type="button"
      data-testid={testId}
      aria-label={uiText('layout.backToTop')}
      data-tooltip={uiText('layout.backToTop')}
      aria-hidden={!visible}
      tabIndex={visible ? 0 : -1}
      onClick={handleClick}
      className={cn(
        // 固定定位：桌面端落在左导航栏与个股栏之间的缝隙，移动端避开底部导航栏
        'fixed bottom-[calc(4rem+env(safe-area-inset-bottom)+0.75rem)] left-3 z-50',
        'lg:bottom-5 lg:left-[73px]',
        'flex h-8 w-8 items-center justify-center rounded-full border border-border/60',
        'bg-background/85 text-secondary-text shadow-lg shadow-black/10 backdrop-blur-md',
        'transition-[transform,opacity] duration-300 ease-out will-change-transform',
        'hover:scale-105 hover:text-primary active:scale-95',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40',
        visible
          ? 'translate-x-0 opacity-100'
          : '-translate-x-[150%] pointer-events-none opacity-0',
        className,
      )}
    >
      <ArrowUp className="h-4 w-4" aria-hidden="true" />
    </button>,
    document.body,
  );
};
