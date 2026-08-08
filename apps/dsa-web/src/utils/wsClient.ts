type MessageHandler = (data: any) => void;

// 服务端在会话无效/未登录时关闭的码（4001 为旧约定，4401 为现行约定）
const AUTH_REJECT_CODES = [4001, 4401];
const MAX_RECONNECT_ATTEMPTS = 5;
const BASE_RECONNECT_DELAY_MS = 5000;
const MAX_RECONNECT_DELAY_MS = 30000;
// 移动弱网下 WebSocket 可能长期卡在 connecting：超过此时长强制断开，进入重连调度
const CONNECT_TIMEOUT_MS = 15000;
// 重试次数耗尽后的低频探测间隔（应对服务端短暂重启/网络恢复场景）
const SLOW_PROBE_DELAY_MS = 60000;

class WSClient {
  private ws: WebSocket | null = null;
  private url: string;
  private reconnectTimer: number | null = null;
  private connectTimeout: number | null = null;
  private handlers: Set<MessageHandler> = new Set();
  private isConnecting = false;
  private authRejected = false;
  private reconnectAttempts = 0;

  constructor() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = import.meta.env.DEV ? '127.0.0.1:8000' : window.location.host;
    this.url = `${protocol}//${host}/ws`;
    this.bindNetworkRestore();
  }

  /** 断网恢复（online 事件）时立即解除停滞状态并重连，提升移动端弱网体验 */
  private bindNetworkRestore() {
    const handleOnline = () => {
      this.reconnectAttempts = 0;
      if (this.reconnectTimer) {
        window.clearTimeout(this.reconnectTimer);
        this.reconnectTimer = null;
      }
      this.connect();
    };
    window.addEventListener('online', handleOnline);
  }

  private clearConnectTimeout() {
    if (this.connectTimeout !== null) {
      window.clearTimeout(this.connectTimeout);
      this.connectTimeout = null;
    }
  }

  /** 登录成功后调用，解除认证拒绝状态并恢复连接 */
  resetAuthRejected() {
    this.authRejected = false;
    this.reconnectAttempts = 0;
    this.connect();
  }

  connect() {
    if (this.authRejected) return;
    if (this.ws?.readyState === WebSocket.OPEN || this.isConnecting) return;

    this.isConnecting = true;
    try {
      this.ws = new WebSocket(this.url);

      // 连接建立超时保护：长时间停留在 CONNECTING（弱网/代理黑洞）时强制重连。
      // isConnecting 仅在 open/close/error 触发后复位，未建立即视为卡死。
      this.connectTimeout = window.setTimeout(() => {
        if (this.isConnecting && this.ws) {
          try {
            this.ws.close();
          } catch {
            // 忽略关闭异常
          }
          this.isConnecting = false;
          this.ws = null;
          this.scheduleReconnect();
        }
      }, CONNECT_TIMEOUT_MS);

      this.ws.onopen = () => {
        this.isConnecting = false;
        this.reconnectAttempts = 0;
        this.clearConnectTimeout();
        if (this.reconnectTimer) {
          window.clearTimeout(this.reconnectTimer);
          this.reconnectTimer = null;
        }
      };

      this.ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          this.handlers.forEach(h => h(data));
        } catch (e) {
          console.error('Failed to parse WS message', e);
        }
      };

      this.ws.onclose = (event) => {
        this.isConnecting = false;
        this.ws = null;
        this.clearConnectTimeout();
        const code = event?.code ?? 1000;
        if (AUTH_REJECT_CODES.includes(code)) {
          // 会话无效/未登录：停止重连，避免持续刷连接与服务器日志
          this.authRejected = true;
          return;
        }
        this.scheduleReconnect();
      };

      this.ws.onerror = () => {
        this.isConnecting = false;
      };
    } catch {
      this.isConnecting = false;
      this.clearConnectTimeout();
      this.scheduleReconnect();
    }
  }

  private scheduleReconnect() {
    if (this.reconnectTimer || this.authRejected) return;
    if (this.reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
      // 快速重连耗尽：降频为低频探测，避免永久静默（服务端重启后仍能恢复）
      this.reconnectTimer = window.setTimeout(() => {
        this.reconnectTimer = null;
        this.connect();
      }, SLOW_PROBE_DELAY_MS);
      return;
    }
    const delay = Math.min(
      BASE_RECONNECT_DELAY_MS * 2 ** this.reconnectAttempts,
      MAX_RECONNECT_DELAY_MS,
    );
    this.reconnectAttempts += 1;
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  send(message: any) {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(message));
    } else {
      this.connect();
      // Simple retry after connect
      setTimeout(() => {
        if (this.ws?.readyState === WebSocket.OPEN) {
          this.ws.send(JSON.stringify(message));
        }
      }, 1000);
    }
  }

  subscribe(handler: MessageHandler) {
    this.handlers.add(handler);
    this.connect();
    return () => {
      this.handlers.delete(handler);
    };
  }
}

export const wsClient = new WSClient();
