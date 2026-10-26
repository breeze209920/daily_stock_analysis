import type React from 'react';
import { lazy } from 'react';

export type ToolItem = {
  key: string;
  path: string;
  label: string;
  hint: string;
  Component: React.LazyExoticComponent<React.ComponentType>;
};

export type ToolGroup = {
  group: '研究决策' | '盘中工具' | '系统';
  items: ToolItem[];
};

/**
 * URL-stable low-frequency tools. Standalone page routes remain available for
 * bookmarks and direct links; this registry only controls the embedded console.
 */
export const TOOL_GROUPS: readonly ToolGroup[] = [
  {
    group: '研究决策',
    items: [
      {
        key: 'playbook',
        path: '/playbook',
        label: '操盘手册',
        hint: '盘前作战指引与打法清单',
        Component: lazy(() => import('../TradingPlaybookPage')),
      },
      {
        key: 'decision-signals',
        path: '/decision-signals',
        label: '决策 / 信号',
        hint: '决策信号与胜率跟踪',
        Component: lazy(() => import('../DecisionSignalsPage')),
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
      {
        key: 'backtest',
        path: '/backtest',
        label: '回测',
        hint: '策略历史回测与实验',
        Component: lazy(() => import('../BacktestPage')),
      },
    ],
  },
  {
    group: '盘中工具',
    items: [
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
        key: 'shadow-trading',
        path: '/shadow-trading',
        label: '暗盘交易',
        hint: '盘后与暗盘异动跟踪',
        Component: lazy(() => import('../ShadowTradingPage')),
      },
      {
        key: 'ipo',
        path: '/ipo',
        label: '新股识别',
        hint: '新股上市窗口与复核',
        Component: lazy(() => import('../NewStockPage')),
      },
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
    group: '系统',
    items: [
      {
        key: 'usage',
        path: '/usage',
        label: '用量',
        hint: '模型与接口用量统计',
        Component: lazy(() => import('../TokenUsagePage')),
      },
      {
        key: 'server-files',
        path: '/server-files',
        label: '服务器目录',
        hint: '线上文件与日志查看',
        Component: lazy(() => import('../ServerFilesPage').then((module) => ({
          default: module.ServerFilesPage,
        }))),
      },
    ],
  },
];

export const ALL_TOOLS = TOOL_GROUPS.flatMap((group) => group.items);
