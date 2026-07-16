import React from 'react';
import { NavLink } from 'react-router-dom';
import { Home, MessageSquareQuote, BriefcaseBusiness, Bell, Menu } from 'lucide-react';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { useAgentChatStore } from '../../stores/agentChatStore';
import { cn } from '../../utils/cn';
import { StatusDot } from '../common/StatusDot';

type MobileBottomNavProps = {
  onOpenMenu: () => void;
};

export const MobileBottomNav: React.FC<MobileBottomNavProps> = ({ onOpenMenu }) => {
  const { t } = useUiLanguage();
  const completionBadge = useAgentChatStore((state) => state.completionBadge);

  const navItems = [
    { key: 'home', labelKey: 'layout.nav.home', to: '/', icon: Home, exact: true },
    { key: 'chat', labelKey: 'layout.nav.chat', to: '/chat', icon: MessageSquareQuote, badge: 'completion' },
    { key: 'portfolio', labelKey: 'layout.nav.portfolio', to: '/portfolio', icon: BriefcaseBusiness },
    { key: 'alerts', labelKey: 'layout.nav.alerts', to: '/alerts', icon: Bell },
  ];

  return (
    <nav className="fixed inset-x-0 bottom-0 z-40 flex h-[calc(4rem+env(safe-area-inset-bottom))] items-start justify-around border-t border-border/50 bg-background/85 px-2 pt-1 pb-[env(safe-area-inset-bottom)] backdrop-blur-lg lg:hidden shadow-[0_-4px_24px_rgba(0,0,0,0.04)] dark:shadow-[0_-4px_24px_rgba(0,0,0,0.2)]">
      {navItems.map(({ key, labelKey, to, icon: Icon, exact, badge }) => (
        <NavLink
          key={key}
          to={to}
          end={exact}
          className={({ isActive }) =>
            cn(
              'group relative flex flex-col items-center justify-center gap-1 w-16 h-14 transition-colors',
              isActive ? 'text-[hsl(var(--primary))]' : 'text-secondary-text hover:text-foreground'
            )
          }
        >
          {({ isActive }) => (
            <>
              <div className={cn('relative flex items-center justify-center p-1 rounded-xl transition-all duration-300', isActive ? 'bg-[hsl(var(--primary))/10]' : '')}>
                <Icon className={cn('h-5 w-5 transition-transform duration-300', isActive ? 'scale-110' : 'scale-100')} />
                {badge === 'completion' && completionBadge ? (
                  <StatusDot
                    tone="info"
                    className="absolute -right-0.5 -top-0.5 border-2 border-background"
                  />
                ) : null}
              </div>
              {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
              <span className="text-[10px] font-medium leading-none">{t(labelKey as any)}</span>
            </>
          )}
        </NavLink>
      ))}
      
      <button
        type="button"
        onClick={onOpenMenu}
        className="group relative flex flex-col items-center justify-center gap-1 w-16 h-14 text-secondary-text hover:text-foreground transition-colors"
      >
        <div className="relative flex items-center justify-center p-1 rounded-xl">
          <Menu className="h-5 w-5" />
        </div>
        <span className="text-[10px] font-medium leading-none">{t('layout.navMenu')}</span>
      </button>
    </nav>
  );
};
