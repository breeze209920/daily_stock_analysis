import { useEffect, useRef, useCallback, useState, type MutableRefObject } from 'react';
import { analysisApi } from '../api/analysis';
import { toCamelCase } from '../api/utils';
import type { TaskInfo } from '../types/analysis';
import type { RunFlowEvent } from '../types/runFlow';

/**
 * SSE event types.
 */
export type SSEEventType =
  | 'connected'
  | 'task_created'
  | 'task_started'
  | 'task_progress'
  | 'task_completed'
  | 'task_failed'
  | 'heartbeat';

/**
 * SSE event payload.
 */
export interface SSEEvent {
  type: SSEEventType;
  task?: TaskInfo;
  flowEvent?: RunFlowEvent;
  timestamp?: string;
}

/**
 * SSE hook options.
 */
export interface UseTaskStreamOptions {
  /** Task created callback */
  onTaskCreated?: (task: TaskInfo) => void;
  /** Task started callback */
  onTaskStarted?: (task: TaskInfo) => void;
  /** Task completed callback */
  onTaskCompleted?: (task: TaskInfo) => void;
  /** Task progress callback */
  onTaskProgress?: (task: TaskInfo) => void;
  /** Task failed callback */
  onTaskFailed?: (task: TaskInfo) => void;
  /** Incremental run-flow event callback carried by task_progress */
  onTaskFlowEvent?: (task: TaskInfo, event: RunFlowEvent) => void;
  /** Connected callback */
  onConnected?: () => void;
  /** Connection error callback */
  onError?: (error: Event) => void;
  /** 认证被拒回调（未登录/会话过期），触发后停止自动重连并引导登录 */
  onAuthRequired?: () => void;
  /** Whether to reconnect automatically */
  autoReconnect?: boolean;
  /** Reconnect delay in milliseconds */
  reconnectDelay?: number;
  /** Whether the hook is enabled */
  enabled?: boolean;
}

/**
 * SSE hook result.
 */
export interface UseTaskStreamResult {
  /** Whether the stream is connected */
  isConnected: boolean;
  /** Reconnect manually */
  reconnect: () => void;
  /** Disconnect manually */
  disconnect: () => void;
}

type TaskStreamCallbacks = Pick<
  UseTaskStreamOptions,
  | 'onTaskCreated'
  | 'onTaskStarted'
  | 'onTaskCompleted'
  | 'onTaskProgress'
  | 'onTaskFailed'
  | 'onTaskFlowEvent'
  | 'onConnected'
  | 'onError'
  | 'onAuthRequired'
>;

type ParsedTaskStreamPayload = {
  task: TaskInfo;
  flowEvent?: RunFlowEvent;
};

type TaskStreamSubscriber = {
  callbacksRef: MutableRefObject<TaskStreamCallbacks>;
  setIsConnected: (value: boolean) => void;
  autoReconnect: boolean;
  reconnectDelay: number;
};

let sharedEventSource: EventSource | null = null;
let sharedReconnectTimeout: ReturnType<typeof setTimeout> | null = null;
let sharedConnected = false;
let sharedAuthRejected = false;
let sharedReconnectAttempts = 0;
let nextSubscriberId = 1;
const subscribers = new Map<number, TaskStreamSubscriber>();

// 网络故障退避策略（与 wsClient 对齐）：
// 快速重连耗尽后降频为低频探测，避免弱网/服务端重启期间持续刷连接。
const MAX_RECONNECT_ATTEMPTS = 5;
const MAX_RECONNECT_DELAY_MS = 30_000;
const SLOW_PROBE_DELAY_MS = 60_000;
// 探测超时：5s 内无响应视为网络故障，按退避策略重连。
const PROBE_TIMEOUT_MS = 5_000;

// Convert snake_case payloads into camelCase TaskInfo objects.
const toTaskInfo = (data: Record<string, unknown>): TaskInfo => {
  const task: TaskInfo = {
    taskId: data.task_id as string,
    stockCode: data.stock_code as string,
    stockName: data.stock_name as string | undefined,
    status: data.status as TaskInfo['status'],
    progress: data.progress as number,
    message: data.message as string | undefined,
    reportType: data.report_type as string,
    createdAt: data.created_at as string,
    startedAt: data.started_at as string | undefined,
    completedAt: data.completed_at as string | undefined,
    error: data.error as string | undefined,
    originalQuery: data.original_query as string | undefined,
    selectionSource: data.selection_source as string | undefined,
    analysisPhase: data.analysis_phase as TaskInfo['analysisPhase'],
    skills: Array.isArray(data.skills) ? data.skills.map(String) : undefined,
  };

  if (typeof data.trace_id === 'string' && data.trace_id.trim()) {
    task.traceId = data.trace_id;
  }

  return task;
};

