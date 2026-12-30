import type React from 'react';
import { cn } from '../../utils/cn';

interface ScrollAreaProps {
  children: React.ReactNode;
  className?: string;
  viewportClassName?: string;
  testId?: string;
  viewportRef?: React.Ref<HTMLDivElement>;
  onScroll?: React.UIEventHandler<HTMLDivElement>;
  /** 标记为页面级滚动容器（供「回到顶部」/ 滚动锁统一识别，见 utils/scrollRoot.ts） */
  scrollRoot?: boolean;
}

export const ScrollArea: React.FC<ScrollAreaProps> = ({
  children,
  className,
  viewportClassName,
  testId,
  viewportRef,
  onScroll,
  scrollRoot = false,
}) => {
  return (
    <div className={cn('min-h-0 flex-1 relative overflow-hidden', className)}>
      <div
        ref={viewportRef}
        data-testid={testId}
        data-scroll-root={scrollRoot ? 'scroll-area' : undefined}
        onScroll={onScroll}
        className={cn('absolute inset-0 overflow-y-auto custom-scrollbar', viewportClassName)}
      >
        {children}
      </div>
    </div>
  );
};
