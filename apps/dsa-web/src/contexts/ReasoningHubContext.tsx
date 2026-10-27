import type React from 'react';
import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react';

import { dashboardApi, type DashboardCapabilities } from '../api/dashboard';
import { weatherApi, type MarketWeather } from '../api/weather';
import { normalizeOhlcBars, type OhlcBar } from '../types/ohlc';
import { wsClient, type WSConnectionStatus } from '../utils/wsClient';

/**
 * 实时推理中枢（全局长连接）。
 *
 * 约定：
 * - 全应用只保留一条 WebSocket（复用 ``wsClient``），这里只做协议握手、状态聚合与数据归一；
 * - 握手：连接建立后发 ``hello``，收到 ``hello_ack`` 才算真正在线；
 * - 数据源：``weather``（后端按订阅周期推送）、``crawler_ohlc``（蜘蛛爬虫 OHLC 产物）；
 * - 所有行情帧统一收敛为 ``OhlcBar``（见 ``types/ohlc.ts``），下游只消费标准字段。
 */

export type HubStatus = 'connecting' | 'handshaking' | 'online' | 'offline';
export type SpiderStage = 'idle' | 'running' | 'ready' | 'error';

export interface HubEvent {
  id: number;
  title: string;
  detail: string;
  at: number;
}

export interface ReasoningHubState {
  status: HubStatus;
  handshakeOk: boolean;
  lastMessageAt: number | null;
  /** 服务端下发的模块开关（天气 / 爬虫 / 周报 / 四价预测）。 */
  capabilities: DashboardCapabilities | null;
  weather: MarketWeather | null;
  weatherAt: number | null;
  spiderStage: SpiderStage;
  crawlerCode: string;
  crawlerOhlc: OhlcBar[];
  events: HubEvent[];
}

export interface ReasoningHubValue extends ReasoningHubState {
  /** 允许各模块把本地结果登记到中枢流水（如手动刷新、订阅动作） */
  pushEvent: (title: string, detail: string) => void;
}

const MAX_EVENTS = 6;

const ReasoningHubContext = createContext<ReasoningHubValue | null>(null);

function statusLabel(status: HubStatus): string {
  if (status === 'online') return '在线';
  if (status === 'handshaking') return '握手中';
  if (status === 'connecting') return '连接中';
  return '离线';
}

export function reasoningHubStatusLabel(status: HubStatus): string {
  return statusLabel(status);
}

