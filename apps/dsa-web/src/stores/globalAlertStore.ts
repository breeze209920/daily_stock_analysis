import { create } from 'zustand';

export type GlobalAlertType = 'no_token' | 'token_expired' | 'network_error' | 'payment_required' | 'gateway_error' | null;

interface GlobalAlertState {
  alertType: GlobalAlertType;
  retryCallback?: () => void;
  showAlert: (type: GlobalAlertType, retryCallback?: () => void) => void;
  hideAlert: () => void;
}

export const useGlobalAlertStore = create<GlobalAlertState>((set) => ({
  alertType: null,
  retryCallback: undefined,
  showAlert: (type, retryCallback) => set({ alertType: type, retryCallback }),
  hideAlert: () => set({ alertType: null, retryCallback: undefined }),
}));
