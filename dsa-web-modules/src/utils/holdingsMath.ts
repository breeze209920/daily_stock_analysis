/**
 * 持仓计算纯函数（无副作用，可单测）
 *
 * 目标路径：apps/dsa-web/src/utils/holdingsMath.ts
 * 口径与原型 holdings-entry-bridge.html 完全一致。
 */
import type { RealHolding } from '../types/holdings';

/** 保留两位小数 */
export const r2 = (n: number): number => Math.round(n * 100) / 100;

/** 带符号百分比文案：+0.13% / -4.90% */
export const signedPct = (n: number): string => `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`;

/** 红涨绿跌：正数 danger（红），负数 success（绿）。项目无 text-up/text-down token。 */
export const dirClass = (n: number): string => (n >= 0 ? 'text-danger' : 'text-success');

/** 单只持仓的浮盈金额与比例 */
export function holdingPnl(h: Pick<RealHolding, 'cost' | 'price' | 'qty'>): {
  pct: number;
  amount: number;
} {
  const pct = h.cost > 0 ? ((h.price - h.cost) / h.cost) * 100 : 0;
  const amount = (h.price - h.cost) * h.qty;
  return { pct, amount: r2(amount) };
}

/** 账户级汇总：市值 / 成本 / 浮盈 / 今日盈亏 */
export function calcTotals(holdings: RealHolding[]): {
  mv: number;
  cost: number;
  floatPnl: number;
  floatPct: number;
  todayPct: number;
} {
  let mv = 0;
  let cost = 0;
  let dayPnl = 0;
  holdings.forEach((h) => {
    mv += h.price * h.qty;
    cost += h.cost * h.qty;
    // 今日盈亏 = (现价 - 昨收) × 数量；昨收 = 现价/(1+涨跌幅/100)。
    // 边界：todayPct === -100 时分母为 0，退化为「昨收≈现价」，避免 Infinity 污染汇总。
    const denom = 1 + h.todayPct / 100;
    const prevClose = denom > 0 ? h.price / denom : h.price;
    dayPnl += (h.price - prevClose) * h.qty;
  });
  const floatPnl = mv - cost;
  const floatPct = cost > 0 ? (floatPnl / cost) * 100 : 0;
  const prevMv = mv - dayPnl;
  const todayPct = prevMv > 0 ? (dayPnl / prevMv) * 100 : 0;
  return {
    mv: r2(mv),
    cost: r2(cost),
    floatPnl: r2(floatPnl),
    floatPct,
    todayPct,
  };
}

/** 成本异常校验：临时持仓确认时曾出现「成本变 0.56」BUG，用此函数兜底 */
export function isCostAbnormal(
  amount: number,
  quantity: number,
  price: number,
): boolean {
  if (!(quantity > 0) || !(price > 0) || !(amount > 0)) return true;
  const avgCost = amount / quantity;
  return avgCost < 1 || avgCost < price * 0.5;
}
