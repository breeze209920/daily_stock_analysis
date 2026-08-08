import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface UIState {
  isNoviceMode: boolean;
  notificationsEnabled: boolean;
  toggleNoviceMode: () => void;
  setNoviceMode: (enabled: boolean) => void;
  setNotificationsEnabled: (enabled: boolean) => void;
}

export const useUIStore = create<UIState>()(
  persist(
    (set) => ({
      // 默认正常常规模式（极简模式需用户手动开启）
      isNoviceMode: false,
      notificationsEnabled: true,
      toggleNoviceMode: () => set((state) => ({ isNoviceMode: !state.isNoviceMode })),
      setNoviceMode: (enabled: boolean) => set({ isNoviceMode: enabled }),
      setNotificationsEnabled: (enabled: boolean) => set({ notificationsEnabled: enabled }),
    }),
    {
      name: 'dsa-ui-preferences',
      version: 1,
      // 取消系统默认极简模式：历史持久化状态一次性迁移为正常常规模式
      migrate: (persistedState) => ({
        ...(persistedState as object),
        isNoviceMode: false,
      }),
    }
  )
);
