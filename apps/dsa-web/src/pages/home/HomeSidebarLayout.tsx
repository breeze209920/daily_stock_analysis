import type React from 'react';
import type { ReactNode } from 'react';

export interface HomeSidebarLayoutProps {
  mobileOpen: boolean;
  onCloseMobile: () => void;
  isFullscreenOrMaximized: boolean;
  children: ReactNode;
}

/**
 * Responsive placement for the stock sidebar. Content and navigation state stay
 * in HomePage; this component only owns desktop/mobile layout boundaries.
 */
export const HomeSidebarLayout: React.FC<HomeSidebarLayoutProps> = ({
  mobileOpen,
  onCloseMobile,
  isFullscreenOrMaximized,
  children,
}) => (
  <>
    {/* 个股栏常驻桌面端：显隐开关已移除，不再有隐藏态 */}
    <div
      data-testid="home-stock-sidebar"
      className={`hidden min-h-0 shrink-0 flex-col overflow-hidden lg:flex ${
        isFullscreenOrMaximized ? 'w-84' : 'w-80'
      }`}
    >
      {children}
    </div>

    {mobileOpen ? (
      <div
        data-testid="home-stock-sidebar-overlay"
        className="fixed inset-0 z-drawer lg:hidden"
        onClick={onCloseMobile}
      >
        <div className="page-drawer-overlay absolute inset-0" />
        <div
          className="dashboard-card absolute bottom-0 left-0 top-0 flex h-full w-72 flex-col overflow-hidden min-h-0 !rounded-none !rounded-r-xl p-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))] shadow-2xl"
          onClick={(event) => event.stopPropagation()}
        >
          {children}
        </div>
      </div>
    ) : null}
  </>
);
