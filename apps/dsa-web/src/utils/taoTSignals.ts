/**
 * 做T系统信号计算（优化版）
 *
 * 六句口诀：
 * ①三线齐上，中轨建仓，上轨减仓
 * ②三线走平，下轨低吸，上轨高抛
 * ③三线齐跌，下轨博弈，中轨止盈
 * ④三线开口向上，大行情启动在即
 * ⑤三线持续收口，方向未明，静观其变
 * ⑥三线开口向下，果断离场，保住本金
 */

import type { KLineBar } from '../api/kline';

export type TaoTSignalType =
  | 'taot_entry'   // 入场（建仓/低吸/博弈/启动）
  | 'taot_exit';   // 离场（减仓/高抛/止盈/果断离场）

export interface TaoTSignal {
  date: string;
  type: TaoTSignalType;
  rule: TaoTRule;
  label: string;
  desc: string;
}

export type TaoTRule =
  | 'all_up'        // 三线齐上
  | 'all_flat'      // 三线走平
  | 'all_down'      // 三线齐跌
  | 'open_up'       // 三线开口向上
  | 'open_down';    // 三线开口向下

// ─── 核心指标计算 ─────────────────────────────────────────────────────────────

function calcStd(values: number[]): number {
  if (values.length === 0) return 0;
  const mean = values.reduce((a, b) => a + b, 0) / values.length;
  const variance = values.reduce((a, b) => a + (b - mean) ** 2, 0) / values.length;
  return Math.sqrt(variance);
}

interface BB {
  upper: number;
  middle: number; // MA20
  lower: number;
  std: number;    // 20期标准差（波动率度量）
  width: number;  // 上下轨宽度
}

function calcBB(bars: KLineBar[], idx: number, period = 20, mult = 2): BB | null {
  if (idx < period - 1) return null;
  const slice = bars.slice(idx - period + 1, idx + 1);
  const closes = slice.map((b) => b.close ?? 0);
  const ma20 = bars[idx].ma20;
  if (!ma20) return null;
  const std = calcStd(closes);
  const upper = ma20 + mult * std;
  const lower = ma20 - mult * std;
  return { upper, middle: ma20, lower, std, width: upper - lower };
}

// ─── 状态研判 ─────────────────────────────────────────────────────────

interface TrendState {
  allUp: boolean;
  allDown: boolean;
  allFlat: boolean;
  alignedUp: boolean;
  alignedDown: boolean;
  spread: number;
}

/** 
 * 基于动态波动率（std）的趋势判定 
 */
function classifyState(bar: KLineBar, prev: KLineBar, std: number): TrendState | null {
  const { ma5, ma10, ma20 } = bar;
  const { ma5: pm5, ma10: pm10, ma20: pm20 } = prev;
  if (!ma5 || !ma10 || !ma20 || !pm5 || !pm10 || !pm20 || !bar.close) return null;

  // 使用当前波动率的 8% 作为斜率阈值，若波动极小则保底用价格的 0.1%
  const threshold = std > 0 ? std * 0.08 : bar.close * 0.001;

  const slope5 = ma5 - pm5;
  const slope10 = ma10 - pm10;
  const slope20 = ma20 - pm20;

  const allUp = slope5 > threshold && slope10 > threshold && slope20 > threshold * 0.5;
  const allDown = slope5 < -threshold && slope10 < -threshold && slope20 < -threshold * 0.5;
  
  // 走平：各线斜率都在较小范围内波动
  const allFlat = Math.abs(slope5) < threshold * 2.5 && 
                  Math.abs(slope10) < threshold * 2 && 
                  Math.abs(slope20) < threshold * 1.5;

  const alignedUp = ma5 > ma10 && ma10 > ma20;
  const alignedDown = ma5 < ma10 && ma10 < ma20;
  const spread = ma5 - ma20;

  return { allUp, allDown, allFlat, alignedUp, alignedDown, spread };
}

// ─── 主计算函数 ──────────────────────────────────────────────────────────

