import axios, { type AxiosRequestConfig } from 'axios';
import { API_BASE_URL } from '../utils/constants';
import { getDeviceMachineCode } from '../utils/deviceIdentity';
import { attachParsedApiError } from './error';
import { installEnvelopeUnwrapInterceptor, envelopeInterceptorEnabled } from './envelopeInterceptor';
import { useGlobalAlertStore } from '../stores/globalAlertStore';
import { uiText } from '../i18n/translate';
import { createStaticAdapter } from './staticAdapter';

// GitHub Pages 静态部署：VITE_STATIC_DATA=1 时把请求路由到仓库导出的 JSON。
// 本地开发（5173）与常规构建不受影响，仍是同源 /api → 8000 后端。
const IS_STATIC_DATA = import.meta.env.VITE_STATIC_DATA === '1';

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  // 默认 30s：普通查询/列表接口超时后应尽快给用户反馈，而不是长时间挂起。
  // AI 推理、筛选、模拟等确实耗时的接口会在各自 api 模块显式覆盖 timeout。
  timeout: 30_000,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
  // 静态模式下用定制 adapter 接管；adapter 在实例创建时装配，拦截器链保持不变。
  ...(IS_STATIC_DATA
    ? { adapter: createStaticAdapter({ base: import.meta.env.BASE_URL || '/' }) }
    : {}),
});

apiClient.interceptors.request.use((config) => {
  const machineCode = getDeviceMachineCode();
  if (machineCode) {
    config.headers.set('X-Device-Machine-Code', machineCode);
  }
  return config;
});

// ─── 网络故障韧性策略 ──────────────────────────────────────────────────────
// 瞬时网络故障（断网抖动 / 超时 / DNS 失败等）静默自动重试：
// 默认仅对幂等请求（GET/HEAD/OPTIONS/PUT/DELETE）重试，避免重复提交产生副作用；
// 只读型 POST（如预测计算）可通过 retryOnNetworkError 显式加入安全重试。
// 自动重试全部失败后，非 silent（后台轮询/被动刷新）请求才弹全局提示。
const IDEMPOTENT_METHODS = new Set(['get', 'head', 'options', 'put', 'delete']);
// 跨境链路实测 RTT 200ms+、丢包与 TLS 握手抖动明显，单次失败多为瞬时丢包；
// 重试窗口从 ~2.2s 扩到 ~9.3s，覆盖 API 重启冷启动与链路抖动，减少误报断网。
const MAX_NETWORK_RETRY = 3;
const NETWORK_RETRY_DELAYS = [800, 2500, 6000];
// 网络切换（ERR_NETWORK_CHANGED）后链路恢复通常需要 2-5s，
// 用更长重试间隔提高切换场景恢复率，避免切换瞬间重试必败刷屏。
const NETWORK_CHANGED_RETRY_DELAYS = [1500, 3500, 7000];

// 网关瞬时不可用（后端发布重启、网关重载）：502/503/504 和断网一样是「几秒后自己好」，
// 幂等请求先按 1s、3s 退避重试，重试仍失败才提示用户，避免发布窗口里满屏红色报错。
const GATEWAY_UNAVAILABLE_STATUS = new Set([502, 503, 504]);
const GATEWAY_RETRY_DELAYS = [1000, 3000];

// 全局网络异常弹窗冷却：短时间多个请求同时失败只弹一次，避免频繁打断浏览。
const NETWORK_ALERT_COOLDOWN_MS = 10_000;

const NETWORK_ERROR_CODES = new Set([
  'ECONNABORTED', // axios 超时
  'ERR_NETWORK', // 浏览器断网 / 连接失败
  'ECONNREFUSED',
  'ETIMEDOUT',
  'EAI_AGAIN',
  'ERR_CONNECTION_REFUSED',
  'ERR_CONNECTION_TIMED_OUT',
  'ERR_NAME_NOT_RESOLVED',
  'ERR_NETWORK_CHANGED', // 移动网络/Wi-Fi 切换时浏览器中止请求，属可自动恢复的瞬时故障
]);

let lastNetworkAlertShownAt = 0;
// 网关错误提示单独冷却：发布重启时几十个请求同时 502，只应提示一次。
let lastGatewayAlertShownAt = 0;

// 静默轮询连续 401 阈值：会话失效时后台轮询静默失败不会打断用户，
// 连续多次失败后弹一次登录提示，避免「界面可用但写操作全部静默失效」。
const MAX_SILENT_401_BEFORE_ALERT = 3;
let consecutiveSilent401s = 0;
const PLATFORM_SESSION_401_ERRORS = new Set([
  'platform_session_invalid',
  'platform_session_expired',
  'platform_session_stale',
  'platform_user_inactive',
  'platform_unauthorized',
  'platform_access_expired',
]);
type PlatformSessionRefreshHandler = () => Promise<boolean>;
let platformSessionRefreshHandler: PlatformSessionRefreshHandler | null = null;

/** Register the AuthProvider's canonical platform-session refresh path. */
export function setPlatformSessionRefreshHandler(
  handler: PlatformSessionRefreshHandler | null,
) {
  platformSessionRefreshHandler = handler;
}

