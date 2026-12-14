/**
 * 盯盘口径对齐层：把「持仓盯盘 HLC 触价」与「交易监控 LC 幅度」统一到一套显式定义。
 *
 * 背景（为什么需要这层）：
 * - ohlcTouch.ts 判定「现价触及预测高/低」，gap 分母是各自的 H 或 L；
 * - trading_monitor/engine.py 的 LC 判定「低→收 / 低→高」，分母统一是低点 L；
 * - 两者都由「现价 + 预测四价」派生，但分母口径不同，容易被误当成同一指标。
 *
 * 【唯一权威实现】LC 低→收复用 predictionOhlc.ts 的 lowToClosePct(low, close)，
 * 本文件只做 re-export —— 绝不再写一份参数顺序相反的同名函数（那会导致静默算错）。
 * 触价 gap 的唯一实现是本文件的 touchGapPct，供 ohlcTouch.ts 复用。
 *
 * - LC（低→收 / 低→高）：分母 = 低点 L，与后端 engine._lc 完全一致；
 * - HLC 触价 gap：分母 = 目标位（H 或 L），与 ohlcTouch.ts 完全一致；
 * - 两者不是同一个量：LC 衡量日内自低点的反弹幅度，触价 gap 衡量距目标位还差多少。
 *
 * 所有函数纯计算、无副作用，输入非法一律返回 null（宁可不显示，也不伪造信号）。
 */

import { lowToClosePct as predictionLowToClosePct } from './predictionOhlc';

/** LC（低→收）：注意参数顺序是 (low, close)，与 predictionOhlc 项目权威实现同源。 */
export const lowToClosePct = predictionLowToClosePct;

/** LC（低→高）= (high − low) / low × 100；复用同一校验与算法，避免两套口径。 */
export function lowToHighPct(
  low: number | null | undefined,
  high: number | null | undefined,
): number | null {
  return predictionLowToClosePct(low, high);
}

/** HLC 触价 gap：距高 = (高 − 现价)/高×100；距低 = (现价 − 低)/低×100。与 ohlcTouch 同口径。 */
export function touchGapPct(
  price: number | null | undefined,
  target: number | null | undefined,
  side: 'high' | 'low',
): number | null {
  if (
    typeof price !== 'number' || !Number.isFinite(price)
    || typeof target !== 'number' || !Number.isFinite(target) || target <= 0
  ) {
    return null;
  }
  return side === 'high'
    ? ((target - price) / target) * 100
    : ((price - target) / target) * 100;
}

/** 四价是否齐全可用（open/high/low/close 均 > 0）。 */
export function hasValidOhlc(ohlc: {
  open?: number | null;
  high?: number | null;
  low?: number | null;
  close?: number | null;
} | null | undefined): boolean {
  if (!ohlc) return false;
  return [ohlc.open, ohlc.high, ohlc.low, ohlc.close].every(
    (v) => typeof v === 'number' && Number.isFinite(v) && (v as number) > 0,
  );
}

/** 统一的口径说明文案，供面板 tooltip 复用，保证两处措辞一致。 */
export const MONITOR_CALIBER_TIP = {
  lc: 'LC（低→收）= (现价−预测最低)/预测最低×100；低→高同理，分母都是最低价。与交易监控页同口径。',
  touch: '触价 gap：距预测高 = (高−现价)/高，距预测低 = (现价−低)/低，衡量距目标位还差多少；与 LC 是不同指标。',
  align: '持仓盯盘与交易监控共享同一份预测四价与上述口径，信号可直接横向对照。',
};
