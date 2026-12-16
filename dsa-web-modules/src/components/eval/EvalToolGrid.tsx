/**
 * 智能评估工具网格（截图2 还原）——「持仓」为打通入口
 *
 * 目标路径：apps/dsa-web/src/components/eval/EvalToolGrid.tsx
 * 关键：持仓入口角标 = holdings.length（同源 store），点击 openPanel + 定位面板。
 */
import type React from 'react';
import {
  Braces,
  Filter,
  Sparkles,
  BriefcaseBusiness,
  Activity,
  Gem,
  CircleDot,
  Circle,
  Clock3,
  Newspaper,
} from 'lucide-react';
import { cn } from '../../utils/cn';
import { useHoldingsBridge } from '../../store/useHoldingsBridge';

interface ToolItem {
  key: string;
  label: string;
  icon: React.ReactNode;
  badge?: string;
  /** 是否为持仓打通入口 */
  entry?: boolean;
}

const TOOLS: ToolItem[] = [
  { key: 'all', label: '全部', icon: <Braces className="h-5 w-5" />, badge: '99+' },
  { key: 'filter', label: '指定筛选', icon: <Filter className="h-5 w-5" />, badge: '48' },
  { key: 'rec', label: '今日推荐', icon: <Sparkles className="h-5 w-5" /> },
  { key: 'holdings', label: '持仓', icon: <BriefcaseBusiness className="h-5 w-5" />, entry: true },
  { key: 'emotion', label: '情绪流向', icon: <Activity className="h-5 w-5" />, badge: '24' },
  { key: 'high', label: '高价值', icon: <Gem className="h-5 w-5" />, badge: '37' },
  { key: 'mid', label: '中等价值', icon: <CircleDot className="h-5 w-5" /> },
  { key: 'low', label: '低价值', icon: <Circle className="h-5 w-5" /> },
  { key: 'pending', label: '待评估', icon: <Clock3 className="h-5 w-5" /> },
  { key: 'news', label: '资讯信号', icon: <Newspaper className="h-5 w-5" />, badge: '4' },
];

interface Props {
  /** 非持仓入口的占位提示（接真实模块时用） */
  onOtherEntry?: (key: string, label: string) => void;
}

export default function EvalToolGrid({ onOtherEntry }: Props): React.ReactElement {
  const holdingsCount = useHoldingsBridge((s) => s.holdings.length);
  const panelOpen = useHoldingsBridge((s) => s.panelOpen);
  const openPanel = useHoldingsBridge((s) => s.openPanel);

  const onHoldings = () => {
    openPanel();
    document
      .getElementById('my-holdings-panel')
      ?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  return (
    <div className="grid grid-cols-3 sm:grid-cols-5 gap-2">
      {TOOLS.map((tool) => {
        const isHoldings = !!tool.entry;
        const linked = isHoldings && panelOpen;
        return (
          <button
            key={tool.key}
            type="button"
            className={cn(
              'relative flex flex-col items-center gap-1.5 rounded-xl border border-border bg-tile px-2 py-3 min-h-[78px] transition-colors hover:border-primary/40',
              isHoldings && 'border-warning/45 bg-warning/5',
              linked && 'border-warning bg-warning/10 ring-1 ring-warning/30',
            )}
            onClick={() => {
              if (isHoldings) onHoldings();
              else if (onOtherEntry) onOtherEntry(tool.key, tool.label);
            }}
            title={isHoldings ? '点击查看并管理我的持仓' : (onOtherEntry ? `进入${tool.label}` : `${tool.label}（需接入真实评估模块）`)}
          >
            <span className="absolute -top-1.5 right-1.5 rounded-full bg-danger text-white font-mono text-[10px] font-bold px-1.5 min-w-5 text-center">
              {isHoldings ? holdingsCount : tool.badge}
            </span>
            <span className={cn('text-secondary', isHoldings && 'text-warning')}>{tool.icon}</span>
            <span className={cn('text-xs whitespace-nowrap text-secondary', isHoldings && 'text-warning font-bold')}>
              {tool.label}
            </span>
            {linked && (
              <span className="absolute -bottom-2 left-1/2 -translate-x-1/2 whitespace-nowrap rounded-full bg-warning text-bg text-[9px] font-bold px-1.5">
                ✓ 已打通
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
