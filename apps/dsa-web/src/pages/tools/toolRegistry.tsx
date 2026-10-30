import type React from 'react';
import { lazy } from 'react';

export type ToolItem = {
  key: string;
  path: string;
  label: string;
  hint: string;
  Component: React.LazyExoticComponent<React.ComponentType>;
};

/** 与 `app/navigation.ts` 的 5 域保持一致，只保留承载内嵌控制台的低频工具域。 */
export type ToolDomain = '行情分析' | '持仓与交易' | '监控预警' | '复盘研究';

export type ToolGroup = {
  domain: ToolDomain;
  items: ToolItem[];
};

/**
 * URL 稳定的低频工具清单。独立页面路由始终可用（书签 / 深链），
 * 这里只负责「工具」页内嵌控制台的分组与排序。
 *
 * 分组口径跟随主导航的域划分，避免同一功能在侧边栏和工具页里被归到两个体系。
 */
export const TOOL_GROUPS: readonly ToolGroup[] = [
  {
    domain: '行情分析',
    items: [
      {
        key: 'decision-signals',
        path: '/decision-signals',
        label: '决策 / 信号',
        hint: '决策信号与胜率跟踪',
        Component: lazy(() => import('../DecisionSignalsPage')),
      },
    ],
  },
  {
    domain: '持仓与交易',
    items: [
      {
        key: 'playbook',
        path: '/playbook',
        label: '操盘手册',
        hint: '盘前作战指引与打法清单',
        Component: lazy(() => import('../TradingPlaybookPage')),
      },
      {
        key: 'grid',
        path: '/grid',
        label: '网格与解套',
        hint: '网格策略与持仓解套',
        Component: lazy(() => import('../GridStrategyPage').then((module) => ({
          default: module.GridStrategyPage,
        }))),
      },
      {
        key: 'trading-platform',
        path: '/trading-platform',
        label: '交易平台',
        hint: '多用户策略执行、券商账户与订单台账',
        Component: lazy(() =>
          import('../TradingPlatformPage').then((module) => ({
            default: () => <module.default embedded />,
          }))
        ),
      },
    ],
  },
  {
    domain: '监控预警',
    items: [
      {
        key: 'alerts',
        path: '/alerts',
        label: '告警',
        hint: '价格与指标告警规则',
        Component: lazy(() => import('../AlertsPage')),
      },
    ],
  },
  {
    domain: '复盘研究',
    items: [
      {
        key: 'backtest',
        path: '/backtest',
        label: '回测',
        hint: '策略历史回测与实验',
        Component: lazy(() => import('../BacktestPage')),
      },
      {
        key: 'workflows',
        path: '/workflows',
        label: '深度工作流',
        hint: '多智能体分析流水线',
        Component: lazy(() => import('../AgentWorkflowsPage').then((module) => ({
          default: module.AgentWorkflowsPage,
        }))),
      },
    ],
  },
];

export const ALL_TOOLS = TOOL_GROUPS.flatMap((group) => group.items);