const parseEventData = (eventData: string): ParsedTaskStreamPayload | null => {
  try {
    const data = JSON.parse(eventData);
    const task = toTaskInfo(data);
    const flowEvent = data.flow_event
      ? toCamelCase<RunFlowEvent>(data.flow_event)
      : undefined;
    return { task, flowEvent };
  } catch (e) {
    console.error('Failed to parse SSE event data:', e);
    return null;
  }
};

const notifyConnectionState = (connected: boolean) => {
  sharedConnected = connected;
  subscribers.forEach((subscriber) => subscriber.setIsConnected(connected));
};

const forEachSubscriber = (notify: (callbacks: TaskStreamCallbacks) => void) => {
  subscribers.forEach((subscriber) => notify(subscriber.callbacksRef.current));
};

const clearSharedReconnect = () => {
  if (sharedReconnectTimeout) {
    clearTimeout(sharedReconnectTimeout);
    sharedReconnectTimeout = null;
  }
};

const closeSharedConnection = () => {
  clearSharedReconnect();
  if (sharedEventSource) {
    sharedEventSource.close();
    sharedEventSource = null;
  }
  notifyConnectionState(false);
};

const scheduleSharedReconnect = () => {
  if (sharedReconnectTimeout || subscribers.size === 0 || sharedAuthRejected) {
    return;
  }
  const reconnectDelays = Array.from(subscribers.values())
    .filter((subscriber) => subscriber.autoReconnect)
    .map((subscriber) => subscriber.reconnectDelay);
  if (reconnectDelays.length === 0) {
    return;
  }
  const preferredDelay = Math.min(...reconnectDelays);
  if (sharedReconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
    // 快速重连耗尽：降频为低频探测，服务端恢复后仍能自动连上
    sharedReconnectTimeout = setTimeout(() => {
      sharedReconnectTimeout = null;
      connectSharedStream();
    }, SLOW_PROBE_DELAY_MS);
    return;
  }
  const delay = Math.min(
    preferredDelay * 2 ** sharedReconnectAttempts,
    MAX_RECONNECT_DELAY_MS,
  );
  sharedReconnectAttempts += 1;
  sharedReconnectTimeout = setTimeout(() => {
    sharedReconnectTimeout = null;
    connectSharedStream();
  }, delay);
};

/**
 * 探测 SSE 端点是否可及及是否因未登录被拒。
 * EventSource 的 onerror 不携带 HTTP 状态码，需要一次轻量 fetch 判断：
 * 401/403 → 会话问题（停止重连）；其余网络错误 → 按退避策略重连。
 */
const probeStreamStatus = async (url: string): Promise<number | null> => {
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), PROBE_TIMEOUT_MS);
  try {
    const res = await fetch(url, {
      credentials: 'include',
      headers: { Accept: 'text/event-stream' },
      signal: controller.signal,
    });
    window.clearTimeout(timeoutId);
    // 立即取消响应体，避免长期占用连接（成功后 body 是常驻 SSE 流）
    try {
      await res.body?.cancel();
    } catch {
      // 忽略取消异常
    }
    return res.status;
  } catch {
    // 网络不可达/超时/被中止：无法判断，视为网络故障
    return null;
  }
};

const notifyAuthRequired = () => {
  clearSharedReconnect();
  sharedAuthRejected = true;
  notifyConnectionState(false);
  forEachSubscriber((callbacks) => callbacks.onAuthRequired?.());
};

/** 登录成功后调用：解除认证拒绝状态并立即恢复 SSE 连接 */
export function resetTaskStreamAuth(): void {
  sharedAuthRejected = false;
  sharedReconnectAttempts = 0;
  clearSharedReconnect();
  if (subscribers.size > 0) {
    connectSharedStream();
  }
}

