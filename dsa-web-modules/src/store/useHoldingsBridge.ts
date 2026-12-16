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

/** 单调递增的请求序号：只让「最后一次发起」的请求写回，避免慢 refresh 覆盖新 trade 结果。 */
let reqSeq = 0;

/** 整表替换时保留本地「持有不动」标记——后端账本不存这个纯 UI 字段，refresh 不应冲掉它。 */
function applySnapshot(d: HoldingsListResponse, prev: RealHolding[]) {
  const heldCodes = new Set(prev.filter((h) => h.held).map((h) => h.code));
  const items = (d.items ?? []).map((h) =>
    heldCodes.has(h.code) ? { ...h, held: true } : h,
  );
  return { holdings: items, fund: d.fund ?? EMPTY_FUND };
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
    const seq = ++reqSeq;
    set({ loading: true, error: null });
    try {
      const d = await listHoldings();
      if (seq !== reqSeq) return; // 已有更新的请求发起，丢弃本次过期结果
      set({ ...applySnapshot(d, get().holdings), loading: false });
    } catch {
      if (seq !== reqSeq) return;
      set({ loading: false, error: '持仓加载失败，请重试' });
    }
  },

  trade: async (req) => {
    const seq = ++reqSeq;
    set({ loading: true, error: null });
    try {
      const d = await submitTrade(req);
      // 被新请求取代：这笔交易后端已成交，返回 true 避免误报「失败」；
      // 不写回本次快照，由序号更新的请求负责刷新账本。
      if (seq !== reqSeq) return true;
      set({ ...applySnapshot(d, get().holdings), loading: false });
      return true;
    } catch {
      // 被取代的错误同样不误报：是否已成交以序号更新的请求结果为准。
      if (seq !== reqSeq) return true;
      set({ loading: false, error: '交易提交失败，请重试' });
      return false;
    }
  },
}));
