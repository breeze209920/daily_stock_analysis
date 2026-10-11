import { create } from 'zustand';

/**
 * 今日信号摘要：供首页「今日信号」概览卡展示。
 *
 * 口径固定为「妖股 + 稳涨 + 红利」三轨合计，与中控台「今日精选」模块一致。
 * 不能用旧版 `/api/v1/recommendation/daily` 的 stocks —— 它只聚合妖股 + 稳涨，
 * 这两轨为空时会把「模块里还有 4 只红利股」显示成 0 条。
 */
export interface DailySignalSummary {
  total: number;
  topPick: { code: string; name?: string } | null;
}

/** `/api/v1/recommendation/daily-picks` 里单只标的的字段（本模块只用到这三个） */
interface DailyPicksTrackStock {
  code: string;
  name?: string;
  score?: number;
}

interface DailyPicksPayload {
  yaogu?: DailyPicksTrackStock[];
  steady?: DailyPicksTrackStock[];
  dividend?: DailyPicksTrackStock[];
}

/**
 * 把 `/daily-picks` 响应归一成首页卡片要的摘要。
 *
 * 参数按 unknown 收：这是网络边界的响应体，字段可能缺失或不是预期结构，
 * 由本函数自己窄化，调用方不必为了类型再引一份后端响应定义。
 * 返回 null 表示「拿不到可用数据」，卡片据此显示占位而不是 0 条。
 */
export function summarizeDailyPicks(payload: unknown): DailySignalSummary | null {
  if (!payload || typeof payload !== 'object') return null;
  const { yaogu, steady, dividend } = payload as DailyPicksPayload;
  const picks = [...(yaogu ?? []), ...(steady ?? []), ...(dividend ?? [])];
  if (picks.length === 0) return { total: 0, topPick: null };
  const top = picks.reduce((best, item) => ((item.score ?? 0) > (best.score ?? 0) ? item : best));
  return { total: picks.length, topPick: { code: top.code, name: top.name } };
}

/**
 * 「等待全市场扫描完成」的轮询是否应继续。
 *
 * 刻意做成模块级状态而不是组件内的 ref：平台会话刷新、路由切换、懒加载 chunk 重载
 * 都会让首页卸载重挂载，组件 ref 会被 effect cleanup 置为 false 且不再复原，导致已经
 * 等了 4 分钟的结果被静默丢弃。
 * 实测（2026-10-07）：扫描 19:27:13 落盘，19:27:37 用户切页 → 轮询在下一次检查直接
 * return，卡片始终停在「点一下取数」。
 * 模块级标志在同一次提交里 cleanup → effect 会立刻被重新置 true，重挂载不影响等待；
 * 真正离开首页时没有重挂载，标志保持 false，轮询正常停止。
 */
let signalsWaitActive = false;

export const setSignalsWaitActive = (active: boolean): void => {
  signalsWaitActive = active;
};

export const isSignalsWaitActive = (): boolean => signalsWaitActive;

interface RecommendationSignalState {
  /** 尚未取数时为 null，卡片据此显示占位而不是 0 */
  dailySignals: DailySignalSummary | null;
  /**
   * 正在等待全市场扫描完成。
   * 放在 store 而不是组件 state：首页重挂载后新实例也要知道自己仍在取数中，
   * 否则卡片会退回「点一下取数」，用户重复点击。
   */
  dailySignalsLoading: boolean;
  setDailySignals: (value: DailySignalSummary | null) => void;
  setDailySignalsLoading: (value: boolean) => void;
}

export const useRecommendationSignalStore = create<RecommendationSignalState>((set) => ({
  dailySignals: null,
  dailySignalsLoading: false,
  setDailySignals: (value) => set({ dailySignals: value }),
  setDailySignalsLoading: (value) => set({ dailySignalsLoading: value }),
}));
