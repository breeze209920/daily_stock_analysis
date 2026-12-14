import type { RealtimeQuote } from '../api/kline';
import type { JiayiPrediction } from '../api/jiayiScore';

/**
 * 预测口径信号基座。
 *
 * 个股栏的「预测盯盘」统计、卡片入场徽标统一用下一交易日预测四价判定，
 * 而不是盘中实时价：卡片上展示的就是预测 OHLC，判定与展示必须同源，
 * 否则盘中一跳水就会把「买入时机 / 做T机会 / 触及止损」算到另一套价位上。
 *
 * 个股没有任何预测四价时由调用方回落到实时行情（降级），保证统计不会凭空清零。
 */

/** 预测四价是否完整可用；新股统计先验（degraded）不参与信号判定 */
export function isUsablePrediction(prediction?: JiayiPrediction | null): prediction is JiayiPrediction {
  if (!prediction || prediction.degraded) return false;
  const { open, high, low, close, prevClose } = prediction;
  if (open == null || high == null || low == null || close == null) return false;
  if (close <= 0 || low <= 0 || high <= 0) return false;
  return prevClose != null && prevClose > 0;
}

/**
 * 把预测四价装配成行情口径的 RealtimeQuote，供 CES / 做T等既有判定逻辑复用。
 * 缺预测或预测不完整时返回 null，调用方回落实时行情。
 */
export function buildPredictionQuote(
  quote: RealtimeQuote | null | undefined,
  prediction: JiayiPrediction | null | undefined,
): RealtimeQuote | null {
  if (!isUsablePrediction(prediction)) return null;
  const prevClose = prediction.prevClose as number;
  const close = prediction.close as number;
  const changePct =
    prediction.changePct ?? ((close - prevClose) / prevClose) * 100;
  return {
    stockCode: quote?.stockCode ?? '',
    stockName: quote?.stockName,
    price: close,
    open: prediction.open as number,
    high: prediction.high as number,
    low: prediction.low as number,
    prevClose,
    change: close - prevClose,
    changePct,
    volumeRatio: quote?.volumeRatio,
    turnoverRate: quote?.turnoverRate,
    bidAskRatio: quote?.bidAskRatio,
    // 预测口径与当前是否开市无关：盘后 / 盘前同样要给出次日信号
    isTrading: true,
    marketPhase: 'intraday',
    tradeDate: quote?.tradeDate,
    updatedAt: quote?.updatedAt ?? '',
    dataSource: quote?.dataSource,
  };
}


