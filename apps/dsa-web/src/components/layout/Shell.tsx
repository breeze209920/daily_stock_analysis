import type React from 'react';
import { useEffect, useState } from 'react';
import { Outlet } from 'react-router-dom';
import { Drawer } from '../common/Drawer';
import { SidebarNav } from './SidebarNav';
import { MobileBottomNav } from './MobileBottomNav';
import { cn } from '../../utils/cn';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { useGlobalAlerts } from '../../hooks/useGlobalAlerts';

type ShellProps = {
  children?: React.ReactNode;
};

export const Shell: React.FC<ShellProps> = ({ children }) => {
  const [mobileOpen, setMobileOpen] = useState(false);
  const collapsed = true;
  const { t } = useUiLanguage();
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
    <div className="h-[100dvh] w-screen overflow-hidden bg-background text-foreground">
      <div className="mx-auto flex h-full w-full max-w-[1680px] sm:p-4 lg:p-5 pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)]">
        <aside
          className={cn(
            'sticky top-3 z-40 hidden shrink-0 overflow-visible rounded-[1.5rem] border border-[var(--shell-sidebar-border)] bg-card/80 p-2.5 shadow-soft-card backdrop-blur-sm transition-[width] duration-300 ease-in-out lg:flex',
            'max-h-[calc(100dvh-1.5rem)] self-start sm:top-4 sm:max-h-[calc(100dvh-2rem)]',
            collapsed ? 'w-[64px]' : 'w-[180px]'
          )}
          aria-label={t('layout.desktopSidebar')}
        >
          <SidebarNav collapsed={collapsed} variant="rail" onNavigate={() => setMobileOpen(false)} />
        </aside>

        <main className="flex flex-col min-h-0 min-w-0 flex-1 pt-0 lg:pl-3 pb-[calc(4rem+env(safe-area-inset-bottom))] lg:pb-0 touch-pan-y overflow-y-auto overflow-x-hidden">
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
