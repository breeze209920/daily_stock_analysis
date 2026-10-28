import type React from 'react';
import { Card } from './Card';

interface SectionCardProps {
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}

export const SectionCard: React.FC<SectionCardProps> = ({
  title,
  subtitle,
  actions,
  children,
  className = '',
}) => {
  return (
    <Card className={className} padding="md" variant="bordered">
      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          {subtitle ? <span className="label-uppercase">{subtitle}</span> : null}
          <h2 className="mt-0.5 text-base font-semibold text-foreground">{title}</h2>
        </div>
        {actions ? (
          <div className="flex w-full min-w-0 flex-wrap items-center gap-2 sm:w-auto sm:shrink-0">
            {actions}
          </div>
        ) : null}
      </div>
      {children}
    </Card>
  );
};
