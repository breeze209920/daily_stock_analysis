import { useCallback, useEffect, useRef, useState } from 'react';

import {
  monitorAgentsApi,
  type MonitorAgentCatalog,
  type MonitorAgentDebug,
  type MonitorAgentRun,
} from '../api/monitorAgents';

/** 与后端 service 层 45s 缓存错开：页面可见时每 60s 取一次最新链路结果。 */
const REFRESH_MS = 60_000;

export interface UseMonitorAgentsResult {
  /** 10 个单元的清单与启停状态（含总开关）。 */
  catalog: MonitorAgentCatalog | null;
  /** 完整链路运行结果；接口不可用时为 null，大屏自动回落到演示序列。 */
  run: MonitorAgentRun | null;
  /** 单 Agent 调试结果（含上游执行轨迹）。 */
  debug: MonitorAgentDebug | null;
  /** 首屏加载中。 */
  loading: boolean;
  /** 单 Agent 调试请求中。 */
  debugLoading: boolean;
  /** 最近一次失败原因；成功后自动清空。 */
  error: string | null;
  /** 总开关关闭：所有接口按配置返回 404，前端不应再轮询。 */
  disabled: boolean;
  /** 重新拉取链路结果；force=true 时跳过后端缓存。 */
  refresh: (force?: boolean) => Promise<void>;
  /** 独立启停单个单元；切换后立即重跑链路。 */
  toggleAgent: (key: string, enabled: boolean) => Promise<void>;
  /** 独立运行单个单元（自动带上游依赖）。 */
  debugAgent: (key: string) => Promise<void>;
  clearDebug: () => void;
}

function messageOf(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === 'string') return error;
  return '请求失败';
}

/**
 * 盯盘大屏的 Agent 数据源。
 *
 * 约定：
 * - 组件只消费后端 `MonitorAgentRun` 契约，不在前端重算指标；
 * - 总开关关闭（404）时停止轮询并暴露 `disabled`，避免持续打无效请求；
 * - 页面不可见时跳过轮询，切回可见后由 RPM 计时器自然补齐。
 */
export function useMonitorAgents(code: string): UseMonitorAgentsResult {
  const [catalog, setCatalog] = useState<MonitorAgentCatalog | null>(null);
  const [run, setRun] = useState<MonitorAgentRun | null>(null);
  const [debug, setDebug] = useState<MonitorAgentDebug | null>(null);
  const [loading, setLoading] = useState(true);
  const [debugLoading, setDebugLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [disabled, setDisabled] = useState(false);

  /** 组件卸载后丢弃回包，避免 React 警告与无意义的 setState。 */
  const aliveRef = useRef(true);
  /** 防止轮询与手动刷新并发覆盖。 */
  const inFlightRef = useRef(false);
  const disabledRef = useRef(false);

  const loadCatalog = useCallback(async () => {
    try {
      const next = await monitorAgentsApi.getAgents();
      if (!aliveRef.current) return;
      setCatalog(next);
      disabledRef.current = !next.masterEnabled;
      setDisabled(!next.masterEnabled);
      setError(null);
    } catch (cause) {
      if (!aliveRef.current) return;
      setError(messageOf(cause));
    }
  }, []);

  const refresh = useCallback(async (force = false) => {
    if (disabledRef.current || inFlightRef.current) return;
    inFlightRef.current = true;
    try {
      const next = await monitorAgentsApi.run(code, force);
      if (!aliveRef.current) return;
      setRun(next);
      setError(null);
    } catch (cause) {
      if (!aliveRef.current) return;
      setError(messageOf(cause));
    } finally {
      inFlightRef.current = false;
    }
  }, [code]);

  useEffect(() => {
    aliveRef.current = true;
    void (async () => {
      await loadCatalog();
      // 总开关关闭时不再请求链路接口
      if (!disabledRef.current) await refresh(false);
      if (aliveRef.current) setLoading(false);
    })();

    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible' || disabledRef.current) return;
      void refresh();
    }, REFRESH_MS);

    return () => {
      aliveRef.current = false;
      window.clearInterval(timer);
    };
  }, [code, loadCatalog, refresh]);

  const toggleAgent = useCallback(async (key: string, enabled: boolean) => {
    try {
      const state = await monitorAgentsApi.toggle(key, enabled);
      if (!aliveRef.current) return;
      setCatalog((prev) => (prev ? {
        ...prev,
        agents: prev.agents.map((agent) => (
          agent.key === state.key ? { ...agent, enabled: state.enabled } : agent
        )),
      } : prev));
      setError(null);
      // 后端在启停变化时已失效缓存，这里强刷即可拿到新结果。
      // 若此刻正好有一次轮询在途，先等它落定，否则 refresh 会因 inFlight 被直接跳过，
      // 导致按钮显示「已停用」而折叠头仍是旧的 10/10 计数。
      for (let i = 0; i < 20 && inFlightRef.current; i += 1) {
        await new Promise((resolve) => { window.setTimeout(resolve, 50); });
      }
      await refresh(true);
    } catch (cause) {
      if (!aliveRef.current) return;
      setError(messageOf(cause));
    }
  }, [refresh]);

  const debugAgent = useCallback(async (key: string) => {
    setDebugLoading(true);
    try {
      const next = await monitorAgentsApi.runSingle(key, code, true);
      if (!aliveRef.current) return;
      setDebug(next);
      setError(null);
    } catch (cause) {
      if (!aliveRef.current) return;
      setError(messageOf(cause));
    } finally {
      if (aliveRef.current) setDebugLoading(false);
    }
  }, [code]);

  const clearDebug = useCallback(() => setDebug(null), []);

  return {
    catalog,
    run,
    debug,
    loading,
    debugLoading,
    error,
    disabled,
    refresh,
    toggleAgent,
    debugAgent,
    clearDebug,
  };
}
