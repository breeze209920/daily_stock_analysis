import React, { useEffect, useState } from 'react';
import { BarChart3, LogOut, NotebookPen, RotateCcw, Sparkles } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { NAV_SECTIONS, prefetchNavRoute } from '../../app/navigation';
import { ALPHASIFT_CONFIG_CHANGED_EVENT, SYSTEM_CONFIG_CHANGED_EVENT, alphasiftApi } from '../../api/alphasift';
import { useAuth } from '../../contexts/AuthContext';
import { useAgentChatStore } from '../../stores/agentChatStore';
import { useNewsCaptureStore } from '../../stores/newsCaptureStore';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { cn } from '../../utils/cn';
import { clearSystemCache } from '../../utils/systemCache';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { StatusDot } from '../common/StatusDot';
import { Tooltip } from '../common/Tooltip';
import { uiText } from '../../i18n/translate';

type SidebarNavProps = {
  collapsed?: boolean;
  onNavigate?: () => void;
  variant?: 'default' | 'rail';
};

export const SidebarNav: React.FC<SidebarNavProps> = ({ collapsed = true, onNavigate, variant = 'default' }) => {
  const { authEnabled, logout } = useAuth();
  const { t } = useUiLanguage();
  const completionBadge = useAgentChatStore((state) => state.completionBadge);
  const toggleNewsCapture = useNewsCaptureStore((state) => state.toggle);
  const [showLogoutConfirm, setShowLogoutConfirm] = useState(false);
  const [showAlphaSiftNav, setShowAlphaSiftNav] = useState(false);
  const [showSanctumNav] = useState(true);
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

  // 选股入口依赖 AlphaSift 是否启用；按域过滤而不是把整条导航拍平。
  // 静研堂域：跟随后端 SANCTUM_ENABLED 开关；前端 showSanctumNav 默认 false，
  // 由后续 system-config 或单独 feature flag 驱动；未启用时整域隐藏。
  const visibleSections = NAV_SECTIONS
    .filter((section) => showSanctumNav || section.key !== 'sanctum')
    .map((section) => ({
      ...section,
      items: showAlphaSiftNav
        ? section.items
        : section.items.filter((item) => item.key !== 'screening'),
    }))
    .filter((section) => section.items.length > 0);
  const isRail = variant === 'rail';
  const itemBaseClass = cn(
    'group relative flex w-full items-center rounded-2xl border border-transparent text-sm leading-none text-secondary-text transition-all',
    isRail ? 'h-10' : 'h-[var(--nav-item-height)]',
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
    'flex-1 truncate transition-[opacity,max-width] duration-300 ease-in-out',
    isRail ? 'text-center' : '',
    collapsed ? 'max-w-0 opacity-0' : 'max-w-[140px] opacity-100'
  );
  const tooltipSide = isRail ? 'right' : 'bottom';
  const [showCacheConfirm, setShowCacheConfirm] = useState(false);
  const cacheLabel = isClearingCache
    ? '正在清理系统缓存...'
    : cacheStatus === 'success'
      ? '缓存已清除！'
      : '一键清系统缓存';
  const cacheButton = (
    <button
      type="button"
      onClick={() => setShowCacheConfirm(true)}
      disabled={isClearingCache}
      className={cn(
        'group relative flex items-center w-full text-left rounded-2xl p-1.5 transition-all duration-200 hover:bg-primary/10 active:scale-95 focus:outline-none',
        isRail ? 'mb-4 justify-center pt-1' : 'mb-3 gap-2 px-1',
        collapsed || isRail ? 'justify-center' : '',
        isClearingCache ? 'opacity-80 cursor-wait' : 'cursor-pointer'
      )}
      data-tooltip="点击一键清系统缓存"
      aria-label={uiText('auto.components.1632')}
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
            {isClearingCache ? uiText('auto.components.1633') : cacheStatus === 'success' ? uiText('auto.components.1634') : uiText('auto.components.1632')}
          </span>
        </div>
      ) : null}
    </button>
  );

  return (
    <div className="flex h-full flex-col">
      {collapsed ? (
        <Tooltip content={cacheLabel} side={tooltipSide} className="w-full">
          {cacheButton}
        </Tooltip>
      ) : cacheButton}

      <nav
        className={cn(
          'flex min-h-0 flex-col gap-1.5 overscroll-contain',
          isRail ? 'overflow-y-auto' : 'flex-1 overflow-y-auto pr-1',
        )}
        aria-label={t('layout.mainNav')}
      >
        {visibleSections.map((section, sectionIndex) => (
          <div
            key={section.key}
            className={cn(
              'flex flex-col gap-1.5',
              sectionIndex > 0
                ? (collapsed
                  ? 'mt-1 border-t border-border/40 pt-1'
                  : 'mt-2 border-t border-border/40 pt-2')
                : ''
            )}
          >
            {!collapsed ? (
              <span className="px-2 text-[10px] font-semibold uppercase tracking-[0.16em] text-muted-text">
                {t(section.labelKey)}
              </span>
            ) : null}
            {section.items.map(({ key, labelKey, to, icon: Icon, exact, badge, tag }) => {
          const label = t(labelKey);
          const navLink = (
          <NavLink
            key={key}
            to={to}
            end={exact}
            onClick={onNavigate}
            onPointerEnter={() => prefetchNavRoute(to)}
            onFocus={() => prefetchNavRoute(to)}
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
                ) : null}
                {!collapsed && tag === 'ops' ? (
                  <span className="ml-auto rounded bg-hover px-1 py-0.5 text-[9px] leading-none text-muted-text">
                    {t('layout.nav.tag.ops')}
                  </span>
                ) : null}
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
          const rendered = collapsed ? (
            <Tooltip
              key={key}
              content={label}
              side={tooltipSide}
              className="w-full"
            >
              {navLink}
            </Tooltip>
          ) : navLink;
          if (key !== 'sim') {
            return rendered;
          }
          // 「模拟盘」后挂一个悬浮速记入口：不跳页，直接唤起全局记录面板。
          const captureLabel = t('layout.nav.newsCapture');
          const captureButton = (
            <button
              type="button"
              onClick={() => {
                toggleNewsCapture();
                onNavigate?.();
              }}
              aria-label={captureLabel}
              className={cn(itemInteractiveClass, 'shrink-0')}
            >
              <NotebookPen className={itemIconClass} />
              {!collapsed ? <span className={itemLabelClass}>{captureLabel}</span> : null}
            </button>
          );
          return (
            <React.Fragment key={key}>
              {rendered}
              {collapsed ? (
                <Tooltip content={captureLabel} side={tooltipSide} className="w-full">
                  {captureButton}
                </Tooltip>
              ) : (
                captureButton
              )}
            </React.Fragment>
          );
            })}
          </div>
        ))}
      </nav>

      {authEnabled ? (
        collapsed ? (
          <Tooltip content={t('layout.logout')} side={tooltipSide} className="w-full">
            <button
              type="button"
              onClick={() => setShowLogoutConfirm(true)}
              className={cn(itemInteractiveClass, 'shrink-0', isRail ? 'mt-1.5' : 'mt-5')}
              aria-label={t('layout.logout')}
            >
              <LogOut className={itemIconClass} />
            </button>
          </Tooltip>
        ) : (
          <button
            type="button"
            onClick={() => setShowLogoutConfirm(true)}
            className={cn(itemInteractiveClass, 'shrink-0', isRail ? 'mt-1.5' : 'mt-5')}
            aria-label={t('layout.logout')}
          >
            <LogOut className={itemIconClass} />
            <span className={itemLabelClass}>{t('layout.logout')}</span>
          </button>
        )
      ) : null}

      <ConfirmDialog
        isOpen={showCacheConfirm}
        title={uiText('auto.components.1635')}
        message="将清空本地缓存与登录态并重新加载页面，确定继续吗？"
        confirmText={uiText('auto.components.1636')}
        cancelText={t('common.cancel')}
        isDanger
        onConfirm={() => {
          setShowCacheConfirm(false);
          void clearSystemCache(setCacheStatus);
        }}
        onCancel={() => setShowCacheConfirm(false)}
      />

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
