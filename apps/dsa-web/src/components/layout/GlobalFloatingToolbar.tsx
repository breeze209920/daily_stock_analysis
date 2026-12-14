import { useEffect, useRef, useState } from 'react';
import { ArrowUp, Bot, LayoutGrid, Search, X } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';

import { ALL_NAV_ITEMS } from '../../app/navigation';
import { reasoningHubStatusLabel, useOptionalReasoningHub } from '../../contexts/ReasoningHubContext';
import { uiText } from '../../i18n/translate';

/**
 * 桌面端全局悬浮面板：只承载「全局动作」，不再重复侧边栏的路由入口。
 *
 * - 圆形按钮右上角显示实时推理中枢长连接状态（在线 / 握手中 / 离线）；
 * - 展开后提供「页面快速跳转」与「回到顶部」，路由跳转后自动收起；
 * - 页面入口统一由 `app/navigation.ts` 提供，这里只做搜索与过滤，避免出现第二份路由清单。
 */
export function GlobalFloatingToolbar() {
  // 展开状态绑定当前路由：路由一变自然收起，无需在 effect 里同步 state。
  const [openFor, setOpenFor] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const hub = useOptionalReasoningHub();
  const status = hub?.status ?? 'offline';
  const statusText = reasoningHubStatusLabel(status);
  const open = openFor === location.pathname;

  useEffect(() => {
    if (!open) return undefined;
    const handlePointerDown = (event: MouseEvent) => {
      if (!wrapRef.current?.contains(event.target as Node)) setOpenFor(null);
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpenFor(null);
    };
    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open]);

  const dotClass = status === 'online'
    ? 'bg-emerald-400'
    : status === 'offline'
      ? 'bg-rose-400'
      : 'bg-amber-400';

  const normalizedQuery = query.trim().toLowerCase();
  const matches = normalizedQuery
    ? ALL_NAV_ITEMS.filter((item) => (
      `${uiText(item.labelKey)} ${item.to}`.toLowerCase().includes(normalizedQuery)
    ))
    : ALL_NAV_ITEMS;

  const go = (path: string) => {
    setOpenFor(null);
    setQuery('');
    navigate(path);
  };

  const backToTop = () => {
    const scrollContainer = document.querySelector('main');
    scrollContainer?.scrollTo?.({ top: 0, behavior: 'smooth' });
    setOpenFor(null);
  };

  // 全屏预览页不挂快捷入口，避免遮挡演示画面
  if (location.pathname === '/force-map-preview') return null;

  return (
    <div
      ref={wrapRef}
      className="fixed right-4 top-1/2 z-[60] hidden -translate-y-1/2 flex-col items-end gap-2 lg:flex"
    >
      {open && (
        <div className="animate-fade-in w-64 overflow-hidden rounded-xl border border-border/60 bg-background/95 shadow-xl backdrop-blur">
          <div className="flex items-center justify-between border-b border-border/40 px-3 py-2">
            <span className="flex items-center gap-1.5 text-labelToken font-medium text-muted-foreground">
              <Bot className="h-3.5 w-3.5" />
              {uiText('auto.components.1628')}
            </span>
            <span className="flex items-center gap-1 text-caption text-muted-foreground">
              <span className={`h-1.5 w-1.5 rounded-full ${dotClass}`} />
              {statusText}
            </span>
          </div>

          <div className="flex items-center gap-2 border-b border-border/40 px-3 py-2">
            <Search className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={uiText('layout.navSearch.placeholder')}
              aria-label={uiText('layout.navSearch.placeholder')}
              className="w-full bg-transparent text-xs text-foreground outline-none placeholder:text-muted-foreground"
            />
          </div>

          <ul className="max-h-72 overflow-y-auto py-1">
            {matches.length === 0 ? (
              <li className="px-3 py-3 text-center text-labelToken text-muted-foreground">
                {uiText('layout.navSearch.empty')}
              </li>
            ) : matches.map((item) => {
              const Icon = item.icon;
              const active = location.pathname === item.to;
              return (
                <li key={item.key}>
                  <button
                    type="button"
                    onClick={() => go(item.to)}
                    className={`flex w-full items-center gap-2.5 px-3 py-1.5 text-left text-xs transition-colors hover:bg-accent/50 ${
                      active ? 'text-primary' : 'text-foreground'
                    }`}
                  >
                    <Icon className="h-4 w-4 shrink-0" />
                    <span className="flex-1 truncate">{uiText(item.labelKey)}</span>
                    <span className="text-caption text-muted-foreground">{item.to}</span>
                  </button>
                </li>
              );
            })}
          </ul>

          <button
            type="button"
            onClick={backToTop}
            className="flex w-full items-center gap-2 border-t border-border/40 px-3 py-2 text-left text-xs text-secondary-text transition-colors hover:bg-accent/50 hover:text-foreground"
          >
            <ArrowUp className="h-4 w-4" />
            <span className="flex-1">{uiText('layout.backToTop')}</span>
          </button>
        </div>
      )}

      <button
        type="button"
        aria-label={open ? uiText('auto.components.2571') : uiText('auto.components.2572')}
        aria-expanded={open}
        onClick={() => setOpenFor(open ? null : location.pathname)}
        className="relative flex h-11 w-11 items-center justify-center rounded-full border border-border/60 bg-background/95 text-foreground shadow-lg backdrop-blur transition-transform hover:scale-105"
      >
        {open ? <X className="h-5 w-5" /> : <LayoutGrid className="h-5 w-5 text-primary" />}
        <span className={`absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full ring-2 ring-background ${dotClass}`} />
      </button>
    </div>
  );
}
