import type React from 'react';
import { motion } from 'framer-motion';
import { cn } from '../../utils/cn';

interface CardProps {
  title?: React.ReactNode;
  subtitle?: string;
  children: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
  /** 所有变体统一到同一张干净卡片表面，仅保留 API 兼容性。 */
  variant?: 'default' | 'bordered' | 'gradient' | 'glass';
  hoverable?: boolean;
  padding?: 'none' | 'sm' | 'md' | 'lg';
}

/**
 * 全站统一卡片：单色描边、实色底、轻投影、12px 圆角。
 */
export const Card: React.FC<CardProps> = ({
  title,
  subtitle,
  children,
  className = '',
  style,
  variant = 'default',
  hoverable = false,
  padding = 'md',
}) => {
  const paddingStyles = {
    none: '',
    sm: 'p-3',
    md: 'p-4',
    lg: 'p-5',
  };

  // variant 仅作为兼容参数保留，视觉由 ui-unified.css 单点定义。
  void variant;
  const hoverStyles = hoverable ? 'terminal-card-hover cursor-pointer' : '';
  const Component = hoverable ? motion.div : 'div';
  const motionProps = hoverable ? {
    whileHover: { y: -1, transition: { duration: 0.2 } },
    whileTap: { scale: 1 },
  } as const : {};

  return (
    <Component
      style={style}
      className={cn('terminal-card', hoverStyles, paddingStyles[padding], className)}
      {...(motionProps as any)}
    >
      {(title || subtitle) ? (
        <div className="mb-2">
          {subtitle ? <span className="label-uppercase">{subtitle}</span> : null}
          {title ? <h3 className="ui-card-title">{title}</h3> : null}
        </div>
      ) : null}
      {children}
    </Component>
  );
};
