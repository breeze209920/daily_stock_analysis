import type React from 'react';
import { lazy } from 'react';

export type ToolItem = {
  key: string;
  path: string;
  label: string;
  hint: string;
  /** 内嵌组件统一接收 `embedded`：为 true 时不渲染 AppPage / PageHeader / min-h-screen / 自身滚动容器 */
  Component: React.LazyExoticComponent<React.ComponentType<{ embedded?: boolean }>>;
};

/** 与 `app/navigation.ts` 的域划分保持一致，只保留承载内嵌控制台的低频工具域。 */
export type ToolDomain = '行情分析' | '持仓与交易' | '监控预警' | '复盘研究' | '系统运维';

export type ToolGroup = {
  domain: ToolDomain;
  items: ToolItem[];
};

/**
 * URL 稳定的低频工具清单。独立页面路由始终可用（书签 / 深链），
 * 这里负责「工具」页内嵌控制台的分组与排序。
 *
 * 分散在各业务域的低频模块统一收敛到这里，侧边栏只保留一个「工具」入口。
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
      {
        key: 'ipo',
        path: '/ipo',
        label: '新股识别',
        hint: '新股开板与打新机会识别',
        Component: lazy(() => import('../NewStockPage')),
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
      {
        key: 'robot-dashboard',
        path: '/robot-dashboard',
        label: '机器人看板',
        hint: '自动化任务与机器人运行状态',
        Component: lazy(() => import('../RobotDashboardPage').then((module) => ({
          default: module.RobotDashboardPage,
        }))),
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
        key: 'global-strategy',
        path: '/global-strategy',
        label: '全局策略',
        hint: '选股 / 盯盘 / 止盈止损闭环',
        Component: lazy(() => import('../GlobalStrategyPage')),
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
        key: 'usage',
        path: '/usage',
        label: '用量',
        hint: 'Token 用量与成本监控',
        Component: lazy(() => import('../TokenUsagePage')),
      },
      {
        key: 'notepad',
        path: '/notepad',
        label: '记事本',
        hint: '随账号同步的纯文字笔记',
        Component: lazy(() => import('../NotepadPage')),
      },
    ],
  },
  {
    domain: '系统运维',
    items: [
      {
        key: 'server-files',
        path: '/server-files',
        label: '服务器目录',
        hint: '服务器目录浏览与文件操作',
        Component: lazy(() => import('../ServerFilesPage').then((module) => ({
          default: module.ServerFilesPage,
        }))),
      },
    ],
  },
];

export const ALL_TOOLS = TOOL_GROUPS.flatMap((group) => group.items);