/** Refresh the canonical platform session from non-Axios transports such as SSE. */
export async function refreshPlatformSession(): Promise<boolean> {
  if (!platformSessionRefreshHandler) return false;
  try {
    return await platformSessionRefreshHandler();
  } catch {
    return false;
  }
}

const sleep = (ms: number) => new Promise((resolve) => globalThis.setTimeout(resolve, ms));

/** 是否为可自动恢复的瞬时网络故障（已有 HTTP 响应或用户主动取消不算） */
function isTransientNetworkError(error: unknown): boolean {
  const candidate = error as { response?: unknown; code?: string };
  if (candidate.response) return false;
  const code = candidate.code;
  if (code === 'ERR_CANCELED') return false; // 用户主动中止，不算故障
  if (code === undefined) return true; // 无响应且无明确 code：按连接类故障处理（兼容旧行为）
  return NETWORK_ERROR_CODES.has(code);
}

/** 幂等方法才允许自动重试，避免重复提交产生副作用 */
function isIdempotentMethod(config: AxiosRequestConfig | undefined): boolean {
  const method = String(config?.method ?? 'get').toLowerCase();
  return IDEMPOTENT_METHODS.has(method);
}

/**
 * 本次网络故障是否允许自动重试。
 *
 * 超时（ECONNABORTED）说明服务端可能已经在执行，任何方法都直接失败返回，
 * 避免把一次慢请求放大成多轮、并让用户多等数分钟。
 * 其余瞬时故障：幂等请求照旧重试；只读型 POST（`retryOnNetworkError`）
 * 仅在「连接没建立/被断开」这类明确没有送达服务端的故障上重试。
 */
function canAutoRetryNetworkError(
  config: AxiosRequestConfig | undefined,
  error: unknown,
): boolean {
  if ((error as { code?: string })?.code === 'ECONNABORTED') return false;
  if (isIdempotentMethod(config)) return true;
  return config?.retryOnNetworkError === true;
}

/** 是否属于「网关/服务刚重启，稍后即可恢复」的 5xx */
function isGatewayUnavailableError(error: unknown): boolean {
  const status = (error as { response?: { status?: number } })?.response?.status;
  return typeof status === 'number' && GATEWAY_UNAVAILABLE_STATUS.has(status);
}

/** 网络异常重试回调：失败时向上抛给提示界面，由界面展示「仍未连接成功」反馈 */
function buildNetworkRetryCallback(config: AxiosRequestConfig | undefined): (() => Promise<void>) | undefined {
  if (!config) return undefined;
  return async () => {
    await apiClient.request(config);
  };
}

/** 主动探测服务端连通性：没有原始请求可重放时，用于「重试连接」重新建立连接 */
const SERVER_PROBE_TIMEOUT_MS = 10_000;

export async function probeServerConnection(): Promise<void> {
  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timer = controller
    ? globalThis.setTimeout(() => controller.abort(), SERVER_PROBE_TIMEOUT_MS)
    : null;
  try {
    const base = API_BASE_URL.replace(/\/+$/, '');
    const response = await fetch(`${base}/api/v1/health`, {
      method: 'GET',
      credentials: 'include',
      cache: 'no-store',
      signal: controller?.signal,
    });
    if (!response.ok) {
      throw new Error(`Server health check failed with ${response.status}`);
    }
  } finally {
    if (timer !== null) globalThis.clearTimeout(timer);
  }
}

/** 根据 axios 错误码给出更精准的用户提示（超时 vs 断网 vs 连接被拒） */
function networkAlertDetail(error: unknown): string {
  const code = (error as { code?: string })?.code;
  if (code === 'ECONNABORTED') {
    return uiText('alert.networkTimeout');
  }
  if (code === 'ECONNREFUSED' || code === 'ERR_CONNECTION_REFUSED') {
    return uiText('alert.networkRefused');
  }
  return uiText('alert.networkDown');
}

/** 网络异常弹窗防抖：冷却期内或已展示时不重复打断浏览 */
function showNetworkAlertDebounced(retryCallback?: () => void, error?: unknown) {
  const store = useGlobalAlertStore.getState();
  const now = Date.now();
  if (store.alertType === 'network_error') return;
  if (now - lastNetworkAlertShownAt < NETWORK_ALERT_COOLDOWN_MS) return;
  lastNetworkAlertShownAt = now;
  store.showAlert('network_error', retryCallback, error ? networkAlertDetail(error) : undefined);
}

/**
 * 测试辅助：重置全局网络弹窗冷却状态，避免用例之间互相影响。
 * 仅供测试使用，业务代码请勿调用。
 */
export function resetNetworkAlertStateForTests() {
  lastNetworkAlertShownAt = 0;
  lastGatewayAlertShownAt = 0;
  consecutiveSilent401s = 0;
}

