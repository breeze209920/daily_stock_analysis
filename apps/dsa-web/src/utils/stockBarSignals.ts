/**
 * 个股栏信号统一口径（单一事实源）
 *
 * 背景：此前「顶部预测盯盘摘要」与「卡片本身」各自实现止损、做T判定，
 * 阈值与参考价不一致（摘要用预测最低价 + -5%，卡面用实时最低价 + 买入价 -8%），
 * 同一只票会出现「摘要预警、卡面无信号」。本模块把两处收敛到同一函数。
 */

import type { RealtimeQuote } from '../api/kline';
import type { JiayiPrediction } from '../api/jiayiScore';
import { buildPredictionQuote } from './predictionBasis';
import { calcT0WatchlistSignal, type T0CardSignal } from './t0WatchlistSignal';

export interface StopLossState {
  /** 止损价 = 买入价 × (1 + stopLossPct / 100)；未持仓时为 null */
  stopPrice: number | null;
  /** 触发判定用的参考价：有可用预测取预测最低价，否则取实时最低价/现价 */
  refPrice: number | null;
  /** 参考价是否已触及止损线 */
  triggered: boolean;
  /** 现价距止损位的百分比（负值=已跌破），用于「逼近」提示 */
  distancePct: number | null;
}

/**
 * 止损判定（摘要与卡面共用）。
 *
 * 参考价沿用预测盯盘既有口径：有可用预测时取「预测最低价」这一最坏情形，
 * 没有预测时退回实时最低价/现价，保证盘前盘后统计不会凭空清零。
 */
export function resolveStopLoss(params: {
  buyPrice?: number | null;
  quote?: RealtimeQuote | null;
  prediction?: JiayiPrediction | null;
  stopLossPct: number;
}): StopLossState {
  const { buyPrice, quote, prediction, stopLossPct } = params;
  if (buyPrice == null || buyPrice <= 0) {
    return { stopPrice: null, refPrice: null, triggered: false, distancePct: null };
  }
  const stopPrice = buyPrice * (1 + stopLossPct / 100);
  const predictionQuote = buildPredictionQuote(quote, prediction);
  const refPrice = predictionQuote?.low ?? quote?.low ?? quote?.price ?? null;
  const triggered = refPrice != null && refPrice > 0
    && ((refPrice - buyPrice) / buyPrice) * 100 <= stopLossPct;
  const currentPrice = quote?.price ?? null;
  const distancePct = currentPrice != null && currentPrice > 0 && stopPrice > 0
    ? ((currentPrice - stopPrice) / stopPrice) * 100
    : null;
  return { stopPrice, refPrice, triggered, distancePct };
}

export interface T0Opportunity {
  signal: T0CardSignal | null;
  /** 是否构成可执行的做T机会（低吸 / 高抛） */
  actionable: boolean;
  /** 是否展示做T信号行：与卡片渲染门禁一致（除 NO_TRADE 之外的任何信号） */
  active: boolean;
  /** 判定所用行情口径 */
  basis: 'prediction' | 'live' | 'none';
}

/**
 * 做T机会判定（摘要与卡面共用）。
 *
 * 有可用预测四价时用预测行情判定，否则回落实时行情——与止损判定同一套数据选择规则。
 */
export function resolveT0Opportunity(params: {
  quote?: RealtimeQuote | null;
  prediction?: JiayiPrediction | null;
}): T0Opportunity {
  const predictionQuote = buildPredictionQuote(params.quote, params.prediction);
  const signalQuote = predictionQuote ?? params.quote ?? null;
  if (!signalQuote) return { signal: null, actionable: false, active: false, basis: 'none' };
  const signal = calcT0WatchlistSignal(signalQuote);
  return {
    signal,
    actionable: signal.action === 'BUY_T' || signal.action === 'SELL_T',
    active: signal.action !== 'NO_TRADE',
    basis: predictionQuote ? 'prediction' : 'live',
  };
}
