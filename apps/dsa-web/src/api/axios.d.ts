import 'axios';

declare module 'axios' {
  export interface AxiosRequestConfig {
    /** 静默模式：失败时不弹全局错误弹窗（用于后台轮询 / 被动刷新，配合 SWR 静默恢复） */
    silent?: boolean;
    /** 内部标记：瞬时网络错误自动重试计数（由响应拦截器维护，业务代码请勿直接设置） */
    __retryCount?: number;
    /** 内部标记：平台会话恢复重试（由响应拦截器维护，业务代码请勿直接设置） */
    __platformAuthRetried?: boolean;
    /**
     * 只读型 POST 允许在网络层故障时安全重试（如 K 线预测计算，无写副作用）。
     * 仅对连接类故障生效，超时（请求可能已在服务端执行）不重试，避免重复触发重推理。
     */
    retryOnNetworkError?: boolean;
  }
}
