import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';

interface T0State {
  t0Watchlist: string[]; // 存储股票代码，如 '600519', 'hk00700'
  /** 矩阵折叠状态：null=未设置（窄屏默认折叠，宽屏默认展开），true=折叠，false=展开 */
  t0Collapsed: boolean | null;
  /** 换手率异常波动预警阈值（%），null=关闭预警 */
  turnoverAlertPct: number | null;
  /** 全局涨跌%个点离场预警阈值（%），保留兼容 */
  exitAlertPct: number | null;
  /** 单只个股离场预警阈值映射表（代码 -> %） */
  stockExitAlertMap: Record<string, number | null>;
  toggleT0: (code: string) => void;
  /** 幂等加入做T盯盘（持仓股标记买入时自动启用） */
  ensureT0: (code: string) => void;
  /** 幂等移除做T盯盘（持仓股平仓解锁/删除时自动退出盯盘） */
  removeT0: (code: string) => void;
  isT0: (code: string) => boolean;
  setT0Collapsed: (collapsed: boolean | null) => void;
  setTurnoverAlertPct: (pct: number | null) => void;
  setExitAlertPct: (pct: number | null) => void;
  setStockExitAlertPct: (code: string, pct: number | null) => void;
  getStockExitAlertPct: (code: string) => number;
}

/** T0 盯盘统一以「剥离交易所前后缀」的裸码为 key（含北交所 BJ）。 */
export function normalizeT0Code(code: string): string {
  return code.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, '');
}

export const useT0Store = create<T0State>()(
  persist(
    (set, get) => ({
      t0Watchlist: [],
      t0Collapsed: null,
      turnoverAlertPct: null,
      exitAlertPct: null,
      stockExitAlertMap: {},
      toggleT0: (code) => {
        const normCode = normalizeT0Code(code);
        set((state) => {
          const exists = state.t0Watchlist.includes(normCode);
          if (exists) {
            return { t0Watchlist: state.t0Watchlist.filter((c) => c !== normCode) };
          }
          return { t0Watchlist: [...state.t0Watchlist, normCode] };
        });
      },
      ensureT0: (code) => {
        const normCode = normalizeT0Code(code);
        set((state) => {
          if (state.t0Watchlist.includes(normCode)) return state;
          return { t0Watchlist: [...state.t0Watchlist, normCode] };
        });
      },
      removeT0: (code) => {
        const normCode = normalizeT0Code(code);
        set((state) => {
          if (!state.t0Watchlist.includes(normCode)) return state;
          return { t0Watchlist: state.t0Watchlist.filter((c) => c !== normCode) };
        });
      },
      isT0: (code) => {
        const normCode = normalizeT0Code(code);
        return get().t0Watchlist.includes(normCode);
      },
      setT0Collapsed: (collapsed) => {
        set({ t0Collapsed: collapsed });
      },
      setTurnoverAlertPct: (pct) => {
        set({ turnoverAlertPct: pct });
      },
      setExitAlertPct: (pct) => {
        set({ exitAlertPct: pct });
      },
      setStockExitAlertPct: (code, pct) => {
        const normCode = normalizeT0Code(code);
        set((state) => ({
          stockExitAlertMap: {
            ...state.stockExitAlertMap,
            [normCode]: pct,
          },
        }));
        // 同步到后端进行打通（若是未持仓股则API可能返回404，静默忽略）
        // .catch 需兜住三段失败：懒加载 chunk 拉取失败（离线 / 发版后 hash 变更）、
        // 接口 404（未持仓股），以及测试环境在 import 解析完成前被销毁
        //（原写法只 catch 了内层调用，import() 自身的拒绝会变成未处理的 Promise 拒绝）。
        import('../api/lockedStocks')
          .then(({ lockedStocksApi }) => lockedStocksApi.updateThresholds(normCode, pct ?? undefined))
          .catch(() => {});
      },
      getStockExitAlertPct: (code) => {
        const normCode = normalizeT0Code(code);
        const map = get().stockExitAlertMap || {};
        const val = map[normCode];
        if (typeof val === 'number' && val > 0) {
          return val;
        }
        return get().exitAlertPct ?? 2.0;
      },
    }),
    {
      name: 't0-storage', // 存储在 localStorage 中的 key
      storage: createJSONStorage(() => localStorage),
    }
  )
);
