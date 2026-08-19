import React, { useEffect, useState } from 'react';
import { Activity, BarChart3, Bell, BookOpen, BriefcaseBusiness, FolderTree, Gauge, Home, LogOut, MessageSquareQuote, Search, Settings2, LineChart, Layers, RotateCcw, Sparkles } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { ALPHASIFT_CONFIG_CHANGED_EVENT, SYSTEM_CONFIG_CHANGED_EVENT, alphasiftApi } from '../../api/alphasift';
import { useAuth } from '../../contexts/AuthContext';
import { useAgentChatStore } from '../../stores/agentChatStore';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { UiTextKey } from '../../i18n/uiText';
import { cn } from '../../utils/cn';
import { clearSystemCache } from '../../utils/systemCache';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { StatusDot } from '../common/StatusDot';
import { UiLanguageToggle } from '../i18n/UiLanguageToggle';
import { ThemeToggle } from '../theme/ThemeToggle';

type SidebarNavProps = {
  collapsed?: boolean;
  onNavigate?: () => void;
  variant?: 'default' | 'rail';
};

type NavItem = {
  key: string;
  labelKey: UiTextKey;
  to: string;
  icon: React.ComponentType<{ className?: string }>;
  exact?: boolean;
  badge?: 'completion';
};

const TOOLTIP_CLASS =
  'absolute left-[calc(100%+14px)] px-2.5 py-1.5 rounded-lg bg-popover text-popover-foreground text-xs font-semibold shadow-md whitespace-nowrap opacity-0 pointer-events-none group-hover:opacity-100 group-hover:translate-x-0 -translate-x-2 transition-all duration-200 z-50 border border-border';

const CollapsedTooltip: React.FC<{ label: string }> = ({ label }) => (
  <div className={TOOLTIP_CLASS} role="tooltip">
    {label}
  </div>
);

const NAV_ITEMS: NavItem[] = [
  { key: 'home', labelKey: 'layout.nav.home', to: '/', icon: Home, exact: true },
  { key: 'chat', labelKey: 'layout.nav.chat', to: '/chat', icon: MessageSquareQuote, badge: 'completion' },
  { key: 'screening', labelKey: 'layout.nav.screening', to: '/screening', icon: Search },
  { key: 'playbook', labelKey: 'layout.nav.playbook', to: '/playbook', icon: BookOpen },
  { key: 'grid', labelKey: 'layout.nav.grid', to: '/grid', icon: Layers as any },
  { key: 'workflows', labelKey: 'layout.nav.workflows', to: '/workflows', icon: Activity },
  { key: 'portfolio', labelKey: 'layout.nav.portfolio', to: '/portfolio', icon: BriefcaseBusiness },
  { key: 'shadow-trading', labelKey: 'layout.nav.shadowTrading', to: '/shadow-trading', icon: LineChart },
  { key: 'decision-signals', labelKey: 'layout.nav.decisionSignals', to: '/decision-signals', icon: Activity },
  { key: 'backtest', labelKey: 'layout.nav.backtest', to: '/backtest', icon: BarChart3 },
  { key: 'alerts', labelKey: 'layout.nav.alerts', to: '/alerts', icon: Bell },
  { key: 'usage', labelKey: 'layout.nav.usage', to: '/usage', icon: Gauge },
  { key: 'server-files', labelKey: 'layout.nav.serverFiles' as UiTextKey, to: '/server-files', icon: FolderTree },
  { key: 'settings', labelKey: 'layout.nav.settings', to: '/settings', icon: Settings2 },
];

