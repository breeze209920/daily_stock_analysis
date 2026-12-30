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
          'mx-auto flex h-full w-full transition-all duration-300 ease-in-out pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)]'
        )}
      >
        <aside
          className={cn(
            'ui-shell-rail z-40 hidden shrink-0 overflow-visible p-2 transition-all duration-300 ease-in-out lg:flex',
            'h-[100dvh] self-start',
            collapsed ? 'w-[64px]' : 'w-[196px]'
          )}
          aria-label={t('layout.desktopSidebar')}
        >
          <SidebarNav collapsed={collapsed} variant="rail" onNavigate={() => setMobileOpen(false)} />
        </aside>

        <main
          data-scroll-root="main"
          className={cn(
            // 移动端底部留白 = 底栏高度（4rem）。原值 7.25rem 是「底栏 + 底部浮动行 3.25rem」，
            // 浮动行已收进页眉「更多」，多出的 3.25rem 会在底栏上方留一条空块。
            // 右侧悬浮球与工具条已收进左侧导航栏，主区不再为右侧浮球预留 lg:pr-14。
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
        side="left"
      >
        <SidebarNav collapsed={false} onNavigate={() => setMobileOpen(false)} />
      </Drawer>
    </div>
  );
};
