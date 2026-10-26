import type React from 'react';
import type { ReactNode } from 'react';

export interface HomeSidebarLayoutProps {
  visible: boolean;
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
  visible,
  mobileOpen,
  onCloseMobile,
  isFullscreenOrMaximized,
  children,
}) => (
  <>
    {visible ? (
      <div
        className={`hidden min-h-0 shrink-0 flex-col overflow-hidden transition-all duration-300 ease-in-out lg:flex ${
          isFullscreenOrMaximized ? 'w-84 pl-3 pb-3' : 'w-80 pl-2 pb-2.5'
        }`}
      >
        {children}
      </div>
    ) : null}

    {mobileOpen ? (
      <div className="fixed inset-0 z-40 lg:hidden" onClick={onCloseMobile}>
        <div className="page-drawer-overlay absolute inset-0" />
        <div
          className="dashboard-card absolute bottom-0 left-0 top-0 h-full flex w-72 flex-col overflow-hidden min-h-0 !rounded-none !rounded-r-xl p-3 shadow-2xl"
          onClick={(event) => event.stopPropagation()}
        >
          {children}
        </div>
      </div>
    ) : null}
  </>
);
