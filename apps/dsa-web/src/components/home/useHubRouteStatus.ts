import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import apiClient from '../../api';
import { useOptionalReasoningHub } from '../../contexts/ReasoningHubContext';
import {
  HUB_ROUTES,
  type HubRouteStatus,
  summarizeHubRoutes,
  type HubRouteSummary,
} from './hubRoutes';

/**
 * 路由中枢连通性聚合。
 *
 * 一批 `Promise.allSettled` 探测 `HUB_ROUTES[*].probe` 的轻量 GET，把结果折叠成
 * 每个路由的状态 + 中枢汇总。设计要点：
 * - **静默**：`silent: true` 不弹全局断网提示；探测失败只影响中枢节点颜色，不阻塞首页。
 * - **短超时**：单请求 3.5s，超时归入 offline，不因为一个慢接口拖住整批。
 * - **不放大**：不走业务 API 的封装（那些会带分页 / 重计算），直接用只读 GET。
 * - **不并发叠加**：`runningRef` 防重入，卸载 / 隐藏标签页不产生 setState。
 * - **静态部署降级**：`VITE_STATIC_DATA=1` 时无后端，全部保持「已登记 / 待探测」。
 * - **手动刷新登记中枢流水**：刷新后 `pushEvent`，工作台能看到这次动作。
 */

/** 单请求超时：比全局 30s 短得多，中枢是装饰 + 诊断，不该拖慢首页。 */
const PROBE_TIMEOUT_MS = 3_500;
/** 可见时轮询间隔；比行情 60s 略长，避免每轮都打满全部端点。 */
const PROBE_INTERVAL_MS = 90_000;

export interface HubRouteStatusValue {
  /** key → 状态；未参与的路由也有值（unknown / registered）。 */
  statuses: Readonly<Record<string, HubRouteStatus>>;
  /** key → 最近一次探测耗时（ms），无结果时为 null。 */
  latencyMs: Readonly<Record<string, number | null>>;
  /** 中枢汇总（在线数 / 探测数 / 在线率）。 */
  summary: HubRouteSummary;
  /** 最近一次探测完成时间；null = 尚未跑过。 */
  checkedAt: number | null;
  loading: boolean;
  /** 手动重新探测（工作台「重新探测」按钮 / 画布刷新入口）。 */
  refresh: () => void;
  /** 是否处于静态部署（无后端，探测被禁用）。 */
  staticMode: boolean;
}

interface ProbeResult {
  key: string;
  status: HubRouteStatus;
  latencyMs: number | null;
}

function classifyError(error: unknown): HubRouteStatus {
  const status = (error as { response?: { status?: number } })?.response?.status;
  if (status === 401 || status === 403) return 'auth';
  if (typeof status === 'number' && status >= 400) return 'degraded';
  return 'offline';
}

async function probeOne(key: string, path: string): Promise<ProbeResult> {
  const started = Date.now();
  try {
    await apiClient.get(path, { silent: true, timeout: PROBE_TIMEOUT_MS });
    return { key, status: 'ok', latencyMs: Date.now() - started };
  } catch (error) {
    return { key, status: classifyError(error), latencyMs: Date.now() - started };
  }
}

function initialStatuses(): Record<string, HubRouteStatus> {
  const result: Record<string, HubRouteStatus> = {};
  for (const route of HUB_ROUTES) {
    result[route.key] = route.probe ? 'unknown' : 'registered';
  }
  return result;
}

export function useHubRouteStatus(enabled = true): HubRouteStatusValue {
  const hub = useOptionalReasoningHub();
  const staticMode = import.meta.env.VITE_STATIC_DATA === '1';
  const canProbe = enabled && !staticMode;

  const [statuses, setStatuses] = useState<Record<string, HubRouteStatus>>(initialStatuses);
  const [latencyMs, setLatencyMs] = useState<Record<string, number | null>>({});
  const [checkedAt, setCheckedAt] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);

  const aliveRef = useRef(true);
  const runningRef = useRef(false);
  const lastRunRef = useRef(0);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const run = useCallback(async () => {
    if (!canProbe || runningRef.current || !aliveRef.current) return;
    runningRef.current = true;
    lastRunRef.current = Date.now();
    setLoading(true);
    try {
      const targets = HUB_ROUTES.filter((route) => route.probe !== null);
      const settled = await Promise.allSettled(
        targets.map((route) => probeOne(route.key, route.probe as string)),
      );
      if (!aliveRef.current) return;
      const nextStatuses = initialStatuses();
      const nextLatency: Record<string, number | null> = {};
      settled.forEach((item, index) => {
        const key = targets[index].key;
        if (item.status === 'fulfilled') {
          nextStatuses[key] = item.value.status;
          nextLatency[key] = item.value.latencyMs;
        } else {
          // probeOne 内部已 catch，这里只作为兜底，绝不把异常抛给 React
          nextStatuses[key] = 'offline';
          nextLatency[key] = null;
        }
      });
      setStatuses(nextStatuses);
      setLatencyMs(nextLatency);
      setCheckedAt(Date.now());
    } finally {
      runningRef.current = false;
      if (aliveRef.current) setLoading(false);
    }
  }, [canProbe]);

  const refresh = useCallback(() => {
    hub?.pushEvent('路由中枢 · 重新探测', `检查 ${HUB_ROUTES.length} 个路由接口连通性`);
    void run();
  }, [hub, run]);

  useEffect(() => {
    if (!canProbe) return undefined;
    void run();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void run();
    }, PROBE_INTERVAL_MS);
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return;
      // 后台停留超过一个轮询周期才补探，避免频繁切标签页打满请求
      if (Date.now() - lastRunRef.current >= PROBE_INTERVAL_MS) void run();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [canProbe, run]);

  const summary = useMemo(() => summarizeHubRoutes(statuses), [statuses]);

  return {
    statuses,
    latencyMs,
    summary,
    checkedAt,
    loading,
    refresh,
    staticMode,
  };
}
