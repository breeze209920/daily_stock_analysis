import type React from 'react';
import { cn } from '../../utils/cn';

interface AppPageProps {
  children: React.ReactNode;
  className?: string;
  /** 内嵌模式（如「工具」页控制台）：不再叠加页面级 padding / min-height，由外层容器负责。 */
  embedded?: boolean;
}

export const AppPage: React.FC<AppPageProps> = ({ children, className = '', embedded = false }) => {
  return (
    <div
      className={cn(
        embedded
          ? 'w-full'
          : 'mx-auto min-h-full w-full max-w-[100rem] px-2.5 pb-6 pt-2 sm:px-3 sm:pt-3 md:px-5 lg:px-6',
        className,
      )}
    >
      {children}
    </div>
  );
};
