import { create } from 'zustand';

export type GlobalAlertType = 'no_token' | 'token_expired' | 'network_error' | 'payment_required' | 'gateway_error' | null;

/** 网络异常细分类型：超时 / 断网 / 连接被拒，用于更精准的用户提示 */
export type NetworkErrorKind = 'timeout' | 'offline' | 'refused';

/** 重试回调可以返回 Promise，让提示界面等待重连结果并给出成功/失败反馈 */
export type AlertRetryCallback = () => void | Promise<unknown>;

interface GlobalAlertState {
  alertType: GlobalAlertType;
  retryCallback?: AlertRetryCallback;
  /** 自定义提示文案（网络异常细分场景） */
  detail?: string;
  /** 每次 showAlert 自增，用于提示组件区分「同一文案的又一次故障」 */
  alertId: number;
  showAlert: (type: GlobalAlertType, retryCallback?: AlertRetryCallback, detail?: string) => void;
  hideAlert: () => void;
}

export const useGlobalAlertStore = create<GlobalAlertState>((set) => ({
  alertType: null,
  retryCallback: undefined,
  detail: undefined,
  alertId: 0,
  showAlert: (type, retryCallback, detail) => set((state) => ({
    alertType: type,
    retryCallback,
    detail,
    alertId: state.alertId + 1,
  })),
  hideAlert: () => set({ alertType: null, retryCallback: undefined, detail: undefined }),
}));
