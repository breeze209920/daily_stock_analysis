import type React from 'react';
import { useEffect, useRef, useState } from 'react';
import {
  Activity,
  Bot,
  LayoutGrid,
  Settings,
  TrendingUp,
  Wallet,
  Workflow,
  Wrench,
  X,
} from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';

import { reasoningHubStatusLabel, useOptionalReasoningHub } from '../../contexts/ReasoningHubContext';
import { uiText } from '../../i18n/translate';

interface QuickAction {
  label: string;
  hint: string;
  path: string;
  icon: React.ComponentType<{ className?: string }>;
}

const ACTIONS: QuickAction[] = [
  { label: '盯盘大屏', hint: '首页', path: '/', icon: Activity },
  { label: '决策信号', hint: '信号池', path: '/decision-signals', icon: TrendingUp },
  { label: '持仓策略', hint: '组合', path: '/portfolio', icon: Wallet },
  { label: '智能体工作流', hint: '编排', path: '/workflows', icon: Workflow },
  { label: '工具箱', hint: '工具', path: '/tools', icon: Wrench },
  { label: '系统设置', hint: '配置', path: '/settings', icon: Settings },
];

/**
 * 桌面端全局悬浮工具栏：任何页面都能一键跳回核心工作区。
 *
 * - 桌面端固定在右侧垂直居中，默认收起为一个圆形按钮，避免遮挡报告与图表；
 * - 展开后为纵向快捷入口，当前路由高亮，跳转后自动收起；
 * - 圆形按钮右上角显示实时推理中枢长连接状态（在线 / 握手中 / 离线）。
 */
export function GlobalFloatingToolbar() {
  // 展开状态绑定当前路由：路由一变自然收起，无需在 effect 里同步 state。
  const [openFor, setOpenFor] = useState<string | null>(null);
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

  // 全屏预览页不挂快捷入口，避免遮挡演示画面
  if (location.pathname === '/force-map-preview') return null;

  return (
    <div
      ref={wrapRef}
      className="fixed right-4 top-1/2 z-[60] hidden -translate-y-1/2 flex-col items-end gap-2 lg:flex"
    >
      {open && (
        <div className="animate-fade-in w-52 overflow-hidden rounded-xl border border-border/60 bg-background/95 shadow-xl backdrop-blur">
          <div className="flex items-center justify-between border-b border-border/40 px-3 py-2">
            <span className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
              <Bot className="h-3.5 w-3.5" />
              {uiText('auto.components.1628')}
            </span>
            <span className="flex items-center gap-1 text-[10px] text-muted-foreground">
              <span className={`h-1.5 w-1.5 rounded-full ${dotClass}`} />
              {statusText}
            </span>
          </div>
          <ul className="py-1">
            {ACTIONS.map((action) => {
              const Icon = action.icon;
              const active = location.pathname === action.path;
              return (
                <li key={action.path}>
                  <button
                    type="button"
                    onClick={() => navigate(action.path)}
                    className={`flex w-full items-center gap-2.5 px-3 py-2 text-left text-xs transition-colors hover:bg-accent/50 ${
                      active ? 'text-primary' : 'text-foreground'
                    }`}
                  >
                    <Icon className="h-4 w-4" />
                    <span className="flex-1">{action.label}</span>
                    <span className="text-[10px] text-muted-foreground">{action.hint}</span>
                  </button>
                </li>
              );
            })}
          </ul>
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
