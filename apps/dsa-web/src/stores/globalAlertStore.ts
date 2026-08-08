import { create } from 'zustand';

export type GlobalAlertType = 'no_token' | 'token_expired' | 'network_error' | 'payment_required' | 'gateway_error' | null;

/** 网络异常细分类型：超时 / 断网 / 连接被拒，用于更精准的用户提示 */
export type NetworkErrorKind = 'timeout' | 'offline' | 'refused';

interface GlobalAlertState {
  alertType: GlobalAlertType;
  retryCallback?: () => void;
  /** 自定义提示文案（网络异常细分场景） */
  detail?: string;
  showAlert: (type: GlobalAlertType, retryCallback?: () => void, detail?: string) => void;
  hideAlert: () => void;
}

export const useGlobalAlertStore = create<GlobalAlertState>((set) => ({
  alertType: null,
  retryCallback: undefined,
  detail: undefined,
  showAlert: (type, retryCallback, detail) => set({ alertType: type, retryCallback, detail }),
  hideAlert: () => set({ alertType: null, retryCallback: undefined, detail: undefined }),
}));
