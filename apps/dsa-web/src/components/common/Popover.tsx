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
  const popoverRef = useRef<HTMLDivElement>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [coords, setCoords] = useState({ top: 0, left: 0 });

  const handleMouseEnter = () => {
    if (trigger !== 'hover') return;
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    setOpen(true);
  };

  const handleMouseLeave = () => {
    if (trigger !== 'hover') return;
    timeoutRef.current = setTimeout(() => setOpen(false), 150);
  };

  const handleClick = (e: React.MouseEvent) => {
    if (trigger !== 'click') return;
    // e.stopPropagation(); // let it bubble or not? we just toggle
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

  useEffect(() => {
    if (trigger !== 'click') return;
    const handleClickOutside = (e: MouseEvent) => {
      if (
        containerRef.current && !containerRef.current.contains(e.target as Node) &&
        popoverRef.current && !popoverRef.current.contains(e.target as Node)
      ) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [trigger]);

  const popoverContent = open ? createPortal(
    <div
      ref={popoverRef}
      className={cn(
        "fixed z-[9999] min-w-[240px] max-w-[320px] bg-slate-800 border border-slate-700/50 rounded-lg shadow-xl shadow-black/50 animate-in fade-in zoom-in-95 duration-150",
        className
      )}
      style={{
        top: `${coords.top}px`,
        left: `${coords.left}px`,
        opacity: coords.top === 0 ? 0 : 1 // hide until positioned
      }}
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      onClick={(e) => e.stopPropagation()}
    >
      {title && (
        <div className="px-4 py-2 border-b border-slate-700/50 font-medium text-slate-200">
          {title}
        </div>
      )}
      <div className="p-4 text-sm text-slate-300">{content}</div>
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
