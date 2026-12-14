/**
 * 路由中枢注册表（AGENT SKILLS · 实时推理中枢）
 *
 * 定位：把「一人一桌一电脑」大屏里的中枢，从 9 个写死的 Agent 演示节点，
 * 升级为本系统**前端路由 ↔ 主接口端点 ↔ 业务域**的单一真源。
 *
 * 设计约束：
 * - 本文件是纯数据 + 纯函数，不引入 React / axios / DOM，canvas 绘制、DOM 工作台、
 *   单测三方共用同一份定义，避免「画布显示一套、工作台显示另一套」。
 * - `path` 必须与 `app/navigation.ts` / `pages/tools/toolRegistry.tsx` / `App.tsx`
 *   的真实路由一致；`endpoint` 必须是后端实际注册的 `/api/v1/...` 路径。
 * - `probe` 是该路由**轻量 GET 探测路径**：主接口是 POST / 需要参数 / 较重时，
 *   换用同模块的只读轻量 GET；没有合适 GET 时为 null，状态显示「已登记」而非假装在线。
 * - 状态探测由 `useHubRouteStatus.ts` 负责；本文件不触网。
 */

/** 业务域：与 app/navigation.ts 的 4 域 + 工具域划分对齐。 */
export type HubRouteGroup = 'market' | 'trading' | 'monitor' | 'research' | 'system';

/**
 * 单个路由接口的连通状态。
 * - `unknown`：尚未探测（首屏 / 静态部署 / 探测被禁用）
 * - `ok`：探测返回 2xx
 * - `degraded`：探测返回 4xx / 5xx（接口在，但当前不可用或未授权）
 * - `auth`：401 / 403（需登录，不算系统故障）
 * - `offline`：网络层失败 / 超时（后端不可达）
 * - `registered`：该路由没有轻量 GET 探测，只登记不探测
 */
export type HubRouteStatus =
  | 'unknown' | 'ok' | 'degraded' | 'auth' | 'offline' | 'registered';

export interface HubRouteGroupMeta {
  key: HubRouteGroup;
  label: string;
  short: string;
}

export const HUB_ROUTE_GROUPS: readonly HubRouteGroupMeta[] = [
  { key: 'market', label: '行情分析', short: '行情' },
  { key: 'trading', label: '持仓交易', short: '交易' },
  { key: 'monitor', label: '监控预警', short: '监控' },
  { key: 'research', label: '复盘研究', short: '复盘' },
  { key: 'system', label: '系统运维', short: '系统' },
] as const;

export interface HubRoute {
  /** 稳定键，与 app/navigation.ts / toolRegistry 的 key 对齐。 */
  key: string;
  /** 画布节点短名（≤4 字，缩小后仍可读）。 */
  label: string;
  /** 前端路由 path（点击节点跳转目标）。 */
  path: string;
  group: HubRouteGroup;
  /** 该路由的主接口端点，工作台展示用；不参与探测。 */
  endpoint: string;
  /** 轻量 GET 探测路径；null = 只登记不探测。 */
  probe: string | null;
  /** 一句话职责说明（工作台明细）。 */
  hint: string;
}

/**
 * 系统全部业务路由（不含开发预览页 / 重定向别名 / 404）。
 * 顺序按「业务域 → 使用频次」排列，画布矩阵直接按此顺序铺节点。
 */
