import React from 'react';
import { cn } from '../../utils/cn';

type BadgeVariant = 'default' | 'success' | 'warning' | 'danger' | 'info' | 'history';

interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  children: React.ReactNode;
  variant?: BadgeVariant;
  size?: 'sm' | 'md';
  glow?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

const variantStyles: Record<BadgeVariant, string> = {
  default: 'border-border/60 bg-black/5 dark:bg-white/10 text-foreground/80 dark:text-secondary-text',
  success: 'border-success/30 bg-success/15 dark:bg-success/10 text-success-700 dark:text-success',
  warning: 'border-warning/30 bg-warning/20 dark:bg-warning/10 text-amber-700 dark:text-warning',
  danger: 'border-danger/30 bg-danger/15 dark:bg-danger/10 text-danger-700 dark:text-danger',
  info: 'border-cyan/30 bg-cyan/15 dark:bg-cyan/10 text-cyan-700 dark:text-cyan',
  history: 'border-purple/30 bg-purple/15 dark:bg-purple/10 text-purple-700 dark:text-purple',
};

const glowStyles: Record<BadgeVariant, string> = {
  default: '',
  success: 'shadow-success/20',
  warning: 'shadow-warning/20',
  danger: 'shadow-danger/20',
  info: 'shadow-cyan/20',
  history: 'shadow-purple/20',
};

/**
 * Badge component with multiple variants and optional glow styling.
 */
export const Badge: React.FC<BadgeProps> = ({
  children,
  variant = 'default',
  size = 'sm',
  glow = false,
  className = '',
  style,
  ...rest
}) => {
  const sizeStyles = size === 'sm' ? 'px-2 py-0.5 text-xs' : 'px-3 py-1 text-sm';

  return (
    <span
      {...rest}
      style={style}
      className={cn(
        'inline-flex items-center gap-1 rounded-full border font-medium backdrop-blur-sm',
        sizeStyles,
        variantStyles[variant],
        glow && `shadow-lg ${glowStyles[variant]}`,
        className,
      )}
    >
      {children}
    </span>
  );
};
