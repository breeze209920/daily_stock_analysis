import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';

interface T0State {
  t0Watchlist: string[]; // 存储股票代码，如 '600519', 'hk00700'
  /** 矩阵折叠状态：null=未设置（窄屏默认折叠，宽屏默认展开），true=折叠，false=展开 */
  t0Collapsed: boolean | null;
  toggleT0: (code: string) => void;
  /** 幂等加入做T盯盘（持仓股标记买入时自动启用） */
  ensureT0: (code: string) => void;
  isT0: (code: string) => boolean;
  setT0Collapsed: (collapsed: boolean | null) => void;
}

export const useT0Store = create<T0State>()(
  persist(
    (set, get) => ({
      t0Watchlist: [],
      t0Collapsed: null,
      toggleT0: (code) => {
        const normCode = code.toUpperCase().replace(/^(SH|SZ|HK)/, '').replace(/\.(SH|SZ|HK)$/, '');
        set((state) => {
          const exists = state.t0Watchlist.includes(normCode);
          if (exists) {
            return { t0Watchlist: state.t0Watchlist.filter((c) => c !== normCode) };
          }
          return { t0Watchlist: [...state.t0Watchlist, normCode] };
        });
      },
      ensureT0: (code) => {
        const normCode = code.toUpperCase().replace(/^(SH|SZ|HK)/, '').replace(/\.(SH|SZ|HK)$/, '');
        set((state) => {
          if (state.t0Watchlist.includes(normCode)) return state;
          return { t0Watchlist: [...state.t0Watchlist, normCode] };
        });
      },
      isT0: (code) => {
        const normCode = code.toUpperCase().replace(/^(SH|SZ|HK)/, '').replace(/\.(SH|SZ|HK)$/, '');
        return get().t0Watchlist.includes(normCode);
      },
      setT0Collapsed: (collapsed) => {
        set({ t0Collapsed: collapsed });
      },
    }),
    {
      name: 't0-storage', // 存储在 localStorage 中的 key
      storage: createJSONStorage(() => localStorage),
    }
  )
);
