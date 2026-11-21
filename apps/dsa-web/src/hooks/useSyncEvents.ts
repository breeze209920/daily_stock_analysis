import { useEffect, useRef } from 'react';
import { useOptionalAuth } from '../contexts/AuthContext';

const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 15_000;

export type SyncDomain = 'watchlist' | 'favorites' | 'settings' | 'activity';

export interface SyncEventPayload {
  domain: SyncDomain;
  version: string;
  source: string;
  ts: number;
}

/**
 * SSE 实时同步事件客户端。
 *
 * 登录后建立长连接，接收服务端推送的各数据域变更事件。
 * 收到事件后，调用 onChange 回调，由上层决定拉取哪个域的最新数据。
 * 连接断开后自动指数退避重连。
 */
export function useSyncEvents(onChange: (domain: SyncDomain) => void): void {
  const auth = useOptionalAuth();
  const isAuthed = Boolean(auth?.platformUser);
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const reconnectDelayRef = useRef(RECONNECT_BASE_MS);

  useEffect(() => {
    if (!isAuthed) return;

    let es: EventSource | null = null;
    let closed = false;

    const connect = () => {
      if (closed) return;
      es = new EventSource('/api/v1/platform/events', { withCredentials: true });

      es.addEventListener('sync', (e: MessageEvent) => {
        try {
          const payload = JSON.parse(e.data) as SyncEventPayload;
          reconnectDelayRef.current = RECONNECT_BASE_MS;
          onChangeRef.current(payload.domain);
        } catch {
          /* ignore malformed */
        }
      });

      es.onerror = () => {
        es?.close();
        es = null;
        if (closed) return;
        // 指数退避重连
        const delay = Math.min(reconnectDelayRef.current, RECONNECT_MAX_MS);
        reconnectDelayRef.current = Math.min(reconnectDelayRef.current * 2, RECONNECT_MAX_MS);
        setTimeout(connect, delay);
      };
    };

    connect();

    return () => {
      closed = true;
      es?.close();
      es = null;
    };
  }, [isAuthed]);
}
