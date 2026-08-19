import type React from 'react';
import { useEffect, useState } from 'react';
import { Outlet } from 'react-router-dom';
import { Drawer } from '../common/Drawer';
import { SidebarNav } from './SidebarNav';
import { MobileBottomNav } from './MobileBottomNav';
import { cn } from '../../utils/cn';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { useGlobalAlerts } from '../../hooks/useGlobalAlerts';
import { useScreenMode } from '../../hooks/useScreenMode';

type ShellProps = {
  children?: React.ReactNode;
};

export const Shell: React.FC<ShellProps> = ({ children }) => {
  const [mobileOpen, setMobileOpen] = useState(false);
  const collapsed = true;
  const { t } = useUiLanguage();
  const { isFullscreenOrMaximized } = useScreenMode();
  useGlobalAlerts();

  useEffect(() => {
    if (!mobileOpen) {
      return undefined;
    }

    const handleResize = () => {
      if (window.innerWidth >= 1024) {
        setMobileOpen(false);
      }
    };

    window.addEventListener('resize', handleResize);
    return () => {
      window.removeEventListener('resize', handleResize);
    };
  }, [mobileOpen]);

  return (
    <div className="h-[100dvh] w-screen overflow-hidden bg-background text-foreground pt-[env(safe-area-inset-top)]">
      <div
        className={cn(
          "mx-auto flex h-full w-full transition-all duration-300 ease-in-out pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)]",
          isFullscreenOrMaximized
            ? "max-w-[1920px] p-3 sm:p-4 lg:p-5"
            : "max-w-full p-2 sm:p-2.5 lg:p-2.5"
        )}
      >
        <aside
          className={cn(
            'sticky top-2 z-40 hidden shrink-0 overflow-visible rounded-[1.35rem] border border-[var(--shell-sidebar-border)] bg-card/80 p-2.5 shadow-soft-card backdrop-blur-sm transition-all duration-300 ease-in-out lg:flex',
            'max-h-[calc(100dvh-1rem)] self-start sm:top-2.5 sm:max-h-[calc(100dvh-1.25rem)]',
            collapsed ? 'w-[68px]' : 'w-[180px]'
          )}
          aria-label={t('layout.desktopSidebar')}
        >
          <SidebarNav collapsed={collapsed} variant="rail" onNavigate={() => setMobileOpen(false)} />
        </aside>

        <main
          className={cn(
            "flex flex-col min-h-0 min-w-0 flex-1 pt-0 pb-[calc(4rem+env(safe-area-inset-bottom))] lg:pb-0 touch-pan-y overflow-y-auto overflow-x-hidden transition-all duration-300 ease-in-out",
            isFullscreenOrMaximized ? "lg:pl-3.5" : "lg:pl-2.5"
          )}
        >
          {children ?? <Outlet />}
        </main>
      </div>

      <MobileBottomNav onOpenMenu={() => setMobileOpen(true)} />

      <Drawer
        isOpen={mobileOpen}
        onClose={() => setMobileOpen(false)}
        title={t('layout.navMenu')}
        width="max-w-xs"
        zIndex={90}
        side="left"
      >
        <SidebarNav collapsed={false} onNavigate={() => setMobileOpen(false)} />
      </Drawer>
    </div>
  );
};
