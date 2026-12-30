import type React from 'react';
import { cn } from '../../utils/cn';

interface StickyActionBarProps {
  children: React.ReactNode;
  className?: string;
}

export const StickyActionBar: React.FC<StickyActionBarProps> = ({ children, className = '' }) => {
  return (
    <div className={cn('sticky bottom-[calc(4rem+env(safe-area-inset-bottom)+0.5rem)] z-sticky rounded-2xl border border-subtle bg-card/85 p-3 shadow-soft-card backdrop-blur-md lg:bottom-4', className)}>
      <div className="flex flex-wrap items-center justify-end gap-2">{children}</div>
    </div>
  );
};