export function calcTaoTSignals(bars: KLineBar[]): TaoTSignal[] {
  const signals: TaoTSignal[] = [];
  const n = bars.length;
  if (n < 22) return signals;

  // 如果数据中缺少 MA，则进行动态补充（预测面板的 historicalData 可能仅含基础 OHLC）
  if (bars[bars.length - 1].ma20 === undefined) {
    for (let i = 0; i < n; i++) {
      const calc = (period: number) => {
        if (i < period - 1) return undefined;
        let sum = 0;
        for (let j = 0; j < period; j++) sum += (bars[i - j]?.close ?? 0);
        return sum / period;
      };
      if (bars[i].ma5 === undefined) bars[i].ma5 = calc(5);
      if (bars[i].ma10 === undefined) bars[i].ma10 = calc(10);
      if (bars[i].ma20 === undefined) bars[i].ma20 = calc(20);
    }
  }

  // 记录已标记的类型，防止同一根K线出现冲突信号
  const markedDates = new Map<string, Set<TaoTSignalType>>();

  for (let i = 21; i < n; i++) {
    const bar = bars[i];
    const prev = bars[i - 1];
    const prev2 = bars[i - 2];
    if (!bar.close || !bar.high || !bar.low) continue;

    const bb = calcBB(bars, i);
    const prevBb = calcBB(bars, i - 1);
    if (!bb || !prevBb) continue;

    const state = classifyState(bar, prev, bb.std);
    const prevState = classifyState(prev, prev2, prevBb.std);
    if (!state || !prevState) continue;

    if (!markedDates.has(bar.date)) {
      markedDates.set(bar.date, new Set());
    }
    const dayMarks = markedDates.get(bar.date)!;

    const mark = (sig: TaoTSignal) => {
      // 一根 K 线原则上不建议同时出现相同方向的两个信号
      if (!dayMarks.has(sig.type)) {
        dayMarks.add(sig.type);
        signals.push(sig);
      }
    };

    const { allUp, allDown, allFlat, alignedUp, alignedDown, spread } = state;
    
    // 开口判定：布林带宽度扩大 > 4%，且 MA5 与 MA20 的距离在拉大
    const isExpanding = bb.width > prevBb.width * 1.04;

    // ④ 三线开口向上 → 大行情启动
    if (alignedUp && isExpanding && spread > prevState.spread * 1.05 && spread > 0) {
      mark({
        date: bar.date, type: 'taot_entry', rule: 'open_up',
        label: '启动', desc: '三线开口向上·启动信号',
      });
      continue; // 启动信号优先级高
    }

    // ⑥ 三线开口向下 → 果断离场
    if (alignedDown && isExpanding && spread < prevState.spread * 1.05 && spread < 0) {
      mark({
        date: bar.date, type: 'taot_exit', rule: 'open_down',
        label: '离场', desc: '三线开口向下·离场信号',
      });
      continue;
    }

    // ① 三线齐上 → 中轨建仓 / 上轨减仓
    if (allUp && alignedUp) {
      // 中轨建仓：回踩中轨(MA20)
      if (bar.low <= bb.middle * 1.008 && bar.close >= bb.middle * 0.99) {
        mark({
          date: bar.date, type: 'taot_entry', rule: 'all_up',
          label: '建仓', desc: '三线齐上·回踩中轨',
        });
      }
      // 上轨减仓：触及上轨(BB+2σ)
      if (bar.high >= bb.upper * 0.992) {
        mark({
          date: bar.date, type: 'taot_exit', rule: 'all_up',
          label: '减仓', desc: '三线齐上·触及上轨',
        });
      }
    }

    // ② 三线走平 → 下轨低吸 / 上轨高抛
    if (allFlat) {
      // 下轨低吸：触及下轨(BB-2σ)
      if (bar.low <= bb.lower * 1.008 && bar.close > bb.lower * 0.99) {
        mark({
          date: bar.date, type: 'taot_entry', rule: 'all_flat',
          label: '低吸', desc: '三线走平·触及下轨',
        });
      }
      // 上轨高抛：触及上轨(BB+2σ)
      if (bar.high >= bb.upper * 0.992) {
        mark({
          date: bar.date, type: 'taot_exit', rule: 'all_flat',
          label: '高抛', desc: '三线走平·触及上轨',
        });
      }
    }

    // ③ 三线齐跌 → 下轨博弈 / 中轨止盈
    if (allDown && alignedDown) {
      // 下轨博弈：超跌至下轨(风险高)
      if (bar.low <= bb.lower * 1.01) {
        mark({
          date: bar.date, type: 'taot_entry', rule: 'all_down',
          label: '博弈', desc: '三线齐跌·下轨博弈',
        });
      }
      // 中轨止盈：反弹触及中轨(MA20)
      if (bar.high >= bb.middle * 0.995 && bar.close < bb.middle * 1.01) {
        mark({
          date: bar.date, type: 'taot_exit', rule: 'all_down',
          label: '止盈', desc: '三线齐跌·反弹中轨止盈',
        });
      }
    }
  }

  return signals;
}
