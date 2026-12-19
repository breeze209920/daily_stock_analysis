import type React from 'react';
import { cn } from '../../utils/cn';

interface StatCardProps {
  /** Metric label, such as "Total Return". */
  label: string;
  /** Metric value, including numbers or percentages. */
  value: React.ReactNode;
  /** Supporting text, such as "Up 5% vs last month". */
  hint?: React.ReactNode;
  /** Optional trailing icon. */
  icon?: React.ReactNode;
  /** Tone variant that affects the accent edge. */
  tone?: 'default' | 'primary' | 'success' | 'warning' | 'danger';
  /** Optional extra className. */
  className?: string;
}

const toneStyles = {
  default: '',
  primary: 'ui-metric--primary',
  success: 'ui-metric--success',
  warning: 'ui-metric--warning',
  danger: 'ui-metric--danger',
};

export const StatCard: React.FC<StatCardProps> = ({
  label,
  value,
  hint,
  icon,
  tone = 'default',
  className = '',
}) => {
  return (
    <div className={cn('ui-metric', toneStyles[tone], className)}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="ui-metric__label">{label}</p>
          <div className="ui-metric__value">{value}</div>
          {hint ? <div className="ui-metric__hint">{hint}</div> : null}
        </div>
        {icon ? <div className="ui-metric__icon shrink-0">{icon}</div> : null}
      </div>
    </div>
  );
};
