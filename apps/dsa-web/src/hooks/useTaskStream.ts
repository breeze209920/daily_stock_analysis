import { useEffect, useRef, useCallback, useState, type MutableRefObject } from 'react';
import { analysisApi } from '../api/analysis';
import { toCamelCase } from '../api/utils';
import type { TaskInfo } from '../types/analysis';
import type { RunFlowEvent } from '../types/runFlow';
import { fetchEventSource } from '@microsoft/fetch-event-source';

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

let sharedAbortController: AbortController | null = null;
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
  if (sharedAbortController) {
    sharedAbortController.abort();
    sharedAbortController = null;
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
  if (sharedAbortController || subscribers.size === 0 || sharedAuthRejected) {
    return;
  }

  const url = analysisApi.getTaskStreamUrl();
  sharedAbortController = new AbortController();

  void fetchEventSource(url, {
    method: 'GET',
    headers: {
      Accept: 'text/event-stream',
    },
    signal: sharedAbortController.signal,
    openWhenHidden: true,
    async onopen(response) {
      if (response.ok && response.headers.get('content-type')?.includes('text/event-stream')) {
        // Success
      } else if (response.status === 401 || response.status === 403) {
        if (sharedAbortController) {
          sharedAbortController.abort();
          sharedAbortController = null;
        }
        notifyAuthRequired();
        throw new Error('Auth required');
      } else {
        throw new Error(`Connection failed: ${response.status}`);
      }
    },
    onmessage(msg) {
      if (msg.event === 'connected') {
        sharedReconnectAttempts = 0;
        notifyConnectionState(true);
        forEachSubscriber((callbacks) => callbacks.onConnected?.());
      } else if (msg.event === 'auth_required') {
        if (sharedAbortController) {
          sharedAbortController.abort();
          sharedAbortController = null;
        }
        notifyAuthRequired();
      } else if (msg.event === 'task_created') {
        const payload = parseEventData(msg.data);
        if (payload) forEachSubscriber((callbacks) => callbacks.onTaskCreated?.(payload.task));
      } else if (msg.event === 'task_started') {
        const payload = parseEventData(msg.data);
        if (payload) forEachSubscriber((callbacks) => callbacks.onTaskStarted?.(payload.task));
      } else if (msg.event === 'task_progress') {
        const payload = parseEventData(msg.data);
        if (payload) {
          forEachSubscriber((callbacks) => {
            callbacks.onTaskProgress?.(payload.task);
            if (payload.flowEvent) callbacks.onTaskFlowEvent?.(payload.task, payload.flowEvent);
          });
        }
      } else if (msg.event === 'task_completed') {
        const payload = parseEventData(msg.data);
        if (payload) forEachSubscriber((callbacks) => callbacks.onTaskCompleted?.(payload.task));
      } else if (msg.event === 'task_failed') {
        const payload = parseEventData(msg.data);
        if (payload) forEachSubscriber((callbacks) => callbacks.onTaskFailed?.(payload.task));
      }
    },
    onclose() {
      notifyConnectionState(false);
      if (sharedAbortController) {
        sharedAbortController.abort();
        sharedAbortController = null;
      }
      scheduleSharedReconnect();
    },
    onerror(error) {
      notifyConnectionState(false);
      forEachSubscriber((callbacks) => callbacks.onError?.(error as Event));
      if (sharedAbortController) {
        sharedAbortController.abort();
        sharedAbortController = null;
      }
      scheduleSharedReconnect();
      throw error;
    }
  }).catch(() => {});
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
