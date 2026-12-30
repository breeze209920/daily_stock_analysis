import React from 'react';
import { NavLink } from 'react-router-dom';
import { Menu } from 'lucide-react';
import { MOBILE_NAV_ITEMS, prefetchNavRoute } from '../../app/navigation';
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

  return (
    <nav className="fixed inset-x-0 bottom-0 z-dock flex h-[calc(4rem+env(safe-area-inset-bottom))] items-start justify-around border-t border-border/60 bg-background px-2 pt-1 pb-[env(safe-area-inset-bottom)] lg:hidden">
      {MOBILE_NAV_ITEMS.map(({ key, labelKey, to, icon: Icon, exact, badge }) => (
        <NavLink
          key={key}
          to={to}
          end={exact}
          onPointerEnter={() => prefetchNavRoute(to)}
          onFocus={() => prefetchNavRoute(to)}
          className={({ isActive }) =>
            cn(
              'group relative flex h-14 min-w-0 flex-1 flex-col items-center justify-center gap-1 transition-colors',
              isActive ? 'text-primary' : 'text-secondary-text hover:text-foreground'
            )
          }
        >
          {({ isActive }) => (
            <>
              <div className={cn('relative flex items-center justify-center p-1 rounded-lg transition-colors', isActive ? 'bg-primary/10' : '')}>
                <Icon className="h-5 w-5" />
                {badge === 'completion' && completionBadge ? (
                  <StatusDot
                    tone="info"
                    className="absolute -right-0.5 -top-0.5 border-2 border-background"
                  />
                ) : null}
              </div>
              <span className="text-caption font-medium leading-none">{t(labelKey)}</span>
            </>
          )}
        </NavLink>
      ))}
      
      <button
        type="button"
        onClick={onOpenMenu}
        aria-label={t('layout.navMenu')}
        className="group relative flex h-14 min-w-0 flex-1 flex-col items-center justify-center gap-1 text-secondary-text transition-colors hover:text-foreground"
      >
        <div className="relative flex items-center justify-center p-1 rounded-lg">
          <Menu className="h-5 w-5" />
        </div>
        <span className="text-caption font-medium leading-none">{t('layout.navMenu')}</span>
      </button>
    </nav>
  );
};