export const HUB_ROUTES: readonly HubRoute[] = [
  // ── 行情分析 ────────────────────────────────────────────────────────────
  {
    key: 'home', label: '总览', path: '/', group: 'market',
    endpoint: '/api/v1/dashboard/capabilities',
    probe: '/api/v1/dashboard/capabilities',
    hint: '首页大屏 · 模块能力清单',
  },
  {
    key: 'chat', label: '智能问答', path: '/chat', group: 'market',
    endpoint: '/api/v1/agent/chat',
    probe: '/api/v1/agent/skills',
    hint: 'AI 研报问答 · Agent Skills',
  },
  {
    key: 'screening', label: '智能选股', path: '/screening', group: 'market',
    endpoint: '/api/v1/screening/execute',
    // /prompts 会在每次探测时写预设并等待 Mongo 3s 选主，超时会被误判为离线；
    // /health 只读、1s 内返回，Mongo 不可达时快速 503 → 中枢显示「异常」。
    probe: '/api/v1/screening/health',
    hint: '策略选股与任务调度',
  },
  {
    key: 'decision-signals', label: '决策信号', path: '/decision-signals', group: 'market',
    endpoint: '/api/v1/decision-signals',
    probe: '/api/v1/decision-signals/outcomes/stats',
    hint: '买卖信号与胜率跟踪',
  },
  {
    key: 'ipo', label: '新股识别', path: '/ipo', group: 'market',
    endpoint: '/api/v1/new-stocks/list',
    probe: '/api/v1/new-stocks/stats',
    hint: '新股开板与打新机会',
  },
  // ── 持仓交易 ────────────────────────────────────────────────────────────
  {
    key: 'portfolio', label: '持仓台账', path: '/portfolio', group: 'trading',
    endpoint: '/api/v1/portfolio/accounts',
    probe: '/api/v1/portfolio/accounts',
    hint: '账户 / 成交 / 现金流水',
  },
  {
    key: 'sim', label: '模拟交易', path: '/sim', group: 'trading',
    endpoint: '/api/v1/sim/account',
    probe: '/api/v1/sim/account',
    hint: '模拟盘下单与持仓',
  },
  {
    key: 'playbook', label: '操盘手册', path: '/playbook', group: 'trading',
    endpoint: '/api/v1/playbook/today',
    probe: '/api/v1/playbook/today',
    hint: '盘前作战指引与打法',
  },
  // ── 监控预警 ────────────────────────────────────────────────────────────
  {
    key: 'alerts', label: '监控告警', path: '/alerts', group: 'monitor',
    endpoint: '/api/v1/alerts/rules',
    probe: '/api/v1/alerts/rules',
    hint: '价格与指标告警规则',
  },
  {
    key: 'robot-dashboard', label: '机器人', path: '/robot-dashboard', group: 'monitor',
    endpoint: '/api/v1/trading-monitor/snapshot',
    probe: '/api/v1/trading-monitor/snapshot',
    hint: '自动化任务与盯盘评测',
  },
  {
    key: 'workflows', label: 'Agent 链路', path: '/workflows', group: 'monitor',
    endpoint: '/api/v1/monitor-agents/run',
    probe: '/api/v1/monitor-agents/agents',
    hint: '多因子 Agent 推理流水线',
  },
  // ── 复盘研究 ────────────────────────────────────────────────────────────
  {
    key: 'backtest', label: '策略回测', path: '/backtest', group: 'research',
    endpoint: '/api/v1/backtest/submit',
    probe: null,
    hint: '策略历史回测实验（无轻量 GET）',
  },
  {
    key: 'global-strategy', label: '全局策略', path: '/global-strategy', group: 'research',
    endpoint: '/api/v1/global-strategy/cycles',
    probe: '/api/v1/global-strategy/config',
    hint: '选股 → 盯盘 → 止盈止损 → T+1 复盘闭环',
  },
  {
    key: 'usage', label: '用量统计', path: '/usage', group: 'research',
    endpoint: '/api/v1/usage/dashboard',
    probe: '/api/v1/usage/dashboard',
    hint: 'Token 用量与成本监控',
  },
  {
    key: 'notepad', label: '记事本', path: '/notepad', group: 'research',
    endpoint: '/api/v1/notepad',
    probe: '/api/v1/notepad',
    hint: '随账号同步的文字笔记',
  },
  // ── 系统运维 ────────────────────────────────────────────────────────────
  {
    key: 'tools', label: '工具箱', path: '/tools', group: 'system',
    endpoint: '/api/v1/acceptance/status',
    probe: '/api/v1/acceptance/status',
    hint: '低频模块内嵌控制台与验收',
  },
  {
    key: 'settings', label: '系统设置', path: '/settings', group: 'system',
    endpoint: '/api/v1/system/config',
    probe: '/api/v1/system/config/setup/status',
    hint: '配置 / 调度 / 授权管理',
  },
  {
    key: 'server-files', label: '服务器目录', path: '/server-files', group: 'system',
    endpoint: '/api/v1/system/tree',
    probe: null,
    hint: '部署目录浏览（需鉴权，不主动探测）',
  },
] as const;

export const HUB_ROUTE_BY_KEY: Readonly<Record<string, HubRoute>> = Object.freeze(
  Object.fromEntries(HUB_ROUTES.map((route) => [route.key, route])),
);

/** 按业务域分组，保持注册表原始顺序。 */
export function hubRoutesByGroup(group: HubRouteGroup): readonly HubRoute[] {
  return HUB_ROUTES.filter((route) => route.group === group);
}

const STATUS_LABEL: Record<HubRouteStatus, string> = {
  unknown: '待探测',
  ok: '在线',
  degraded: '异常',
  auth: '需登录',
  offline: '离线',
  registered: '已登记',
};

export function hubRouteStatusLabel(status: HubRouteStatus): string {
  return STATUS_LABEL[status];
}

/** 状态是否算「已打通」：只有真实 2xx 才算在线，已登记 / 未探测不计入。 */
export function isHubRouteOnline(status: HubRouteStatus): boolean {
  return status === 'ok';
}

export interface HubRouteSummary {
  total: number;
  probed: number;
  online: number;
  degraded: number;
  offline: number;
  /** 在线率 0~1，仅按参与探测的路由计算；无探测数据时为 0。 */
  ratio: number;
  /** 是否有任一路由已探测（用于区分「还没跑」与「全挂」）。 */
  hasResult: boolean;
}

/**
 * 纯汇总函数：把逐路由状态折叠成中枢核心要显示的数字。
 * `registered` 不参与在线率分母，避免「没探测的路由」被误算成故障。
 */
export function summarizeHubRoutes(
  statuses: Readonly<Record<string, HubRouteStatus>> | null | undefined,
): HubRouteSummary {
  let probed = 0;
  let online = 0;
  let degraded = 0;
  let offline = 0;
  for (const route of HUB_ROUTES) {
    const status = statuses?.[route.key] ?? (route.probe ? 'unknown' : 'registered');
    if (status === 'registered') continue;
    probed += 1;
    if (status === 'ok') online += 1;
    else if (status === 'degraded' || status === 'auth') degraded += 1;
    else if (status === 'offline') offline += 1;
  }
  return {
    total: HUB_ROUTES.length,
    probed,
    online,
    degraded,
    offline,
    ratio: probed > 0 ? online / probed : 0,
    hasResult: online + degraded + offline > 0,
  };
}

/**
 * 端点短名：去掉 `/api/v1/` 前缀后展示剩余路径，便于画布节点一眼对上接口。
 * 保留层级（如 dashboard/capabilities），但不再出现无意义的 `v1/notepad`。
 */
export function endpointTail(endpoint: string): string {
  const tail = endpoint.replace(/^\/api\/v1\//, '');
  return tail.length > 24 ? `${tail.slice(0, 23)}…` : tail;
}
