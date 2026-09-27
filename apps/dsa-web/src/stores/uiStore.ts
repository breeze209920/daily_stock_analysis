import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface UIState {
  notificationsEnabled: boolean;
  setNotificationsEnabled: (enabled: boolean) => void;
}

export const useUIStore = create<UIState>()(
  persist(
    (set) => ({
      notificationsEnabled: true,
      setNotificationsEnabled: (enabled: boolean) => set({ notificationsEnabled: enabled }),
    }),
    {
      name: 'dsa-ui-preferences',
      version: 2,
      migrate: (persistedState) => {
        const previous = persistedState as { notificationsEnabled?: boolean } | undefined;
        return {
          notificationsEnabled: previous?.notificationsEnabled ?? true,
        };
      },
    }
  )
);
