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
        'mx-auto min-h-full w-full max-w-[100rem] px-2.5 pb-6 pt-2 sm:px-3 sm:pt-3 md:px-5 lg:px-6',
        className,
      )}
    >
      {children}
    </div>
  );
};