apiClient.interceptors.response.use(
  (response) => {
    // 任意成功响应说明会话有效，重置静默 401 计数
    consecutiveSilent401s = 0;
    // 网络已恢复：自动关闭网络/网关异常弹窗，避免用户手动操作（弱网恢复场景）
    const currentAlert = useGlobalAlertStore.getState().alertType;
    if (currentAlert === 'network_error' || currentAlert === 'gateway_error') {
      useGlobalAlertStore.getState().hideAlert();
    }
    return response;
  },
  async (error) => {
    const config = error?.config as AxiosRequestConfig | undefined;
    const retryCount = config?.__retryCount ?? 0;

    // 瞬时网络故障自动重试：仅幂等请求与显式只读 POST，最多 3 次、间隔递增；
    // 超时不会进入此分支（见 canAutoRetryNetworkError）。
    // 重试请求若再次失败会重新进入本拦截器，由 __retryCount 标记控制总次数，
    // 重试耗尽后落到下方统一处理（弹窗 / 静默）。
    if (
      config &&
      isTransientNetworkError(error) &&
      canAutoRetryNetworkError(config, error) &&
      retryCount < MAX_NETWORK_RETRY
    ) {
      const errorCode = (error as { code?: string })?.code;
      const delays = errorCode === 'ERR_NETWORK_CHANGED' ? NETWORK_CHANGED_RETRY_DELAYS : NETWORK_RETRY_DELAYS;
      const delay = delays[retryCount] ?? delays[delays.length - 1];
      await sleep(delay);
      return apiClient.request({ ...config, __retryCount: retryCount + 1 });
    }

    // 网关瞬时不可用（发布重启 502/503/504）：幂等请求按 1s、3s 再试，重启窗口内自助恢复
    if (
      config &&
      isGatewayUnavailableError(error) &&
      isIdempotentMethod(config) &&
      retryCount < GATEWAY_RETRY_DELAYS.length
    ) {
      const delay = GATEWAY_RETRY_DELAYS[retryCount] ?? GATEWAY_RETRY_DELAYS[GATEWAY_RETRY_DELAYS.length - 1];
      await sleep(delay);
      return apiClient.request({ ...config, __retryCount: retryCount + 1 });
    }

    // 网络请求本身异常（断网 / 超时等，自动重试已耗尽）
    if (isTransientNetworkError(error)) {
      if (!config?.silent) {
        showNetworkAlertDebounced(buildNetworkRetryCallback(config), error);
      }
      attachParsedApiError(error);
      return Promise.reject(error);
    }

    const isSilent = config?.silent;

    if (error.response?.status === 401) {
      const errType = error.response.data?.error;

      if (PLATFORM_SESSION_401_ERRORS.has(errType)) {
        if (
          platformSessionRefreshHandler
          && config
          && !config.__platformAuthRetried
        ) {
          config.__platformAuthRetried = true;
          try {
            if (await platformSessionRefreshHandler()) {
              return apiClient.request(config);
            }
          } catch {
            // The AuthProvider owns user-facing routing state.
          }
        }
        attachParsedApiError(error);
        return Promise.reject(error);
      }

      // Missing credentials are already handled by the route guard and auth
      // bootstrap. Do not add a second modal on top of the login redirect.
      if (errType === 'no_token') {
        attachParsedApiError(error);
        return Promise.reject(error);
      }

      if (isSilent) {
        // 后台轮询静默 401：单次竞态（如首页预拉先于登录）不打断用户；
        // 连续失败达到阈值说明会话已失效，弹一次登录提示。
        consecutiveSilent401s += 1;
        if (consecutiveSilent401s >= MAX_SILENT_401_BEFORE_ALERT) {
          consecutiveSilent401s = 0;
          useGlobalAlertStore.getState().showAlert('token_expired');
        }
      } else {
        consecutiveSilent401s = 0;
        useGlobalAlertStore.getState().showAlert('token_expired');
      }

      // 停止自动重定向，将其交给弹窗组件内处理
    } else if (error.response?.status === 402 && !isSilent) {
      useGlobalAlertStore.getState().showAlert('payment_required');
    } else if (isGatewayUnavailableError(error) && !isSilent) {
      // 重试已耗尽仍 502/503/504：提示一次即可。发布重启时几十个请求同时失败，
      // 这里按冷却窗口去重，避免满屏弹窗。
      const now = Date.now();
      const alreadyShown = useGlobalAlertStore.getState().alertType === 'gateway_error';
      if (!alreadyShown && now - lastGatewayAlertShownAt >= NETWORK_ALERT_COOLDOWN_MS) {
        lastGatewayAlertShownAt = now;
        const retryCallback = config ? () => { void apiClient.request(config); } : undefined;
        useGlobalAlertStore.getState().showAlert('gateway_error', retryCallback);
      }
    }
    attachParsedApiError(error);
    return Promise.reject(error);
  }
);

// 全量响应包迁移（opt-in）：后端开启统一包络后，前端需安装解包拦截器把
// {success,message,data} 透明还原为裸数据，使裸消费点零改动对齐。
// 默认不安装（VITE_RESPONSE_ENVELOPE 未设置），行为与现状完全一致。
if (envelopeInterceptorEnabled(import.meta.env as unknown as Record<string, string | undefined>)) {
  installEnvelopeUnwrapInterceptor(apiClient);
}

export default apiClient;
