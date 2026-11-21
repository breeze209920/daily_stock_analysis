/**
 * MA5 五大规则策略信号计算
 * 规则一：大阳线（涨幅≥5%）是主力进场信号，无大阳线禁止入场
 * 规则二：大阳线后回踩MA5不破 = 买点
 * 规则三：股价大幅远离MA5 = 减仓一半
 * 规则四：收盘跌破MA5 = 减仓一半
 * 规则五：连续3日跌破MA5 = 全部清仓
 */

import type { KLineBar } from '../api/kline';

export type SignalType =
  | 'big_yang'        // 大阳线（主力进场信号）
  | 'buy_point'       // 买点（回踩MA5不破）
  | 'half_sell'       // 减仓一半（远离MA5）
  | 'break_ma5'       // 跌破MA5警告
  | 'clear_all';      // 清仓信号（连续3日破MA5）

export interface BarSignal {
  date: string;
  type: SignalType;
  desc: string;
}

export type EntryStatus = 'allowed' | 'forbidden' | 'caution';

export interface MA5StrategyResult {
  signals: BarSignal[];
  entryStatus: EntryStatus;
  entryReason: string;
  hasBigYang: boolean;         // 近期是否有大阳线
  currentAboveMA5: boolean;    // 当前价格是否在MA5上方
  consecutiveBelowMA5: number; // 连续跌破MA5天数
  ma5BiasPct: number | null;   // 当前价格偏离MA5百分比
}

const BIG_YANG_PCT = 5;       // 大阳线涨幅阈值
const FAR_AWAY_PCT = 8;       // 远离MA5阈值
const LOOKBACK_DAYS = 60;     // 向前查找大阳线的窗口

/** 计算涨幅百分比 */
function calcPctChg(bar: KLineBar): number | null {
  if (bar.pctChg != null) return bar.pctChg;
  if (bar.open != null && bar.close != null && bar.open > 0) {
    return ((bar.close - bar.open) / bar.open) * 100;
  }
  return null;
}

/** 主计算函数 */
export function calcMA5Strategy(bars: KLineBar[]): MA5StrategyResult {
  const signals: BarSignal[] = [];
  const n = bars.length;
  if (n === 0) {
    return { signals, entryStatus: 'forbidden', entryReason: '无数据', hasBigYang: false, currentAboveMA5: false, consecutiveBelowMA5: 0, ma5BiasPct: null };
  }

  // 标记每根K线的大阳线
  const isBigYang: boolean[] = bars.map((b) => {
    const pct = calcPctChg(b);
    return pct != null && pct >= BIG_YANG_PCT && (b.close ?? 0) > (b.open ?? 0);
  });

  // 扫描信号
  for (let i = 1; i < n; i++) {
    const bar = bars[i];
    const prev = bars[i - 1];
    const ma5 = bar.ma5;
    const close = bar.close;
    const low = bar.low;

    if (ma5 == null || close == null) continue;

    // 规则一：大阳线标记
    if (isBigYang[i]) {
      const pct = calcPctChg(bar);
      signals.push({ date: bar.date, type: 'big_yang', desc: `大阳线 +${pct?.toFixed(1)}%，主力进场信号` });
    }

    // 规则二：买点 = 近期有大阳线 + 当日回踩MA5(low触碰或接近) + close在MA5上方
    const recentBigYang = isBigYang.slice(Math.max(0, i - 20), i).some(Boolean);
    const prevClose = prev.close;
    const prevMA5 = prev.ma5;
    if (
      recentBigYang &&
      close > ma5 &&
      low != null &&
      low <= ma5 * 1.02 &&
      prevClose != null &&
      prevMA5 != null &&
      prevClose < prevMA5 * 1.03 // 之前未大幅偏离
    ) {
      signals.push({ date: bar.date, type: 'buy_point', desc: '回踩MA5不破，绝佳买点' });
    }

    // 规则三：远离MA5 = 减仓一半
    const biasPct = ((close - ma5) / ma5) * 100;
    if (biasPct >= FAR_AWAY_PCT && !isBigYang[i]) {
      signals.push({ date: bar.date, type: 'half_sell', desc: `偏离MA5 +${biasPct.toFixed(1)}%，先减仓一半锁利` });
    }

    // 规则四：跌破MA5
    if (close < ma5 && (prev.close ?? ma5) >= (prev.ma5 ?? ma5)) {
      signals.push({ date: bar.date, type: 'break_ma5', desc: '收盘跌破MA5，减仓一半护本' });
    }

    // 规则五：连续3日跌破 = 清仓
    if (i >= 3) {
      const last3 = bars.slice(i - 2, i + 1);
      const allBelow = last3.every((b) => b.close != null && b.ma5 != null && b.close < b.ma5);
      if (allBelow) {
        // 避免重复：检查前一天是否已经触发过（i-1时的last3不全在下方）
        const prev3 = bars.slice(i - 3, i);
        const prevAllBelow = prev3.every((b) => b.close != null && b.ma5 != null && b.close < b.ma5);
        if (!prevAllBelow) {
          signals.push({ date: bar.date, type: 'clear_all', desc: '连续3日跌破MA5，全部清仓离场' });
        }
      }
    }
  }

  // ── 当前状态评估 ──
  const recent = bars.slice(-LOOKBACK_DAYS);
  // recent 长度 = min(n, LOOKBACK_DAYS)；不足 60 根时从 bars[0] 对齐，避免负索引导致恒为 false
  const hasBigYang = recent.some((_, i) => isBigYang[bars.length - recent.length + i]);
  const lastBar = bars[n - 1];
  const currentAboveMA5 = lastBar.close != null && lastBar.ma5 != null && lastBar.close > lastBar.ma5;
  const ma5BiasPct =
    lastBar.close != null && lastBar.ma5 != null && lastBar.ma5 > 0
      ? ((lastBar.close - lastBar.ma5) / lastBar.ma5) * 100
      : null;

  // 连续跌破天数
  let consecutiveBelowMA5 = 0;
  for (let i = n - 1; i >= 0; i--) {
    const b = bars[i];
    if (b.close != null && b.ma5 != null && b.close < b.ma5) {
      consecutiveBelowMA5++;
    } else {
      break;
    }
  }

  // 入场状态
  let entryStatus: EntryStatus;
  let entryReason: string;

  if (!hasBigYang) {
    entryStatus = 'forbidden';
    entryReason = '近期无大阳线，主力未进场，建议短线回避';
  } else if (consecutiveBelowMA5 >= 3) {
    entryStatus = 'forbidden';
    entryReason = `已连续${consecutiveBelowMA5}日跌破MA5，本轮上涨结束，建议短线回避`;
  } else if (!currentAboveMA5) {
    entryStatus = 'caution';
    entryReason = '当前跌破MA5，等待重新站回MA5上方再考虑入场';
  } else if (ma5BiasPct != null && ma5BiasPct >= FAR_AWAY_PCT) {
    entryStatus = 'caution';
    entryReason = `当前偏离MA5 +${ma5BiasPct.toFixed(1)}%，建议等待回踩MA5后买入`;
  } else {
    // 检查是否在买点附近
    const recentSignals = signals.slice(-10);
    const hasBuyPoint = recentSignals.some((s) => s.type === 'buy_point');
    if (hasBuyPoint) {
      entryStatus = 'allowed';
      entryReason = '回踩MA5不破，可以入场！';
    } else {
      entryStatus = 'allowed';
      entryReason = '站稳MA5上方，可以关注入场机会';
    }
  }

  return { signals, entryStatus, entryReason, hasBigYang, currentAboveMA5, consecutiveBelowMA5, ma5BiasPct };
}