export const SidebarNav: React.FC<SidebarNavProps> = ({ collapsed = true, onNavigate, variant = 'default' }) => {
  const { authEnabled, logout } = useAuth();
  const { t } = useUiLanguage();
  const completionBadge = useAgentChatStore((state) => state.completionBadge);
  const [showLogoutConfirm, setShowLogoutConfirm] = useState(false);
  const [showAlphaSiftNav, setShowAlphaSiftNav] = useState(false);
  const [cacheStatus, setCacheStatus] = useState<'idle' | 'clearing' | 'success' | 'error'>('idle');
  const isClearingCache = cacheStatus === 'clearing';

  useEffect(() => {
    let active = true;

    const refreshAlphaSiftStatus = async () => {
      try {
        const status = await alphasiftApi.getStatus();
        if (active) {
          setShowAlphaSiftNav(status.enabled);
        }
      } catch {
        if (active) {
          setShowAlphaSiftNav(false);
        }
      }
    };

    void refreshAlphaSiftStatus();
    window.addEventListener(ALPHASIFT_CONFIG_CHANGED_EVENT, refreshAlphaSiftStatus);
    window.addEventListener(SYSTEM_CONFIG_CHANGED_EVENT, refreshAlphaSiftStatus);

    return () => {
      active = false;
      window.removeEventListener(ALPHASIFT_CONFIG_CHANGED_EVENT, refreshAlphaSiftStatus);
      window.removeEventListener(SYSTEM_CONFIG_CHANGED_EVENT, refreshAlphaSiftStatus);
    };
  }, []);

  const navItems = showAlphaSiftNav ? NAV_ITEMS : NAV_ITEMS.filter((item) => item.key !== 'screening');
  const isRail = variant === 'rail';
  const itemBaseClass = cn(
    'group relative flex h-[var(--nav-item-height)] w-full items-center rounded-2xl border border-transparent text-sm leading-none text-secondary-text transition-all',
    isRail
      ? 'justify-center gap-2.5 px-2'
      : collapsed
        ? 'justify-center px-0'
        : 'gap-3 px-[var(--nav-item-padding-x)]'
  );
  const itemInteractiveClass = cn(
    itemBaseClass,
    'hover:bg-[var(--nav-hover-bg)] hover:text-foreground'
  );
  const itemActiveClass = 'border-[var(--nav-active-border)] bg-[var(--nav-active-bg)] font-medium text-[hsl(var(--primary))]';
  const itemIconClass = cn(isRail ? 'h-[18px] w-[18px]' : 'h-5 w-5', 'shrink-0 transition-transform duration-300');
  const itemLabelClass = cn(
    'truncate transition-[opacity,max-width] duration-300 ease-in-out',
    isRail ? 'text-center' : '',
    collapsed ? 'max-w-0 opacity-0' : 'max-w-[140px] opacity-100'
  );

  return (
    <div className="flex h-full flex-col">
      <button
        type="button"
        onClick={() => void clearSystemCache(setCacheStatus)}
        disabled={isClearingCache}
        className={cn(
          'group relative flex items-center w-full text-left rounded-2xl p-1.5 transition-all duration-200 hover:bg-primary/10 active:scale-95 focus:outline-none',
          isRail ? 'mb-4 justify-center pt-1' : 'mb-3 gap-2 px-1',
          collapsed || isRail ? 'justify-center' : '',
          isClearingCache ? 'opacity-80 cursor-wait' : 'cursor-pointer'
        )}
        title="点击一键清系统缓存"
        aria-label="一键清系统缓存"
      >
        <div
          className={cn(
            'relative flex items-center justify-center bg-primary-gradient text-[hsl(var(--primary-foreground))] shadow-[0_12px_28px_var(--nav-brand-shadow)] transition-all duration-300 group-hover:scale-105 group-hover:shadow-[0_0_20px_rgba(168,85,247,0.5)] shrink-0',
            isRail ? 'h-9 w-9 rounded-[1rem]' : 'h-10 w-10 rounded-2xl'
          )}
        >
          {isClearingCache ? (
            <RotateCcw className={cn('animate-spin text-white', isRail ? 'h-[19px] w-[19px]' : 'h-5 w-5')} />
          ) : cacheStatus === 'success' ? (
            <Sparkles className={cn('text-amber-300 animate-pulse', isRail ? 'h-[19px] w-[19px]' : 'h-5 w-5')} />
          ) : (
            <BarChart3 className={cn(isRail ? 'h-[19px] w-[19px]' : 'h-5 w-5')} />
          )}
        </div>
        {!collapsed ? (
          <div className="min-w-0 flex-1 leading-tight">
            <span className="block font-bold text-foreground text-xs truncate">
              JiaYi Daily Stock
            </span>
            <span className="block text-[10px] font-semibold text-primary hover:underline mt-0.5 tracking-tight truncate">
              {isClearingCache ? '清理中...' : cacheStatus === 'success' ? '缓存已清除' : '一键清系统缓存'}
            </span>
          </div>
        ) : (
          <CollapsedTooltip label={isClearingCache ? '正在清理系统缓存...' : cacheStatus === 'success' ? '缓存已清除！' : '一键清系统缓存'} />
        )}
      </button>

      <nav className={cn('flex flex-col gap-1.5', isRail ? '' : 'flex-1')} aria-label={t('layout.mainNav')}>
        {navItems.map(({ key, labelKey, to, icon: Icon, exact, badge }) => {
          const label = t(labelKey);
          return (
          <NavLink
            key={key}
            to={to}
            end={exact}
            onClick={onNavigate}
            aria-label={label}
            className={({ isActive }) =>
              cn(
                itemInteractiveClass,
                isActive ? itemActiveClass : ''
              )
            }
          >
            {({ isActive }) => (
              <>
                <Icon className={cn(itemIconClass, isActive ? 'text-[var(--nav-icon-active)]' : 'text-current')} />
                {!collapsed ? (
                  <span className={itemLabelClass}>{label}</span>
                ) : (
                  <CollapsedTooltip label={label} />
                )}
                {badge === 'completion' && completionBadge ? (
                  <StatusDot
                    tone="info"
                    data-testid="chat-completion-badge"
                    className={cn(
                      'absolute right-3 border-2 border-background shadow-[0_0_10px_var(--nav-indicator-shadow)]',
                      collapsed ? 'right-2 top-2' : ''
                    )}
                    aria-label={t('layout.newChatMessage')}
                  />
                ) : null}
              </>
            )}
          </NavLink>
          );
        })}

        <ThemeToggle
          variant={isRail ? 'rail' : 'nav'}
          collapsed={collapsed}
          wrapperClassName="w-full"
          triggerClassName={itemInteractiveClass}
          triggerActiveClassName={itemActiveClass}
          iconClassName={itemIconClass}
          labelClassName={itemLabelClass}
        />
        <UiLanguageToggle
          variant={isRail ? 'rail' : 'nav'}
          collapsed={collapsed}
          wrapperClassName="w-full"
          triggerClassName={itemInteractiveClass}
          triggerActiveClassName={itemActiveClass}
          iconClassName={itemIconClass}
          labelClassName={itemLabelClass}
        />
      </nav>

      {authEnabled ? (
        <button
          type="button"
          onClick={() => setShowLogoutConfirm(true)}
          className={cn(
            itemInteractiveClass,
            isRail ? 'mt-1.5' : 'mt-5'
          )}
        >
          <LogOut className={itemIconClass} />
          {!collapsed ? (
            <span className={itemLabelClass}>{t('layout.logout')}</span>
          ) : (
            <CollapsedTooltip label={t('layout.logout')} />
          )}
        </button>
      ) : null}

      <ConfirmDialog
        isOpen={showLogoutConfirm}
        title={t('layout.logoutTitle')}
        message={t('layout.logoutMessage')}
        confirmText={t('layout.logoutConfirm')}
        cancelText={t('common.cancel')}
        isDanger
        onConfirm={() => {
          setShowLogoutConfirm(false);
          onNavigate?.();
          void logout();
        }}
        onCancel={() => setShowLogoutConfirm(false)}
      />
    </div>
  );
};