function connectSharedStream() {
  if (sharedEventSource || subscribers.size === 0 || sharedAuthRejected) {
    return;
  }

  if (typeof window.EventSource !== 'function') {
    notifyConnectionState(false);
    return;
  }

  const url = analysisApi.getTaskStreamUrl();
  const eventSource = new window.EventSource(url, { withCredentials: true });
  sharedEventSource = eventSource;

  eventSource.addEventListener('connected', () => {
    sharedReconnectAttempts = 0;
    notifyConnectionState(true);
    forEachSubscriber((callbacks) => callbacks.onConnected?.());
  });

  // 服务端以 text/event-stream 返回 auth_required（未登录/会话过期）：
  // 停止自动重连并通知订阅方引导登录，避免 EventSource MIME 中止后的重连循环。
  eventSource.addEventListener('auth_required', () => {
    if (sharedEventSource === eventSource) {
      eventSource.close();
      sharedEventSource = null;
    }
    notifyAuthRequired();
  });

  eventSource.addEventListener('task_created', (e) => {
    const payload = parseEventData((e as MessageEvent<string>).data);
    if (payload) {
      forEachSubscriber((callbacks) => callbacks.onTaskCreated?.(payload.task));
    }
  });

  eventSource.addEventListener('task_started', (e) => {
    const payload = parseEventData((e as MessageEvent<string>).data);
    if (payload) {
      forEachSubscriber((callbacks) => callbacks.onTaskStarted?.(payload.task));
    }
  });

  eventSource.addEventListener('task_progress', (e) => {
    const payload = parseEventData((e as MessageEvent<string>).data);
    if (payload) {
      forEachSubscriber((callbacks) => {
        callbacks.onTaskProgress?.(payload.task);
        if (payload.flowEvent) {
          callbacks.onTaskFlowEvent?.(payload.task, payload.flowEvent);
        }
      });
    }
  });

  eventSource.addEventListener('task_completed', (e) => {
    const payload = parseEventData((e as MessageEvent<string>).data);
    if (payload) {
      forEachSubscriber((callbacks) => callbacks.onTaskCompleted?.(payload.task));
    }
  });

  eventSource.addEventListener('task_failed', (e) => {
    const payload = parseEventData((e as MessageEvent<string>).data);
    if (payload) {
      forEachSubscriber((callbacks) => callbacks.onTaskFailed?.(payload.task));
    }
  });

  eventSource.addEventListener('heartbeat', () => {
    // Optional place to record the latest heartbeat timestamp.
  });

  eventSource.onerror = (error) => {
    notifyConnectionState(false);
    forEachSubscriber((callbacks) => callbacks.onError?.(error));
    if (sharedEventSource === eventSource) {
      eventSource.close();
      sharedEventSource = null;
    }
    // 区分「未登录被拒」与「网络故障」：被拒时停止重连并引导登录；
    // 网络故障按指数退避重连，避免弱网下高频请求拖垮页面。
    void probeStreamStatus(url).then((status) => {
      if (status === 401 || status === 403) {
        notifyAuthRequired();
        return;
      }
      scheduleSharedReconnect();
    });
  };
}

const reconnectSharedStream = () => {
  closeSharedConnection();
  connectSharedStream();
};

/**
 * Task-stream SSE hook for realtime task status updates.
 */
export function useTaskStream(options: UseTaskStreamOptions = {}): UseTaskStreamResult {
  const {
    onTaskCreated,
    onTaskStarted,
    onTaskCompleted,
    onTaskProgress,
    onTaskFailed,
    onTaskFlowEvent,
    onConnected,
    onError,
    onAuthRequired,
    autoReconnect = true,
    reconnectDelay = 3000,
    enabled = true,
  } = options;

  const [isConnected, setIsConnected] = useState(false);
  const subscriberIdRef = useRef<number | null>(null);
  const connectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Store callbacks in a ref to avoid reconnecting on every render.
  const callbacksRef = useRef<TaskStreamCallbacks>({
    onTaskCreated,
    onTaskStarted,
    onTaskCompleted,
    onTaskProgress,
    onTaskFailed,
    onTaskFlowEvent,
    onConnected,
    onError,
    onAuthRequired,
  });

  // Keep the latest callbacks available to the active SSE handlers.
  useEffect(() => {
    callbacksRef.current = {
      onTaskCreated,
      onTaskStarted,
      onTaskCompleted,
      onTaskProgress,
      onTaskFailed,
      onTaskFlowEvent,
      onConnected,
      onError,
      onAuthRequired,
    };
  });

  // Disconnect and defer the state update to avoid nested renders.
  const disconnect = useCallback(() => {
    if (connectTimerRef.current) {
      window.clearTimeout(connectTimerRef.current);
      connectTimerRef.current = null;
    }
    if (subscriberIdRef.current !== null) {
      subscribers.delete(subscriberIdRef.current);
      subscriberIdRef.current = null;
    }
    if (subscribers.size === 0) {
      closeSharedConnection();
    }
    queueMicrotask(() => setIsConnected(false));
  }, []);

  // Reconnect
  const reconnect = useCallback(() => {
    if (subscriberIdRef.current === null) {
      const subscriberId = nextSubscriberId++;
      subscriberIdRef.current = subscriberId;
      subscribers.set(subscriberId, {
        callbacksRef,
        setIsConnected,
        autoReconnect,
        reconnectDelay,
      });
    }
    reconnectSharedStream();
  }, [autoReconnect, reconnectDelay]);

  // Connect or disconnect when the hook is enabled or disabled.
  useEffect(() => {
    if (enabled) {
      const subscriberId = nextSubscriberId++;
      subscriberIdRef.current = subscriberId;
      subscribers.set(subscriberId, {
        callbacksRef,
        setIsConnected,
        autoReconnect,
        reconnectDelay,
      });
      setIsConnected(sharedConnected);
      connectTimerRef.current = window.setTimeout(() => {
        connectTimerRef.current = null;
        connectSharedStream();
      }, 0);
      return () => {
        disconnect();
      };
    }

    disconnect();
    return () => {
      disconnect();
    };
  }, [autoReconnect, disconnect, enabled, reconnectDelay]);

  return {
    isConnected,
    reconnect,
    disconnect,
  };
}

export default useTaskStream;
