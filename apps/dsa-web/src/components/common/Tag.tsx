import React from 'react';
import { cn } from '../../utils/cn';

interface TagProps {
  children: React.ReactNode;
  color?: string;
  className?: string;
  bordered?: boolean;
}

export const Tag: React.FC<TagProps> = ({ children, color, className, bordered = true }) => {
  // Simplistic color mapping for typical antd colors
  const colorMap: Record<string, string> = {
    success: 'bg-emerald-500/10 text-emerald-500 border-emerald-500/20',
    processing: 'bg-blue-500/10 text-blue-500 border-blue-500/20',
    error: 'bg-rose-500/10 text-rose-500 border-rose-500/20',
    warning: 'bg-amber-500/10 text-amber-500 border-amber-500/20',
    default: 'bg-slate-500/10 text-muted-text border-slate-500/20',
    red: 'bg-red-500/10 text-red-500 border-red-500/20',
    green: 'bg-green-500/10 text-green-500 border-green-500/20',
    blue: 'bg-blue-500/10 text-blue-500 border-blue-500/20',
    orange: 'bg-orange-500/10 text-orange-500 border-orange-500/20',
    purple: 'bg-purple-500/10 text-purple-500 border-purple-500/20',
  };

  const isHex = color?.startsWith('#');
  const style = isHex ? { backgroundColor: `${color}1A`, color, borderColor: `${color}33` } : {};
  const presetClass = !isHex && color ? colorMap[color] || colorMap.default : colorMap.default;

  return (
    <span
      className={cn(
        "inline-flex items-center px-2 py-0.5 rounded text-xs font-medium whitespace-nowrap",
        bordered ? "border" : "",
        presetClass,
        className
      )}
      style={style}
    >
      {children}
    </span>
  );
};
