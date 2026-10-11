import { create } from 'zustand';

type NewsCaptureState = {
  /** 悬浮记录面板是否展开（全局单例，导航栏按钮与快捷键都改它）。 */
  open: boolean;
  setOpen: (open: boolean) => void;
  toggle: () => void;
};

export const useNewsCaptureStore = create<NewsCaptureState>((set) => ({
  open: false,
  setOpen: (open) => set({ open }),
  toggle: () => set((state) => ({ open: !state.open })),
}));
