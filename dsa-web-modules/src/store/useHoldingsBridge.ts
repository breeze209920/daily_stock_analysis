/**
 * 持仓打通 · 唯一数据源（Zustand）
 *
 * 目标路径：apps/dsa-web/src/store/useHoldingsBridge.ts
 * 核心：个股栏「持仓」入口与「我的持仓」面板读写同一份 store，
 *       任何一笔成交后 refresh()，入口角标 holdings.length 与面板卡片天然同步。
 */
import { create } from 'zustand';
import { listHoldings, submitTrade } from '../api/holdingsBridge';
import type {
  FundSummary,
  HoldingsListResponse,
  RealHolding,
  TradeRequest,
} from '../types/holdings';

interface HoldingsBridgeState {
  holdings: RealHolding[];
  fund: FundSummary;
  /** 入口点击后面板是否展开/定位 */
  panelOpen: boolean;
  loading: boolean;
  error: string | null;

  openPanel: () => void;
  closePanel: () => void;
  toggleHeld: (code: string) => void;
  /** 拉取后端真实持仓，整表替换 */
  refresh: () => Promise<void>;
  /** 提交交易并以后端结果刷新；返回是否成功 */
  trade: (req: TradeRequest) => Promise<boolean>;
}

const EMPTY_FUND: FundSummary = { totalFund: 0, cash: 0, realized: 0 };

function applySnapshot(s: HoldingsBridgeState, d: HoldingsListResponse) {
  return { holdings: d.items ?? [], fund: d.fund ?? EMPTY_FUND };
}

export const useHoldingsBridge = create<HoldingsBridgeState>((set, get) => ({
  holdings: [],
  fund: EMPTY_FUND,
  panelOpen: false,
  loading: false,
  error: null,

  openPanel: () => set({ panelOpen: true }),
  closePanel: () => set({ panelOpen: false }),

  toggleHeld: (code) =>
    set((s) => ({
      holdings: s.holdings.map((h) =>
        h.code === code ? { ...h, held: !h.held } : h,
      ),
    })),

  refresh: async () => {
    set({ loading: true, error: null });
    try {
      const d = await listHoldings();
      set((s) => ({ ...applySnapshot(s, d), loading: false }));
    } catch (e) {
      set({ loading: false, error: '持仓加载失败，请重试' });
    }
  },

  trade: async (req) => {
    set({ loading: true, error: null });
    try {
      const d = await submitTrade(req);
      set((s) => ({ ...applySnapshot(s, d), loading: false }));
      return true;
    } catch (e) {
      set({ loading: false, error: '交易提交失败，请重试' });
      return false;
    }
  },
}));