export function ReasoningHubProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<ReasoningHubState>({
    status: 'connecting',
    handshakeOk: false,
    lastMessageAt: null,
    capabilities: null,
    weather: null,
    weatherAt: null,
    spiderStage: 'idle',
    crawlerCode: '',
    crawlerOhlc: [],
    events: [],
  });
  const eventSeq = useRef(0);
  const handshakeTimer = useRef<number | null>(null);
  /** 能力清单放 ref：WS 回调闭包只建立一次，必须读到最新开关。 */
  const capsRef = useRef<DashboardCapabilities | null>(null);

  // 能力清单：决定天气订阅 / HTTP 兜底是否启用（停用后不再产生任何天气请求）
  useEffect(() => {
    let disposed = false;
    void dashboardApi.getCapabilities()
      .then((caps) => {
        if (disposed || !caps) return;
        capsRef.current = caps;
        setState((prev) => ({ ...prev, capabilities: caps }));
      })
      .catch(() => {
        // 读不到能力清单时保持默认启用，避免误停业务链路
      });
    return () => {
      disposed = true;
    };
  }, []);

  const pushEvent = useMemo(
    () => (title: string, detail: string) => {
      eventSeq.current += 1;
      const entry: HubEvent = { id: eventSeq.current, title, detail, at: Date.now() };
      setState((prev) => ({
        ...prev,
        lastMessageAt: entry.at,
        events: [entry, ...prev.events].slice(0, MAX_EVENTS),
      }));
    },
    [],
  );

  const clearHandshakeTimer = () => {
    if (handshakeTimer.current !== null) {
      window.clearTimeout(handshakeTimer.current);
      handshakeTimer.current = null;
    }
  };

  // 底层连接状态
  useEffect(() => {
    const off = wsClient.onStatus((status: WSConnectionStatus) => {
      if (status === 'auth_rejected') {
        clearHandshakeTimer();
        setState((prev) => ({ ...prev, status: 'offline', handshakeOk: false }));
        return;
      }
      if (status === 'connecting' || status === 'close') {
        clearHandshakeTimer();
        setState((prev) => ({ ...prev, status: 'connecting', handshakeOk: false }));
        return;
      }
      // open：先标记「握手中」，等 hello_ack
      setState((prev) => ({ ...prev, status: 'handshaking', handshakeOk: false }));
      clearHandshakeTimer();
      handshakeTimer.current = window.setTimeout(() => {
        // 服务端暂未实现 hello_ack 时，不把页面判成离线：降级为「已连接」（HTTP 数据仍可用）
        setState((prev) => (prev.handshakeOk ? prev : { ...prev, status: 'online' }));
      }, 6000);
    });
    return () => {
      off();
      clearHandshakeTimer();
    };
  }, []);

  // 消息与握手
  useEffect(() => {
    const unsubscribe = wsClient.subscribe((raw: any) => {
      if (!raw || typeof raw !== 'object') return;
      const type = String(raw.type ?? '');
      if (type === 'connected') {
        wsClient.send({
          type: 'hello',
          client: 'dsa-web',
          protocol: 1,
          modules: capsRef.current?.weatherEnabled === false
            ? ['dashboard', 'crawler']
            : ['dashboard', 'weather', 'crawler'],
        });
        // 天气停用时不再订阅，服务端也就不会产生推送任务
        if (capsRef.current?.weatherEnabled !== false) {
          wsClient.send({ type: 'weather_subscribe', interval: 60 });
        }
        return;
      }
      if (type === 'weather_disabled') {
        setState((prev) => ({
          ...prev,
          weather: null,
          weatherAt: Date.now(),
          lastMessageAt: Date.now(),
        }));
        return;
      }
      if (type === 'hello_ack') {
        clearHandshakeTimer();
        setState((prev) => ({
          ...prev,
          status: 'online',
          handshakeOk: true,
          lastMessageAt: Date.now(),
        }));
        return;
      }
      if (type === 'weather') {
        const payload = raw.data;
        if (payload && typeof payload === 'object') {
          setState((prev) => ({
            ...prev,
            weather: payload as MarketWeather,
            weatherAt: Date.now(),
            lastMessageAt: Date.now(),
          }));
        }
        return;
      }
      if (type === 'crawler_subscribed') {
        const code = String(raw.code ?? '');
        setState((prev) => ({
          ...prev,
          spiderStage: 'running',
          crawlerCode: code || prev.crawlerCode,
          lastMessageAt: Date.now(),
        }));
        return;
      }
      if (type === 'crawler_ohlc') {
        const bars = normalizeOhlcBars(raw.data?.bars);
        const code = String(raw.code ?? '');
        setState((prev) => ({
          ...prev,
          spiderStage: 'ready',
          crawlerCode: code || prev.crawlerCode,
          crawlerOhlc: bars.length > 0 ? bars : prev.crawlerOhlc,
          lastMessageAt: Date.now(),
        }));
        return;
      }
      if (type === 'crawler_error') {
        setState((prev) => ({
          ...prev,
          spiderStage: 'error',
          lastMessageAt: Date.now(),
        }));
      }
    });
    return unsubscribe;
  }, []);

  const weatherEnabled = state.capabilities?.weatherEnabled ?? true;

  // 天气兜底：WS 推送尚未到达时用 HTTP 快照，保证大屏首屏就有内容
  useEffect(() => {
    if (!weatherEnabled) return undefined;
    let disposed = false;
    const load = async () => {
      try {
        const snapshot = await weatherApi.getCurrentWeather();
        if (disposed || !snapshot) return;
        setState((prev) => (
          prev.weather ? prev : { ...prev, weather: snapshot, weatherAt: Date.now() }
        ));
      } catch {
        // 天气是增强信息，失败静默
      }
    };
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load();
    }, 300_000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [weatherEnabled]);

  const value = useMemo<ReasoningHubValue>(
    () => ({ ...state, pushEvent }),
    [state, pushEvent],
  );

  return (
    <ReasoningHubContext.Provider value={value}>
      {children}
    </ReasoningHubContext.Provider>
  );
}

/** 允许在无 Provider 的场景（独立组件测试、静态页）安全降级。 */
export function useOptionalReasoningHub(): ReasoningHubValue | null {
  return useContext(ReasoningHubContext);
}

export function useReasoningHub(): ReasoningHubValue {
  const value = useContext(ReasoningHubContext);
  if (!value) {
    throw new Error('useReasoningHub must be used within ReasoningHubProvider');
  }
  return value;
}
