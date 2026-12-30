import React, { useEffect, useState } from 'react';
import { ArrowUp, BarChart3, LogOut, RotateCcw, Sparkles } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { NAV_SECTIONS, prefetchNavRoute } from '../../app/navigation';
import { ALPHASIFT_CONFIG_CHANGED_EVENT, SYSTEM_CONFIG_CHANGED_EVENT, alphasiftApi } from '../../api/alphasift';
import { useAuth } from '../../contexts/AuthContext';
import { useAgentChatStore } from '../../stores/agentChatStore';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { cn } from '../../utils/cn';
import { clearSystemCache } from '../../utils/systemCache';
import { scrollToTop } from '../../utils/scrollRoot';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { StatusDot } from '../common/StatusDot';
import { Tooltip } from '../common/Tooltip';
import { uiText } from '../../i18n/translate';
import { SidebarQuickActions } from './SidebarQuickActions';

type SidebarNavProps = {
  collapsed?: boolean;
  onNavigate?: () => void;
  variant?: 'default' | 'rail';
};

/**
 * 终端式主导航：品牌 — 导航分组 — 工具/退出 三段式。
 * 外观采用 ui-shell-* 语义类（实色底、单描边、方形柔角、单色激活指示条），
 * 交互与可访问性契约保持原样：链接顺序、aria-label、data-testid、折叠态 tooltip portal。
 */
