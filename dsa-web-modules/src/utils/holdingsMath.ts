/**
 * 持仓计算纯函数（无副作用，可单测）
 *
 * 目标路径：apps/dsa-web/src/utils/holdingsMath.ts
 * 口径与原型 holdings-entry-bridge.html 完全一致。
 */
import type { FundSummary, RealHolding } from '../types/holdings';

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
    // 今日盈亏 = 现价相对昨收的变动 × 数量
    const prevClose = h.price / (1 + h.todayPct / 100);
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

/**
 * 前端乐观重算（提交后端前的即时反馈；真实账本以后端返回为准）。
 * 做T价差计入已实现，并按价差等比例摊低每股成本，持仓数量不变。
 */
export function applyTradeLocal(
  holding: RealHolding,
  fund: FundSummary,
  trade: {
    kind: 'close' | 't' | 'add';
    price: number;
    qty: number;
    buyBackPrice?: number;
  },
): { holding: RealHolding | null; fund: FundSummary } {
  const nextFund: FundSummary = { ...fund };
  const h: RealHolding = { ...holding };
  const qty = Math.max(0, Math.round(trade.qty));

  if (trade.kind === 'close') {
    const closeQty = Math.min(qty, h.qty);
    nextFund.realized = r2(nextFund.realized + (trade.price - h.cost) * closeQty);
    nextFund.cash = r2(nextFund.cash + trade.price * closeQty);
    h.qty -= closeQty;
    return { holding: h.qty > 0 ? h : null, fund: nextFund };
  }

  if (trade.kind === 'add') {
    h.cost = (h.cost * h.qty + trade.price * qty) / (h.qty + qty);
    h.qty += qty;
    nextFund.cash = r2(nextFund.cash - trade.price * qty);
    return { holding: h, fund: nextFund };
  }

  // 做T：高抛低吸
  const buyBack = trade.buyBackPrice ?? trade.price;
  const tQty = Math.min(qty, h.qty);
  const diff = trade.price - buyBack; // 卖价 - 买回价，正为赚价差
  nextFund.realized = r2(nextFund.realized + diff * tQty);
  h.cost = Math.max(0.01, h.cost - (diff * tQty) / h.qty);
  return { holding: h, fund: nextFund };
}
