import type React from 'react';
import { Suspense, lazy, useMemo, useState } from 'react';
import { PageHeader } from '../components/common';
import { Tooltip } from '../components/common/Tooltip';
import { cn } from '../utils/cn';

type ToolItem = {
  key: string;
  label: string;
  hint: string;
  Component: React.LazyExoticComponent<React.ComponentType>;
};

type ToolGroup = {
  group: string;
  items: ToolItem[];
};

/**
 * 工具台：把原先铺满侧边导航的功能收进一页，按「研究决策 / 盘中工具 / 系统」分组切换。
 *
 * 各模块原本就是独立页面组件（均不依赖路由参数），这里按需懒加载内联渲染；
 * 原路由（/playbook、/backtest 等）保留不变，深链与旧书签仍可用。
 */
const TOOL_GROUPS: ToolGroup[] = [
  {
    group: '研究决策',
    items: [
      {
        key: 'playbook',
        label: '操盘手册',
        hint: '盘前作战指引与打法清单',
        Component: lazy(() => import('./TradingPlaybookPage')),
      },
      {
        key: 'decision-signals',
        label: '决策 / 信号',
        hint: '决策信号与胜率跟踪',
        Component: lazy(() => import('./DecisionSignalsPage')),
      },
      {
        key: 'workflows',
        label: '深度工作流',
        hint: '多智能体分析流水线',
        Component: lazy(() => import('./AgentWorkflowsPage').then((m) => ({ default: m.AgentWorkflowsPage }))),
      },
      {
        key: 'backtest',
        label: '回测',
        hint: '策略历史回测与实验',
        Component: lazy(() => import('./BacktestPage')),
      },
    ],
  },
  {
    group: '盘中工具',
    items: [
      {
        key: 'trading-platform',
        label: '交易平台',
        hint: '多用户策略执行、券商账户与订单台账',
        Component: lazy(() =>
          import('./TradingPlatformPage').then((module) => ({
            default: () => <module.default embedded />,
          }))
        ),
      },
      {
        key: 'grid',
        label: '网格与解套',
        hint: '网格策略与持仓解套',
        Component: lazy(() => import('./GridStrategyPage').then((m) => ({ default: m.GridStrategyPage }))),
      },
      {
        key: 'shadow-trading',
        label: '暗盘交易',
        hint: '盘后与暗盘异动跟踪',
        Component: lazy(() => import('./ShadowTradingPage')),
      },
      {
        key: 'ipo',
        label: '新股识别',
        hint: '新股上市窗口与复核',
        Component: lazy(() => import('./NewStockPage')),
      },
      {
        key: 'alerts',
        label: '告警',
        hint: '价格与指标告警规则',
        Component: lazy(() => import('./AlertsPage')),
      },
    ],
  },
  {
    group: '系统',
    items: [
      {
        key: 'usage',
        label: '用量',
        hint: '模型与接口用量统计',
        Component: lazy(() => import('./TokenUsagePage')),
      },
      {
        key: 'server-files',
        label: '服务器目录',
        hint: '线上文件与日志查看',
        Component: lazy(() => import('./ServerFilesPage').then((m) => ({ default: m.ServerFilesPage }))),
      },
    ],
  },
];

const ALL_ITEMS = TOOL_GROUPS.flatMap((group) => group.items);

export const ToolsPage: React.FC = () => {
  const [activeKey, setActiveKey] = useState(ALL_ITEMS[0]?.key ?? '');
  const active = useMemo(
    () => ALL_ITEMS.find((item) => item.key === activeKey) ?? ALL_ITEMS[0],
    [activeKey],
  );

  return (
    <div className="flex min-h-full w-full flex-col">
      <div className="border-b border-border/50 bg-background/60 px-4 pt-4 backdrop-blur sm:px-6 lg:px-8">
        <PageHeader
          eyebrow="工具"
          title="工具台"
          description="分散的功能集中在这一页：按分组切换即可，侧边导航只保留常用入口。"
        />
        <div className="mt-4 flex flex-col gap-2 pt-4 pb-3">
          {TOOL_GROUPS.map((group) => (
            <div key={group.group} className="flex flex-col gap-1.5 sm:flex-row sm:items-center sm:gap-3">
              <span className="shrink-0 text-[11px] font-semibold uppercase tracking-[0.18em] text-secondary-text sm:w-16">
                {group.group}
              </span>
              <div className="flex flex-wrap gap-1.5">
                {group.items.map((item) => {
                  const isActive = item.key === active?.key;
                  return (
                    <Tooltip key={item.key} content={item.hint}>
                      <button
                        type="button"
                        aria-current={isActive ? 'page' : undefined}
                        onClick={() => setActiveKey(item.key)}
                        className={cn(
                          'rounded-full border px-3 py-1.5 text-sm transition-colors',
                          isActive
                            ? 'border-[var(--nav-active-border)] bg-[var(--nav-active-bg)] font-medium text-[hsl(var(--primary))]'
                            : 'border-border/60 bg-card/60 text-secondary-text hover:bg-hover hover:text-foreground',
                        )}
                      >
                        {item.label}
                      </button>
                    </Tooltip>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="min-w-0 flex-1">
        <Suspense
          fallback={(
            <div className="px-4 py-10 text-sm text-secondary-text sm:px-6 lg:px-8">
              正在加载「{active?.label ?? ''}」…
            </div>
          )}
        >
          {active ? <active.Component /> : null}
        </Suspense>
      </div>
    </div>
  );
};

export default ToolsPage;
