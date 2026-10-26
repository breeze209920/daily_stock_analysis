import type React from 'react';
import { cn } from '../../utils/cn';

interface AppPageProps {
  children: React.ReactNode;
  className?: string;
}

export const AppPage: React.FC<AppPageProps> = ({ children, className = '' }) => {
  return (
    <div
      className={cn(
        'mx-auto min-h-full w-full max-w-[100rem] px-2.5 pb-8 pt-3 sm:px-4 sm:pt-4 md:px-6 lg:px-8',
        className,
      )}
    >
      {children}
    </div>
  );
};