export const SidebarNav: React.FC<SidebarNavProps> = ({ collapsed = true, onNavigate, variant = 'default' }) => {
  const { authEnabled, logout } = useAuth();
  const { t } = useUiLanguage();
  const completionBadge = useAgentChatStore((state) => state.completionBadge);
  const [showLogoutConfirm, setShowLogoutConfirm] = useState(false);
  const [showAlphaSiftNav, setShowAlphaSiftNav] = useState(false);
  const [cacheStatus, setCacheStatus] = useState<'idle' | 'clearing' | 'success' | 'error'>('idle');
  const [showCacheConfirm, setShowCacheConfirm] = useState(false);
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
  const visibleSections = NAV_SECTIONS
    .map((section) => ({
      ...section,
      items: showAlphaSiftNav
        ? section.items
        : section.items.filter((item) => item.key !== 'screening'),
    }))
    .filter((section) => section.items.length > 0);

  const isRail = variant === 'rail';
  const tooltipSide = isRail ? 'right' : 'bottom';
  const showLabels = !collapsed;

  const navItem = (
    { labelKey, icon: Icon, badge }: (typeof visibleSections)[number]['items'][number],
    isActive: boolean,
  ) => {
    const label = t(labelKey);
    return (
      <>
        <Icon
          className={cn(
            'h-5 w-5 shrink-0 transition-transform duration-300',
            isActive ? 'text-current' : 'text-current',
          )}
          aria-hidden="true"
        />
        {showLabels ? <span className="min-w-0 flex-1 truncate text-left">{label}</span> : null}
        {badge === 'completion' && completionBadge ? (
          <StatusDot
            tone="info"
            data-testid="chat-completion-badge"
            className={cn(
              'ui-shell-nav-badge absolute',
              showLabels ? 'right-3' : 'right-1.5 top-1.5',
            )}
            aria-label={t('layout.newChatMessage')}
          />
        ) : null}
      </>
    );
  };

  const cacheLabel = isClearingCache
    ? '正在清理系统缓存...'
    : cacheStatus === 'success'
      ? '缓存已清除！'
      : '一键清系统缓存';

  // 品牌标记 = 清缓存入口（保留 aria-label 与行为），终端化为纯色方块。
  const brandButton = (
    <button
      type="button"
      onClick={() => setShowCacheConfirm(true)}
      disabled={isClearingCache}
      className={cn(
        'ui-shell-brand relative flex-shrink-0 focus:outline-none disabled:cursor-wait disabled:opacity-80',
        showLabels ? 'ml-1' : '',
      )}
      aria-label={uiText('auto.components.1632')}
    >
      {isClearingCache ? (
        <RotateCcw className="h-[21px] w-[21px] animate-spin" />
      ) : cacheStatus === 'success' ? (
        <Sparkles className="h-[21px] w-[21px] text-amber-300" />
      ) : (
        <BarChart3 className="h-[21px] w-[21px]" />
      )}
    </button>
  );

  // 全站唯一「回到顶部」：保留原圆形样式，固定在底部「退出」正上方（文档流内，不再 fixed 悬浮遮挡退出）。
  const backToTopButton = (
    <button
      type="button"
      onClick={() => {
        const reducedMotion =
          typeof window !== 'undefined' && (window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches ?? false);
        scrollToTop(reducedMotion ? 'auto' : 'smooth');
        onNavigate?.();
      }}
      className={cn(
        'ui-shell-nav-item group relative flex w-full items-center text-sm leading-none',
        showLabels ? 'h-10 gap-3 px-3' : 'h-10 justify-center px-0',
      )}
      aria-label={uiText('layout.backToTop')}
      data-testid="sidebar-back-to-top"
    >
      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-border/60 bg-background/85 text-secondary-text shadow-sm transition-colors group-hover:text-primary">
        <ArrowUp className="h-4 w-4" aria-hidden="true" />
      </span>
      {showLabels ? <span className="min-w-0 flex-1 truncate text-left">{uiText('layout.backToTop')}</span> : null}
    </button>
  );

  const logoutButton = (
    <button
      type="button"
      onClick={() => setShowLogoutConfirm(true)}
      className={cn(
        'ui-shell-nav-item group relative flex w-full items-center text-sm leading-none',
        showLabels ? 'h-10 gap-3 px-3' : 'h-10 justify-center px-0',
      )}
      aria-label={t('layout.logout')}
    >
      <LogOut className="h-5 w-5 shrink-0" aria-hidden="true" />
      {showLabels ? <span className="min-w-0 flex-1 truncate text-left">{t('layout.logout')}</span> : null}
    </button>
  );

  const wrapTooltip = (node: React.ReactNode, content: string, key?: string) =>
    collapsed ? (
      <Tooltip key={key} content={content} side={tooltipSide} className="w-full">
        {node}
      </Tooltip>
    ) : (
      <React.Fragment key={key}>{node}</React.Fragment>
    );

  return (
    <div className="flex h-full flex-col">
      {/* 品牌区 */}
      <div className={cn('flex shrink-0 items-center', showLabels ? 'gap-2.5 p-2' : 'justify-center pb-2 pt-1')}>
        {collapsed ? wrapTooltip(brandButton, cacheLabel) : brandButton}
        {showLabels ? (
          <div className="min-w-0 leading-tight">
            <span className="block truncate text-xs font-bold text-foreground">JiaYi Daily Stock</span>
            <span className="mt-0.5 block truncate text-caption font-semibold text-primary">
              {isClearingCache
                ? uiText('auto.components.1633')
                : cacheStatus === 'success'
                  ? uiText('auto.components.1634')
                  : uiText('auto.components.1632')}
            </span>
          </div>
        ) : null}
      </div>

      <div className="ui-shell-sep shrink-0" />

      <nav
        className={cn(
          'flex min-h-0 flex-col gap-1 overscroll-contain',
          isRail ? 'overflow-y-auto' : 'flex-1 overflow-y-auto pr-1',
        )}
        aria-label={t('layout.mainNav')}
      >
        {visibleSections.map((section, sectionIndex) => (
          <div
            key={section.key}
            className="flex flex-col gap-1"
          >
            {sectionIndex > 0 ? <div className="ui-shell-sep shrink-0" /> : null}
            {showLabels && section.items.length > 1 ? (
              <span className="ui-shell-group-label px-2 text-left uppercase">
                {t(section.labelKey)}
              </span>
            ) : null}
            {section.items.map((item) => {
              const label = t(item.labelKey);
              const link = (
                <NavLink
                  to={item.to}
                  end={item.exact}
                  onClick={onNavigate}
                  onPointerEnter={() => prefetchNavRoute(item.to)}
                  onFocus={() => prefetchNavRoute(item.to)}
                  aria-label={label}
                  className={({ isActive }) =>
                    cn(
                      'ui-shell-nav-item group relative flex w-full items-center text-sm leading-none',
                      showLabels ? 'h-10 gap-3 px-3' : 'h-10 justify-center px-0',
                      isActive ? 'font-medium' : '',
                    )
                  }
                >
                  {({ isActive }) => navItem(item, isActive)}
                </NavLink>
              );
              return wrapTooltip(link, label, item.key);
            })}
          </div>
        ))}
      </nav>

      <SidebarQuickActions
        collapsed={collapsed}
        onNavigate={onNavigate}
      />

      <div className="mt-auto shrink-0" data-testid="sidebar-bottom-actions">
        <div className="ui-shell-sep" />
        <div className="flex flex-col px-0">
          {collapsed ? wrapTooltip(backToTopButton, uiText('layout.backToTop')) : backToTopButton}
          {authEnabled ? (collapsed ? wrapTooltip(logoutButton, t('layout.logout')) : logoutButton) : null}
        </div>
      </div>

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
