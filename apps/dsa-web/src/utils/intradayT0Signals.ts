/**
 * 分时做T交易辅助信号引擎
 *
 * 基于 1 分钟分时 K 线，识别日内做 T 的最佳买卖点：
 * - B 买点（BUY）：相对低位 + 止跌企稳形态 + 短期技术指标买入确认
 * - S 卖点（SELL）：相对高位 + 滞涨回落形态 + 短期技术指标卖出确认
 *
 * 每个信号附带 1-10 强度评分、判断依据（指标数值/量能/位置）与关键指标快照，
 * 并支持历史信号回测（信号后 N 根 K 线的收益统计）。
 *
 * 字母约定遵循同花顺口径：B = Buy 买点，S = Sell 卖点。
 */

import type { KLineBar } from '../api/kline';
import { T0_GRID_FRACTION, isLateSessionTime } from './t0Shared';

export type T0Direction = 'BUY' | 'SELL';

/** 做T信号可调参数（默认值贴合 A 股分时经验） */
export interface T0SignalParams {
  /** RSI 周期 */
  rsiPeriod: number;
  /** 超卖阈值（低于此值且回升 → 买入确认） */
  rsiOversold: number;
  /** 超买阈值（高于此值且回落 → 卖出确认） */
  rsiOverbought: number;
  /** 日内高低区间低位阈值（%）低于此值视为相对低位 */
  dayPosLowPct: number;
  /** 日内高低区间高位阈值（%）高于此值视为相对高位 */
  dayPosHighPct: number;
  /** 放量倍数（成交量 / 前5均量） */
  volSurgeRatio: number;
  /** 信号最低评分（1-10，低于此分不输出） */
  minScore: number;
  /** 同方向信号冷却间隔（根） */
  cooldownBars: number;
  /** 形态判定回看窗口（根） */
  lookback: number;
  /** 最少K线数（不足不计算） */
  minBars: number;
}

export const DEFAULT_T0_SIGNAL_PARAMS: T0SignalParams = {
  rsiPeriod: 6,
  rsiOversold: 30,
  rsiOverbought: 70,
  dayPosLowPct: 40,
  dayPosHighPct: 60,
  volSurgeRatio: 1.3,
  minScore: 6,
  cooldownBars: 5,
  lookback: 5,
  minBars: 20,
};

/** 信号关键指标快照（供依据展示与调试） */
export interface T0SignalIndicators {
  rsi: number;
  macdHist: number;
  macdHistPrev: number;
  vwap: number;
  /** 日内高低区间位置（0-100，越小越接近日内低点） */
  dayPosPct: number;
  /** 成交量 / 前5均量 */
  volRatio: number;
  /** 相对上一根涨跌幅（%） */
  changePct: number;
}

export interface T0TradeSignal {
  /** 图表时间（与 K 线 time 一致） */
  time: number | string;
  /** 交易日 YYYY-MM-DD */
  dateKey: string;
  type: T0Direction;
  /** 强度评分 1-10 */
  score: number;
  /** 信号价格 */
  price: number;
  /** 触发时 VWAP */
  vwap: number;
  /** 是否为预测K线上的前瞻信号（未发生，供预提醒） */
  isPredicted?: boolean;
  indicators: T0SignalIndicators;
  /** 判断依据（中文，含指标数值） */
  reasons: string[];
}

type BarLike = {
  time?: number | string;
  date?: number | string;
  open?: number;
  high?: number;
  low?: number;
  close?: number;
  volume?: number;
  /** 调用方标记：该根K线来自预测数据（用于输出前瞻信号） */
  _pred?: boolean;
};

