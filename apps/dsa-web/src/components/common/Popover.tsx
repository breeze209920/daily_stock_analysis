import React, { useState, useRef, useEffect } from 'react';
import { cn } from '../../utils/cn';

interface PopoverProps {
  content: React.ReactNode;
  title?: React.ReactNode;
  children: React.ReactNode;
  trigger?: 'hover' | 'click';
  placement?: 'bottomRight' | 'bottom' | 'bottomLeft';
  className?: string;
}

export const Popover: React.FC<PopoverProps> = ({
  content,
  title,
  children,
  trigger = 'hover',
  placement = 'bottom',
  className,
}) => {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const handleMouseEnter = () => {
    if (trigger !== 'hover') return;
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    setOpen(true);
  };

  const handleMouseLeave = () => {
    if (trigger !== 'hover') return;
    timeoutRef.current = setTimeout(() => setOpen(false), 150);
  };

  const handleClick = () => {
    if (trigger !== 'click') return;
    setOpen(!open);
  };

  useEffect(() => {
    if (trigger !== 'click') return;
    const handleClickOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [trigger]);

  const placementClasses = {
    bottom: "top-full left-1/2 -translate-x-1/2 mt-2",
    bottomRight: "top-full right-0 mt-2",
    bottomLeft: "top-full left-0 mt-2",
  };

  return (
    <div
      ref={containerRef}
      className="relative inline-block"
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      onClick={handleClick}
    >
      {children}
      {open && (
        <div
          className={cn(
            "absolute z-50 min-w-[240px] bg-slate-800 border border-slate-700/50 rounded-lg shadow-xl shadow-black/50 animate-in fade-in zoom-in-95 duration-150",
            placementClasses[placement],
            className
          )}
          onClick={(e) => e.stopPropagation()}
        >
          {title && (
            <div className="px-4 py-2 border-b border-slate-700/50 font-medium text-slate-200">
              {title}
            </div>
          )}
          <div className="p-4 text-sm text-slate-300">{content}</div>
        </div>
      )}
    </div>
  );
};
