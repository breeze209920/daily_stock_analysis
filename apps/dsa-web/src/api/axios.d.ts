import 'axios';

declare module 'axios' {
  export interface AxiosRequestConfig {
    /** 静默模式：失败时不弹全局错误弹窗（用于后台轮询 / 被动刷新，配合 SWR 静默恢复） */
    silent?: boolean;
    /** 内部标记：瞬时网络错误自动重试计数（由响应拦截器维护，业务代码请勿直接设置） */
    __retryCount?: number;
    /** 内部标记：平台会话恢复重试（由响应拦截器维护，业务代码请勿直接设置） */
    __platformAuthRetried?: boolean;
  }
}