/** 将 K 线时间统一为 { time, dateKey } */
function barTime(b: BarLike): { time: number | string; dateKey: string } {
  const raw = b.time ?? b.date;
  if (typeof raw === 'number' && Number.isFinite(raw)) {
    // Unix 秒（+08:00 归一化）：转上海时区日期
    const d = new Date((raw + 8 * 3600) * 1000);
    const pad = (n: number) => String(n).padStart(2, '0');
    const dateKey = `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
    return { time: raw, dateKey };
  }
  const s = String(raw ?? '');
  return { time: s, dateKey: s.substring(0, 10) };
}

/** Wilder 平滑 RSI */
function calcRsiSeries(closes: number[], period: number): number[] {
  const rsi: number[] = new Array(closes.length).fill(50);
  if (closes.length <= period) return rsi;
  let avgUp = 0;
  let avgDown = 0;
  for (let i = 1; i <= period; i++) {
    const ch = closes[i] - closes[i - 1];
    if (ch > 0) avgUp += ch; else avgDown -= ch;
  }
  avgUp /= period;
  avgDown /= period;
  const rs0 = avgDown === 0 ? (avgUp === 0 ? 1 : 100) : avgUp / avgDown;
  rsi[period] = avgDown === 0 ? (avgUp === 0 ? 50 : 100) : 100 - 100 / (1 + rs0);
  for (let i = period + 1; i < closes.length; i++) {
    const ch = closes[i] - closes[i - 1];
    const up = ch > 0 ? ch : 0;
    const down = ch < 0 ? -ch : 0;
    avgUp = (avgUp * (period - 1) + up) / period;
    avgDown = (avgDown * (period - 1) + down) / period;
    const rs = avgDown === 0 ? (avgUp === 0 ? 1 : 100) : avgUp / avgDown;
    rsi[i] = avgDown === 0 ? (avgUp === 0 ? 50 : 100) : 100 - 100 / (1 + rs);
  }
  return rsi;
}

function ema(values: number[], period: number): number[] {
  const out: number[] = new Array(values.length).fill(NaN);
  if (values.length === 0) return out;
  const k = 2 / (period + 1);
  out[0] = values[0];
  for (let i = 1; i < values.length; i++) {
    out[i] = values[i] * k + out[i - 1] * (1 - k);
  }
  return out;
}

/** 计算 MACD hist 序列（12/26/9） */
function calcMacdHist(closes: number[]): number[] {
  const fast = ema(closes, 12);
  const slow = ema(closes, 26);
  const dif = closes.map((_, i) => fast[i] - slow[i]);
  const dea = ema(dif.map((v) => (Number.isNaN(v) ? 0 : v)), 9);
  return dif.map((v, i) => (v - dea[i]) * 2);
}

interface SignalCtx {
  times: Array<{ time: number | string; dateKey: string }>;
  closes: number[];
  highs: number[];
  lows: number[];
  opens: number[];
  vols: number[];
  rsi: number[];
  macdHist: number[];
  vwap: number[];
  dayHigh: number[];
  dayLow: number[];
}

/** 预计算全量指标序列（RSI/MACD/VWAP/日内区间），供信号主循环与实时状态共用同一口径 */
function buildSignalCtx(bars: BarLike[], params: T0SignalParams): SignalCtx {
  const times = bars.map(barTime);
  const closes = bars.map((b) => Number(b.close ?? 0));
  const highs = bars.map((b) => Number(b.high ?? 0));
  const lows = bars.map((b) => Number(b.low ?? 0));
  const opens = bars.map((b) => Number(b.open ?? 0));
  const vols = bars.map((b) => Number(b.volume ?? 0));
  const rsi = calcRsiSeries(closes, params.rsiPeriod);
  const macdHist = calcMacdHist(closes);

  // 按交易日独立累计 VWAP 与日内高低区间
  const vwap: number[] = new Array(bars.length).fill(0);
  const dayHigh: number[] = new Array(bars.length).fill(0);
  const dayLow: number[] = new Array(bars.length).fill(0);
  let cumVol = 0;
  let cumAmount = 0;
  let curHigh = -Infinity;
  let curLow = Infinity;
  let curDay = '';
  for (let i = 0; i < bars.length; i++) {
    const day = times[i].dateKey;
    if (day !== curDay) {
      curDay = day;
      cumVol = 0;
      cumAmount = 0;
      curHigh = -Infinity;
      curLow = Infinity;
    }
    const vol = vols[i];
    cumVol += vol;
    cumAmount += closes[i] * vol;
    vwap[i] = cumVol > 0 ? cumAmount / cumVol : closes[i];
    curHigh = Math.max(curHigh, highs[i]);
    curLow = Math.min(curLow, lows[i]);
    dayHigh[i] = curHigh;
    dayLow[i] = curLow;
  }
  return { times, closes, highs, lows, opens, vols, rsi, macdHist, vwap, dayHigh, dayLow };
}

interface BarEval {
  inLowZone: boolean;
  inHighZone: boolean;
  buyHits: number;
  buyIndHits: number;
  sellHits: number;
  sellIndHits: number;
  dayPosPct: number;
  volRatio: number;
  changePct: number;
  volBuy: boolean;
  volSell: boolean;
  buyReasons: string[];
  sellReasons: string[];
}

/** 对单根K线做 B/S 条件判定（信号主循环与实时状态共用） */
function evaluateBar(ctx: SignalCtx, i: number, params: T0SignalParams): BarEval {
  const { closes, highs, lows, opens, vols, rsi, macdHist, vwap, dayHigh, dayLow } = ctx;
  const close = closes[i];
  const high = highs[i];
  const low = lows[i];
  const open = opens[i];
  const range = Math.max(high - low, 1e-9);
  const dayPosPct = dayHigh[i] > dayLow[i]
    ? ((close - dayLow[i]) / (dayHigh[i] - dayLow[i])) * 100
    : 50;
  const volRatio = (() => {
    const from = Math.max(0, i - 5);
    let sum = 0;
    for (let j = from; j < i; j++) sum += vols[j];
    const avg = sum / Math.max(1, i - from);
    return avg > 0 ? vols[i] / avg : 1;
  })();
  const changePct = i > 0 && closes[i - 1] > 0
    ? ((close - closes[i - 1]) / closes[i - 1]) * 100
    : 0;

  const r = rsi[i];
  const rPrev = rsi[i - 1];
  const hist = macdHist[i];
  const histPrev = macdHist[i - 1];
  const vw = vwap[i];
  const vwPrev = vwap[i - 1];

  const lookFrom = Math.max(0, i - params.lookback);
  let minLow = Infinity;
  let maxHigh = -Infinity;
  for (let j = lookFrom; j < i; j++) {
    minLow = Math.min(minLow, lows[j]);
    maxHigh = Math.max(maxHigh, highs[j]);
  }

  const inLowZone = dayPosPct <= params.dayPosLowPct;
  const stabilization = [
    minLow !== Infinity && low >= minLow,                          // 低点不再创新低
    i > 0 && close > closes[i - 1],                                // 价格回升
    (Math.min(open || close, close) - low) / range >= 0.5,         // 长下影锤子线
  ];
  const indicatorBuy = [
    r < params.rsiOversold && r > rPrev,                           // 超卖回升
    hist < 0 && hist > histPrev,                                   // MACD 绿柱缩短
    i > 0 && close > vw && closes[i - 1] <= vwPrev,                // 上穿均价线
  ];

  const inHighZone = dayPosPct >= params.dayPosHighPct;
  const stagnation = [
    maxHigh !== -Infinity && high <= maxHigh,                      // 高点不创新高
    i > 0 && close < closes[i - 1],                                // 价格回落
    (high - Math.max(open || close, close)) / range >= 0.5,        // 长上影射击之星
  ];
  const indicatorSell = [
    r > params.rsiOverbought && r < rPrev,                         // 超买回落
    hist > 0 && hist < histPrev,                                   // MACD 红柱缩短
    i > 0 && close < vw && closes[i - 1] >= vwPrev,                // 跌破均价线
  ];

  const buyReasons: string[] = [];
  const sellReasons: string[] = [];
  if (inLowZone) buyReasons.push(`日内低位区间 ${dayPosPct.toFixed(0)}%`);
  if (stabilization[0]) buyReasons.push('低点不再创新低');
  if (stabilization[1]) buyReasons.push(`止跌回升 +${changePct.toFixed(2)}%`);
  if (stabilization[2]) buyReasons.push('长下影锤子线企稳');
  if (indicatorBuy[0]) buyReasons.push(`RSI${params.rsiPeriod} ${r.toFixed(1)} 超卖回升`);
  if (indicatorBuy[1]) buyReasons.push(`MACD绿柱缩短 ${histPrev.toFixed(3)}→${hist.toFixed(3)}`);
  if (indicatorBuy[2]) buyReasons.push('站上均价线 VWAP');

  if (inHighZone) sellReasons.push(`日内高位区间 ${dayPosPct.toFixed(0)}%`);
  if (stagnation[0]) sellReasons.push('高点不创新高');
  if (stagnation[1]) sellReasons.push(`滞涨回落 ${changePct.toFixed(2)}%`);
  if (stagnation[2]) sellReasons.push('长上影射击之星');
  if (indicatorSell[0]) sellReasons.push(`RSI${params.rsiPeriod} ${r.toFixed(1)} 超买回落`);
  if (indicatorSell[1]) sellReasons.push(`MACD红柱缩短 ${histPrev.toFixed(3)}→${hist.toFixed(3)}`);
  if (indicatorSell[2]) sellReasons.push('跌破均价线 VWAP');

  return {
    inLowZone,
    inHighZone,
    buyHits: stabilization.filter(Boolean).length,
    buyIndHits: indicatorBuy.filter(Boolean).length,
    sellHits: stagnation.filter(Boolean).length,
    sellIndHits: indicatorSell.filter(Boolean).length,
    dayPosPct,
    volRatio,
    changePct,
    volBuy: volRatio >= params.volSurgeRatio || volRatio <= 0.8,
    volSell: volRatio >= params.volSurgeRatio && Math.abs(changePct) < 0.3,
    buyReasons,
    sellReasons,
  };
}

/** 信号评分：基础分 3 + 形态命中 + 指标命中 + 量能加成，截断到 1-10 */
function scoreOf(base: number, hits: number, indHits: number, volBonus: boolean): number {
  return Math.max(1, Math.min(10, base + Math.min(hits, 3) + Math.min(indHits, 3) + (volBonus ? 1 : 0)));
}

/**
 * 分时做T信号主计算。
 * @param bars 1 分钟分时 K 线（按时间升序，可含多天，按交易日独立计算指标）
 * @param params 信号参数
 */
export function calcIntradayT0Signals(
  bars: BarLike[],
  params: T0SignalParams = DEFAULT_T0_SIGNAL_PARAMS,
): T0TradeSignal[] {
  if (!bars || bars.length < params.minBars) return [];

  const ctx = buildSignalCtx(bars, params);
  const { times, closes } = ctx;
  const signals: T0TradeSignal[] = [];
  let lastBuyIdx = -Infinity;
  let lastSellIdx = -Infinity;

  for (let i = params.minBars; i < bars.length; i++) {
    const close = closes[i];
    if (close <= 0 || ctx.highs[i] <= 0) continue;

    const ev = evaluateBar(ctx, i, params);

    // ── B 买点：相对低位 + 止跌企稳 + 指标确认 ──────────────────────────
    if (ev.inLowZone && ev.buyHits >= 1 && ev.buyIndHits >= 1) {
      const score = scoreOf(3, ev.buyHits, ev.buyIndHits, ev.volBuy);
      if (score >= params.minScore && i - lastBuyIdx >= params.cooldownBars) {
        const reasons = [...ev.buyReasons];
        if (ev.volRatio >= params.volSurgeRatio) reasons.push(`放量 量比${ev.volRatio.toFixed(1)}`);
        else if (ev.volRatio <= 0.8) reasons.push(`缩量止跌 量比${ev.volRatio.toFixed(1)}`);
        signals.push({
          time: times[i].time,
          dateKey: times[i].dateKey,
          type: 'BUY',
          score,
          price: close,
          vwap: ctx.vwap[i],
          isPredicted: bars[i]._pred === true,
          indicators: {
            rsi: ctx.rsi[i], macdHist: ctx.macdHist[i], macdHistPrev: ctx.macdHist[i - 1],
            vwap: ctx.vwap[i], dayPosPct: ev.dayPosPct, volRatio: ev.volRatio, changePct: ev.changePct,
          },
          reasons,
        });
        lastBuyIdx = i;
        continue;
      }
    }

    // ── S 卖点：相对高位 + 滞涨回落 + 指标确认 ──────────────────────────
    if (ev.inHighZone && ev.sellHits >= 1 && ev.sellIndHits >= 1) {
      const score = scoreOf(3, ev.sellHits, ev.sellIndHits, ev.volSell);
      if (score >= params.minScore && i - lastSellIdx >= params.cooldownBars) {
        const reasons = [...ev.sellReasons];
        if (ev.volSell) reasons.push(`放量滞涨 量比${ev.volRatio.toFixed(1)}`);
        signals.push({
          time: times[i].time,
          dateKey: times[i].dateKey,
          type: 'SELL',
          score,
          price: close,
          vwap: ctx.vwap[i],
          isPredicted: bars[i]._pred === true,
          indicators: {
            rsi: ctx.rsi[i], macdHist: ctx.macdHist[i], macdHistPrev: ctx.macdHist[i - 1],
            vwap: ctx.vwap[i], dayPosPct: ev.dayPosPct, volRatio: ev.volRatio, changePct: ev.changePct,
          },
          reasons,
        });
        lastSellIdx = i;
      }
    }
  }

  return signals;
}

// ─── 历史信号回测 ─────────────────────────────────────────────────────────

export interface T0BacktestStat {
  count: number;
  /** 信号后 N 根收益为正的比例（0-100） */
  winRate: number;
  /** 平均收益（%） */
  avgReturnPct: number;
  bestPct: number;
  worstPct: number;
}

export interface T0BacktestResult {
  buy: T0BacktestStat;
  sell: T0BacktestStat;
  total: T0BacktestStat;
  /** 回测前向验证根数 */
  forwardBars: number;
  /** 覆盖交易日数 */
  days: number;
  dayKeys: string[];
}

function emptyStat(): T0BacktestStat {
  return { count: 0, winRate: 0, avgReturnPct: 0, bestPct: 0, worstPct: 0 };
}

/**
 * 历史信号回测：对每个信号，统计其后 forwardBars 根 K 线的收益（做T方向判定：
 * 买点看后 N 根涨幅为正视为胜，卖点看后 N 根跌幅为负视为胜）。
 */
export function backtestIntradayT0Signals(
  bars: BarLike[],
  params: T0SignalParams = DEFAULT_T0_SIGNAL_PARAMS,
  forwardBars = 5,
): T0BacktestResult {
  const result: T0BacktestResult = {
    buy: emptyStat(), sell: emptyStat(), total: emptyStat(),
    forwardBars, days: 0, dayKeys: [],
  };
  if (!bars || bars.length < params.minBars) return result;

  const dayKeys = Array.from(new Set(bars.map((b) => barTime(b).dateKey))).sort();
  result.dayKeys = dayKeys;
  result.days = dayKeys.length;
  const closes = bars.map((b) => Number(b.close ?? 0));
  const signals = calcIntradayT0Signals(bars, params);

  const collect = (sigs: T0TradeSignal[]): T0BacktestStat => {
    const stat = emptyStat();
    if (sigs.length === 0) return stat;
    let wins = 0;
    let sum = 0;
    let best = -Infinity;
    let worst = Infinity;
    for (const sig of sigs) {
      const idx = bars.findIndex((b) => String(b.time ?? b.date) === String(sig.time));
      if (idx < 0 || idx + forwardBars >= bars.length) continue;
      const exitClose = closes[idx + forwardBars];
      if (exitClose <= 0) continue;
      const raw = ((exitClose - sig.price) / sig.price) * 100;
      // 买点：涨为正收益；卖点：跌为正收益
      const pnl = sig.type === 'BUY' ? raw : -raw;
      if (pnl > 0) wins++;
      sum += pnl;
      best = Math.max(best, pnl);
      worst = Math.min(worst, pnl);
      stat.count++;
    }
    if (stat.count > 0) {
      stat.winRate = (wins / stat.count) * 100;
      stat.avgReturnPct = sum / stat.count;
      stat.bestPct = best;
      stat.worstPct = worst;
    }
    return stat;
  };

  result.buy = collect(signals.filter((s) => s.type === 'BUY'));
  result.sell = collect(signals.filter((s) => s.type === 'SELL'));
  result.total = collect(signals);
  return result;
}

// ─── 实时动态状态与预测K线前瞻信号 ────────────────────────────────────────

export interface T0LiveStatus {
  /** 当前实时操作建议：B=可低吸 / S=可高抛 / WAIT=观望 */
  action: 'B' | 'S' | 'WAIT';
  /** 强度评分（WAIT 时为 0） */
  score: number;
  /** 最新价 */
  price: number;
  /** 判断依据（中文，含指标数值） */
  reasons: string[];
  /** 参考价位（B=日内支撑 / S=日内压力 / WAIT=均价线） */
  refPrice: number | null;
  refLabel: string;
  /** 日内区间位置 0-100（越小越接近日内低点，越大越接近日内高点） */
  dayPosPct: number;
  /** 日内最低价（截至当前） */
  dayLow: number;
  /** 日内最高价（截至当前） */
  dayHigh: number;
  /** 当前均价线 VWAP */
  vwap: number;
}

/**
 * 实时动态状态：基于最新K线（含实时价更新）判定当前是否已满足 B/S 操作条件。
 * 与 calcIntradayT0Signals 完全同口径，行情每 3s 刷新即更新，
 * 实现"动态提示而非K线走完后报结果"。
 */
export function getT0LiveStatus(
  bars: BarLike[],
  params: T0SignalParams = DEFAULT_T0_SIGNAL_PARAMS,
): T0LiveStatus | null {
  if (!bars || bars.length < params.minBars) return null;
  const ctx = buildSignalCtx(bars, params);
  const i = bars.length - 1;
  const close = ctx.closes[i];
  if (close <= 0 || ctx.highs[i] <= 0) return null;

  const ev = evaluateBar(ctx, i, params);

  if (ev.inLowZone && ev.buyHits >= 1 && ev.buyIndHits >= 1) {
    const reasons = [...ev.buyReasons];
    if (ev.volRatio >= params.volSurgeRatio) reasons.push(`放量 量比${ev.volRatio.toFixed(1)}`);
    else if (ev.volRatio <= 0.8) reasons.push(`缩量止跌 量比${ev.volRatio.toFixed(1)}`);
    return {
      action: 'B',
      score: scoreOf(3, ev.buyHits, ev.buyIndHits, ev.volBuy),
      price: close,
      reasons,
      refPrice: ctx.dayLow[i],
      refLabel: '日内支撑',
      dayPosPct: ev.dayPosPct,
      dayLow: ctx.dayLow[i],
      dayHigh: ctx.dayHigh[i],
      vwap: ctx.vwap[i],
    };
  }

  if (ev.inHighZone && ev.sellHits >= 1 && ev.sellIndHits >= 1) {
    const reasons = [...ev.sellReasons];
    if (ev.volSell) reasons.push(`放量滞涨 量比${ev.volRatio.toFixed(1)}`);
    return {
      action: 'S',
      score: scoreOf(3, ev.sellHits, ev.sellIndHits, ev.volSell),
      price: close,
      reasons,
      refPrice: ctx.dayHigh[i],
      refLabel: '日内压力',
      dayPosPct: ev.dayPosPct,
      dayLow: ctx.dayLow[i],
      dayHigh: ctx.dayHigh[i],
      vwap: ctx.vwap[i],
    };
  }

  return {
    action: 'WAIT',
    score: 0,
    price: close,
    reasons: ev.inLowZone
      ? ['处于日内低位区间，等待止跌企稳信号']
      : ev.inHighZone
        ? ['处于日内高位区间，等待滞涨回落信号']
        : ['暂无买卖条件，观望为主'],
    refPrice: ctx.vwap[i],
    refLabel: '均价线',
    dayPosPct: ev.dayPosPct,
    dayLow: ctx.dayLow[i],
    dayHigh: ctx.dayHigh[i],
    vwap: ctx.vwap[i],
  };
}

/**
 * 预测K线前瞻信号：历史 + 预测K线拼接计算，输出预测区间的 B/S 点位。
 * 预测K线来自 Kronos 模型（日线），信号在虚线预测区标注"预B/预S"，
 * 配合到价提醒在行情推进到触发价位时提示可操作。
 */
export function findPredictedT0Signals(
  histBars: BarLike[],
  predBars: BarLike[],
  params: T0SignalParams = DEFAULT_T0_SIGNAL_PARAMS,
): { predicted: T0TradeSignal[]; all: T0TradeSignal[] } {
  if (!predBars || predBars.length === 0) return { predicted: [], all: [] };
  const marked = predBars.map((b) => ({ ...b, _pred: true }));
  const all = calcIntradayT0Signals([...(histBars ?? []), ...marked], params);
  return { predicted: all.filter((s) => s.isPredicted), all };
}

// ─── 网格口诀引擎（原 utils/t0Strategy.ts 并入，统一分时引擎单一入口）────────

export type T0SignalType =
  | 'HOLD'        // 日内窄幅震荡 (暂无做T空间)
  | 'SELL_T'      // 高抛减仓 (向上偏离5格)
  | 'BUY_T'       // 低位承接 (向下偏离5格)
  | 'WATCH_SPIKE' // 五格急冲，先稳住观察 (快速拉升防洗盘)
  | 'BACK_VWAP';  // 回落均线再买入/卖出 (靠近黄线)

export interface T0Signal {
  date: string;
  type: T0SignalType;
  desc: string;
  whiteVal: number; // 现价
  yellowVal: number; // 均价(VWAP)
  /** 现价偏离黄线格数（正=上偏），用于评分与提示 */
  gridsFromVwap?: number;
  /** 现价偏离 0 轴（昨收）格数（正=上涨） */
  gridsFromAxis?: number;
  /** 当前 VWAP 值 */
  vwap?: number;
  /** 是否处于尾盘纪律时段（14:40 后禁开新T仓） */
  isLateSession?: boolean;
}

export interface T0StrategyResult {
  signals: T0Signal[];
  currentStatus: T0SignalType;
  currentDesc: string;
}

/**
 * 网格口诀 T+0 决策算法（原 t0Strategy.calcT0Signals，行为不变）
 * @param bars 1min K线数据
 * @param preClose 昨收价 (0轴基准)
 * @param gridPct 一格的百分比定义，默认 0.5% (0.005)
 */
export function calcT0Signals(bars: KLineBar[], preClose: number, gridPct: number = T0_GRID_FRACTION): T0StrategyResult {
  const signals: T0Signal[] = [];
  const n = bars.length;
  if (n === 0 || preClose <= 0) {
    return { signals, currentStatus: 'HOLD', currentDesc: '无数据或缺少昨收价基准' };
  }

  const gridValue = preClose * gridPct; // 1格的绝对价值

  let cumVol = 0;
  let cumAmount = 0;

  // 滑动量窗：O(1) 均量更新，替代逐点内层 O(5) 循环
  let volSum5 = 0;
  let volLen5 = 0;

  let currentStatus: T0SignalType = 'HOLD';
  let currentDesc: string = '数据计算中...';

  for (let i = 0; i < n; i++) {
    const bar = bars[i];
    const close = bar.close;
    const vol = bar.volume || 0;

    if (close == null) continue;

    cumVol += vol;
    cumAmount += close * vol;
    const vwap = cumVol > 0 ? cumAmount / cumVol : close; // 黄线

    const diffFromVwap = close - vwap; // 白线与黄线的差值
    const diffFromAxis = close - preClose; // 白线与0轴的差值

    const gridsFromVwap = diffFromVwap / gridValue;
    const gridsFromAxis = diffFromAxis / gridValue;

    if (i < 5) {
      volSum5 += vol;
      volLen5 = Math.min(5, volLen5 + 1);
      currentStatus = 'HOLD';
      currentDesc = '早盘波动期，日内暂无T点 (观望)';
      continue;
    }

    // 计算斜率（急冲判定），取前3分钟的价格差，并加入放量校验
    let isSpike = false;
    if (i >= 3) {
      const prev3Close = bars[i - 3].close;
      if (prev3Close != null) {
        const spikeGrids = (close - prev3Close) / gridValue;

        // 滑动窗口均量：最近 5 根（不含当前）的平均成交量
        const avgVol5 = volLen5 > 0 ? volSum5 / volLen5 : 0;
        const isVolumeSpike = vol > avgVol5 * 1.5;

        if (spikeGrids >= 3 && isVolumeSpike) { // 3分钟内急拉超过3格 且 显著放量
          isSpike = true;
        }
      }
    }
    // 当前根计算完毕后并入量窗，保持窗口 = [max(0,i-5), i)
    volSum5 += vol;
    volLen5 = Math.min(5, volLen5 + 1);
    if (volLen5 > 5) {
      volSum5 -= bars[i - 5].volume || 0;
      volLen5 = 5;
    }

    let sigType: T0SignalType = 'HOLD';
    let sigDesc = '日内上下空间有限，暂无做T空间';

    if (Math.abs(gridsFromVwap) <= 3) {
      // 窄幅震荡，靠近黄线
      sigType = 'HOLD';
      sigDesc = '黄白线3格内横盘，日内暂无做T空间';

      // 如果之前是偏离状态，现在回落到均线附近，提示机会
      if (signals.length > 0) {
        const lastSig = signals[signals.length - 1];
        if ((lastSig.type === 'SELL_T' || lastSig.type === 'WATCH_SPIKE') && diffFromVwap < gridValue) {
          sigType = 'BACK_VWAP';
          sigDesc = '回落均线再买入 (纪律执行，减少追高)';
        } else if (lastSig.type === 'BUY_T' && diffFromVwap > -gridValue) {
          sigType = 'BACK_VWAP';
          sigDesc = '反弹靠近黄线，T仓卖出机会';
        }
      }
    } else {
      // 偏离超3格，判断是向上还是向下，以及距离0轴距离
      if (gridsFromVwap > 3 && gridsFromAxis > 5) {
        if (isSpike) {
          sigType = 'WATCH_SPIKE';
          sigDesc = '五格急冲，先稳住观察 (小心主力洗盘，避免卖飞)';
        } else {
          sigType = 'SELL_T';
          sigDesc = '高位减仓机会 (向上偏离5格，建议卖出，等回踩接回)';
        }
      } else if (gridsFromVwap < -3 && gridsFromAxis < -5) {
        sigType = 'BUY_T';
        sigDesc = '低位承接机会 (向下偏离5格，建议买入，等反弹卖出)';
      }
    }

    // 尾盘纪律：14:40 后禁止新开 T 仓（只减不加，避免隔夜风险）
    const lateSession = isLateSessionTime(bar.date);
    if (lateSession && sigType === 'BUY_T') {
      sigType = 'HOLD';
      sigDesc = '尾盘纪律（14:40后禁开新T仓）：只减不加，等待下一交易日低吸机会';
    }

    currentStatus = sigType;
    currentDesc = sigDesc;

    // 只有状态改变，或者遇到急冲等关键点才记录 Marker（避免每分钟都在图上画点）
    if (signals.length === 0 || signals[signals.length - 1].type !== sigType || isSpike) {
      // 过滤掉连续相同的 HOLD
      if (!(signals.length > 0 && signals[signals.length - 1].type === 'HOLD' && sigType === 'HOLD')) {
        signals.push({
          date: bar.date,
          type: sigType,
          desc: sigDesc,
          whiteVal: close,
          yellowVal: vwap,
          gridsFromVwap,
          gridsFromAxis,
          vwap,
          isLateSession: lateSession,
        });
      }
    }
  }

  return { signals, currentStatus, currentDesc };
}
