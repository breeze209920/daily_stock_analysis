type MessageHandler = (data: any) => void;
export type WSConnectionStatus = 'connecting' | 'open' | 'close' | 'auth_rejected';
type StatusHandler = (status: WSConnectionStatus) => void;

// 服务端在会话无效/未登录时关闭的码（4001 为旧约定，4401 为现行约定）
const AUTH_REJECT_CODES = [4001, 4401];
const MAX_RECONNECT_ATTEMPTS = 5;
const BASE_RECONNECT_DELAY_MS = 5000;
const MAX_RECONNECT_DELAY_MS = 30000;
// 移动弱网下 WebSocket 可能长期卡在 connecting：超过此时长强制断开，进入重连调度
const CONNECT_TIMEOUT_MS = 15000;
// 重试次数耗尽后的低频探测间隔（应对服务端短暂重启/网络恢复场景）
const SLOW_PROBE_DELAY_MS = 60000;
/** 未连上时暂存的出站消息上限（超出丢弃最旧的，避免长时间离线堆内存） */
const MAX_OUTBOX = 50;

class WSClient {
  private ws: WebSocket | null = null;
  private url: string;
  private reconnectTimer: number | null = null;
  private connectTimeout: number | null = null;
  private handlers: Set<MessageHandler> = new Set();
  private statusHandlers: Set<StatusHandler> = new Set();
  private isConnecting = false;
  private authRejected = false;
  private reconnectAttempts = 0;
  /**
   * 已表达过的个股订阅意图。
   *
   * 服务端的订阅表是**挂在连接上的**：连接一断就没了。原实现只在组件挂载时
   * send 一次，所以任何一次重连（服务端重启、切网、弱网掉线）之后，推送就永久停了，
   * 客户端只能靠各自的 HTTP 兜底轮询——面板看起来就"不刷新"了。这里记住意图，
   * 每次（重）连成功补发一次。
   */
  private subscribedCodes: Set<string> = new Set();
  /** 中控台当前聚焦个股：重连后要补发，否则快通道静默降级成普通订阅 */
  private focusCode: string | null = null;
  private crawlerCodes: Set<string> = new Set();
  private crawlerEnabled: boolean | null = null;
  /** 未连上时暂存的出站消息，连上后按序补发（否则慢网下第一条订阅就丢了） */
  private outbox: string[] = [];

  constructor() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    // 始终同源：开发环境由 Vite 的 /ws 代理转发到后端，生产环境由后端直接服务。
    // 不能写死 127.0.0.1:8000：用 localhost / 局域网 IP 打开页面时主机名不一致，
    // 浏览器不会把当前站点的会话 Cookie 带给 127.0.0.1，后端 /ws 会以 4401 拒绝，
    // 前端随即标记「离线」。
    this.url = `${protocol}//${window.location.host}/ws`;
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

  private emitStatus(status: WSConnectionStatus) {
    this.statusHandlers.forEach((handler) => {
      try {
        handler(status);
      } catch {
        // 状态订阅方异常不得影响连接状态机
      }
    });
  }

  connect() {
    if (this.authRejected) return;
    if (this.ws?.readyState === WebSocket.OPEN || this.isConnecting) return;

    this.isConnecting = true;
    this.emitStatus('connecting');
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
        this.emitStatus('open');
        if (this.reconnectTimer) {
          window.clearTimeout(this.reconnectTimer);
          this.reconnectTimer = null;
        }
        // 先恢复订阅意图（服务端订阅表已随旧连接消失），再补发暂存消息
        if (this.subscribedCodes.size > 0) {
          this.transmit({ type: 'subscribe_stock', codes: [...this.subscribedCodes] });
        }
        if (this.focusCode) {
          this.transmit({ type: 'focus_stock', code: this.focusCode });
        }
        if (this.crawlerEnabled !== null) {
          this.transmit({ type: 'crawler_control', enabled: this.crawlerEnabled });
        }
        this.crawlerCodes.forEach((code) => {
          this.transmit({ type: 'subscribe_crawler', code });
        });
        this.flushOutbox();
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
          this.emitStatus('auth_rejected');
          return;
        }
        this.emitStatus('close');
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

  /** 立即发送；未连上时返回 false（调用方决定是否入队） */
  private transmit(message: any) {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(message));
    return true;
  }

  private flushOutbox() {
    if (this.outbox.length === 0 || this.ws?.readyState !== WebSocket.OPEN) return;
    const pending = this.outbox;
    this.outbox = [];
    pending.forEach((payload) => this.ws?.send(payload));
  }

  send(message: any) {
    const codes: unknown = message?.codes;
    if (Array.isArray(codes)) {
      if (message?.type === 'subscribe_stock') codes.forEach((c) => this.subscribedCodes.add(String(c)));
      if (message?.type === 'unsubscribe_stock') codes.forEach((c) => this.subscribedCodes.delete(String(c)));
    }
    if (message?.type === 'focus_stock') {
      this.focusCode = String(message.code || '') || null;
    }
    if (message?.type === 'crawler_control') {
      this.crawlerEnabled = Boolean(message.enabled);
      if (!this.crawlerEnabled) this.crawlerCodes.clear();
    }
    if (message?.type === 'subscribe_crawler' && message.code) {
      this.crawlerCodes.add(String(message.code));
    }
    if (message?.type === 'unsubscribe_crawler' && message.code) {
      this.crawlerCodes.delete(String(message.code));
    }

    if (this.transmit(message)) return;

    // 未连上：入队 + 触发连接，由 onopen 统一补发（慢网下 1s 内连不上也不会丢订阅）
    this.outbox.push(JSON.stringify(message));
    if (this.outbox.length > MAX_OUTBOX) this.outbox.shift();
    this.connect();
    setTimeout(() => this.flushOutbox(), 1000);
  }

  subscribe(handler: MessageHandler) {
    this.handlers.add(handler);
    this.connect();
    return () => {
      this.handlers.delete(handler);
    };
  }

  /** 订阅底层连接状态（握手/重连可视化用）；不会触发额外连接。 */
  onStatus(handler: StatusHandler) {
    this.statusHandlers.add(handler);
    return () => {
      this.statusHandlers.delete(handler);
    };
  }
}

export const wsClient = new WSClient();
