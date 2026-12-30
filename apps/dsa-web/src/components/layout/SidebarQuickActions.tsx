import React, { useSyncExternalStore } from 'react';
import { Activity, Bot, Sparkles } from 'lucide-react';

import { cn } from '../../utils/cn';
import { useRobotStore } from '../../stores/robotStore';
import {
  getExpandedFloatingWidget,
  subscribeExpandedFloatingWidget,
  toggleFloatingWidget,
  type FloatingWidgetSlot,
} from '../../utils/floatingWidgetBus';
import { uiText } from '../../i18n/translate';
import { Tooltip } from '../common/Tooltip';
import {
  reasoningHubStatusLabel,
  useOptionalReasoningHub,
} from '../../contexts/ReasoningHubContext';

type SidebarQuickActionsProps = {
  collapsed?: boolean;
  onNavigate?: () => void;
};

/**
 * 左侧导航栏「快捷操作」区：承接原右侧竖列与右下角悬浮球入口。
 * 页面右侧不再渲染常驻收起态浮球；点击按钮通过 floatingWidgetBus 切换对应面板，
 * 桌面端面板在左侧导航栏右侧展开，移动端从底部展开。
 */
export const SidebarQuickActions: React.FC<SidebarQuickActionsProps> = ({
  collapsed = true,
  onNavigate,
}) => {
  const expandedSlot = useSyncExternalStore(subscribeExpandedFloatingWidget, getExpandedFloatingWidget);
  const isWidgetVisible = useRobotStore((state) => state.isWidgetVisible);
  const robotStatus = useRobotStore((state) => state.robotStatus);
  const activeTaskCount = useRobotStore((state) => state.activeTaskCount);
  const reasoningHub = useOptionalReasoningHub();
  const hubStatus = reasoningHub?.status ?? 'offline';
  const hubStatusLabel = `${uiText('auto.components.532')} · ${reasoningHubStatusLabel(hubStatus)}`;
  const hubStatusDotClass = hubStatus === 'online'
    ? 'bg-emerald-400'
    : hubStatus === 'offline'
      ? 'bg-rose-400'
      : 'bg-amber-400';

  const items: Array<{
    slot: FloatingWidgetSlot;
    label: string;
    ariaLabel: string;
    icon: React.ReactNode;
    indicator?: React.ReactNode;
  }> = [
    {
      slot: 'today',
      label: uiText('auto.components.1340'),
      ariaLabel: uiText('auto.components.1341'),
      icon: <Sparkles className="h-5 w-5 shrink-0" aria-hidden="true" />,
    },
    {
      slot: 'weight',
      label: uiText('auto.components.1391'),
      ariaLabel: uiText('auto.components.1392'),
      icon: <Activity className="h-5 w-5 shrink-0" aria-hidden="true" />,
    },
    ...(isWidgetVisible
      ? [{
        slot: 'robot' as const,
        label: uiText('auto.components.1972'),
        ariaLabel: uiText('auto.components.1973'),
        icon: <Bot className="h-5 w-5 shrink-0" aria-hidden="true" />,
        indicator: (
          <>
            <span
              className={cn(
                'absolute -right-1 -top-1 h-2 w-2 rounded-full ring-2 ring-background',
                robotStatus === 'alert'
                  ? 'bg-rose-500'
                  : robotStatus === 'scanning'
                    ? 'bg-sky-400'
                    : 'bg-emerald-400',
              )}
              aria-hidden="true"
            />
            {activeTaskCount > 0 ? (
              <span className="absolute -right-2 -top-2 flex h-4 min-w-4 items-center justify-center rounded-full bg-indigo-500 px-1 text-microToken font-bold leading-none text-white shadow-sm">
                {activeTaskCount}
              </span>
            ) : null}
          </>
        ),
      }]
      : []),
  ];

  const wrapTooltip = (node: React.ReactNode, content: string, key: string) =>
    collapsed ? (
      <Tooltip key={key} content={content} side="right" className="w-full">
        {node}
      </Tooltip>
    ) : (
      <React.Fragment key={key}>{node}</React.Fragment>
    );

  const hubStatusIndicator = (
    <div
      data-testid="reasoning-hub-status"
      role="status"
      aria-label={hubStatusLabel}
      className={cn(
        'flex w-full items-center text-xs text-muted-foreground',
        collapsed ? 'h-10 justify-center px-0' : 'h-10 gap-3 px-3',
      )}
    >
      <span className={cn('h-2 w-2 shrink-0 rounded-full ring-2 ring-background', hubStatusDotClass)} aria-hidden="true" />
      {!collapsed ? <span className="min-w-0 truncate">{hubStatusLabel}</span> : null}
    </div>
  );

  return (
    <div className="flex shrink-0 flex-col gap-1 pb-1" data-testid="sidebar-quick-actions">
      <div className="ui-shell-sep shrink-0" />
      {wrapTooltip(hubStatusIndicator, hubStatusLabel, 'reasoning-hub-status')}
      <div className="ui-shell-sep shrink-0" />
      {items.map((item) => {
        const isExpanded = expandedSlot === item.slot;
        const button = (
          <button
            type="button"
            aria-label={item.ariaLabel}
            aria-expanded={isExpanded}
            onClick={() => {
              toggleFloatingWidget(item.slot);
              onNavigate?.();
            }}
            className={cn(
              'ui-shell-nav-item group relative flex w-full items-center text-sm leading-none',
              collapsed ? 'h-10 justify-center px-0' : 'h-10 gap-3 px-3',
              isExpanded ? 'font-medium' : '',
            )}
          >
            <span className="relative inline-flex shrink-0 items-center justify-center">
              {item.icon}
              {item.indicator}
            </span>
            {!collapsed ? <span className="min-w-0 flex-1 truncate text-left">{item.label}</span> : null}
          </button>
        );
        return wrapTooltip(button, item.label, item.slot);
      })}
    </div>
  );
};
