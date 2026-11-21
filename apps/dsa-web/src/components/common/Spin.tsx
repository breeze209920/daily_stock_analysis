import React from 'react';
import { Loader2 } from 'lucide-react';
import { cn } from '../../utils/cn';

interface SpinProps {
  spinning?: boolean;
  size?: 'small' | 'default' | 'large';
  children?: React.ReactNode;
  className?: string;
  tip?: React.ReactNode;
}

export const Spin: React.FC<SpinProps> = ({
  spinning = true,
  size = 'default',
  children,
  className,
  tip
}) => {
  const sizeMap = {
    small: 'w-4 h-4',
    default: 'w-6 h-6',
    large: 'w-8 h-8',
  };

  const spinner = (
    <div className={cn("flex flex-col items-center justify-center gap-2", className)}>
      <Loader2 className={cn("animate-spin text-indigo-500", sizeMap[size])} />
      {tip && <div className="text-xs text-muted-text">{tip}</div>}
    </div>
  );

  if (!children) return spinning ? spinner : null;

  return (
    <div className="relative w-full h-full">
      {children}
      {spinning && (
        <div className="absolute inset-0 z-10 flex items-center justify-center bg-background/60 backdrop-blur-[1px] rounded-inherit transition-opacity">
          {spinner}
        </div>
      )}
    </div>
  );
};
