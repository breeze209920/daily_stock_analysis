/**
 * T+0 监控矩阵 单卡实时做T信号（确定性规则引擎）
 *
 * 基于 实时行情快照 + 卡片内滚动价格历史 计算每张卡片可执行的做T建议。
 * 规则与 t0Strategy.ts（分钟线）保持一致的口径：
 *   - 格子 = 昨收的 0.5%
 *   - 黄线(VWAP) = 累计成交额 / 累计成交量（快照无额量时用 OHLC 均价估计）
 *   - 上偏 5 格高抛、下偏 5 格低吸、3 格内管住双手
 */

import type { RealtimeQuote } from '../api/kline';

export type T0CardAction =
  | 'SELL_T'      // 高抛（向上偏离 5 格）
  | 'BUY_T'       // 低吸（向下偏离 5 格）
  | 'HOLD'        // 日内观望（黄白线 3 格内 / 空间极小）
  | 'WATCH_SPIKE' // 急冲观察（快速拉升防洗盘）
  | 'BACK_VWAP'   // 回落/反弹均价线（接回或 T 出）
  | 'NO_TRADE';   // 休市 / 无数据

export interface T0CardSignal {
  action: T0CardAction;
  /** 用户可见操作标签（高抛 / 低吸 / 管住双手 / 急冲观察 / 回落接回 / 休市观察） */
  label: string;
  /** 一句话判定理由 */
  reason: string;
  /** 做T可行性评分 0-100（越高越值得执行） */
  score: number;
  /** 日内均价（黄线），无数据时为 null */
  vwap: number | null;
  /** 白线偏离黄线格数（正=上偏） */
  gridsFromVwap: number;
  /** 白线偏离 0 轴格数（正=上涨） */
  gridsFromAxis: number;
  /** 操作提示：低吸/接回价 */
  entryHint: string | null;
  /** 操作提示：高抛/止盈价 */
  exitHint: string | null;
  /** 操作提示：止损/放弃接回价 */
  stopHint: string | null;
  /** 当日振幅（%） */
  amplitudePct: number;
  /** 量比 */
  volumeRatio: number;
}

/** 一格 = 昨收的 0.5% */
export const T0_GRID_PCT = 0.5;

const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value));

function estimateVwap(quote: RealtimeQuote): number | null {
  if (quote.amount && quote.volume && quote.amount > 0 && quote.volume > 0) {
    // 实时行情 volume 口径为「股」（与历史日线一致），VWAP = 成交额 / 成交量（元/股）
    return quote.amount / quote.volume;
  }
  const price = quote.price ?? 0;
  const open = quote.open ?? quote.prevClose ?? price;
  const high = quote.high ?? price;
  const low = quote.low ?? price;
  if (price <= 0 || open <= 0) return null;
  return (open + high + low + price) / 4;
}

/** 单根 K 线真实波幅（TR）代理：日内高低差与跳空口径取最大，用于动态止损 */
function estimateTr(quote: RealtimeQuote): number | null {
  const price = quote.price;
  const prevClose = quote.prevClose;
  const high = quote.high;
  const low = quote.low;
  if (!price || price <= 0 || !prevClose || prevClose <= 0) return null;
  const tr = Math.max(
    high && low ? high - low : 0,
    high ? Math.abs(high - prevClose) : 0,
    low ? Math.abs(low - prevClose) : 0,
  );
  return tr > 0 ? tr : null;
}

/** 最近 6 个采样点的价格斜率（格数），用于急冲识别 */
function recentSlopeGrids(historyPrices: number[], gridValue: number): number {
  if (historyPrices.length < 6 || gridValue <= 0) return 0;
  const recent = historyPrices.slice(-6);
  const first = recent[0];
  const last = recent[recent.length - 1];
  if (!first || first <= 0) return 0;
  return (last - first) / gridValue;
}

/** 波动率感知的动态止损提示：止损 = 现价 - max(n×TR, 最小百分比缓冲) */
function dynamicStopHint(
  price: number,
  quote: RealtimeQuote,
  trMultiplier: number,
  minPct: number,
): string {
  const tr = estimateTr(quote);
  const stop = tr != null
    ? price - Math.max(trMultiplier * tr, price * minPct)
    : price * (1 - minPct);
  return `日内防守：跌破 ${stop.toFixed(2)}（${tr != null ? `${trMultiplier}×ATR 动态` : `-${minPct * 100}%`}止损）止损T仓`;
}

export function calcT0WatchlistSignal(
  quote: RealtimeQuote,
  historyPrices: number[] = [],
): T0CardSignal {
  const price = quote.price;
  const prevClose = quote.prevClose;

  const base = {
    vwap: null as number | null,
    gridsFromVwap: 0,
    gridsFromAxis: 0,
    entryHint: null as string | null,
    exitHint: null as string | null,
    stopHint: null as string | null,
    amplitudePct: 0,
    volumeRatio: quote.volumeRatio ?? 0,
  };

  if (!price || price <= 0 || !prevClose || prevClose <= 0) {
    return {
      action: 'NO_TRADE',
      label: '无行情',
      reason: '缺少实时价格或昨收基准，暂无法给出做T信号',
      score: 0,
      ...base,
    };
  }

  const vwap = estimateVwap(quote);
  const gridValue = (prevClose * T0_GRID_PCT) / 100;
  const gridsFromVwap = vwap ? ((price - vwap) / vwap) * 100 / T0_GRID_PCT : 0;
  const changePct = quote.changePct ?? ((price - prevClose) / prevClose) * 100;
  const gridsFromAxis = changePct / T0_GRID_PCT;
  const amplitudePct =
    quote.high && quote.low && prevClose > 0
      ? ((quote.high - quote.low) / prevClose) * 100
      : 0;
  const volumeRatio = quote.volumeRatio ?? 0;
  const slopeGrids = recentSlopeGrids(historyPrices, gridValue);

  const enriched = {
    vwap,
    gridsFromVwap,
    gridsFromAxis,
    entryHint: null as string | null,
    exitHint: null as string | null,
    stopHint: null as string | null,
    amplitudePct,
    volumeRatio,
  };

  // ── 非交易时段：明确标记，不做盘中指令 ─────────────────────────────
  const phase = quote.marketPhase;
  if (!quote.isTrading || phase === 'non_trading' || phase === 'postmarket' || phase === 'premarket') {
    return {
      action: 'NO_TRADE',
      label: phase === 'postmarket' ? '已收盘' : '休市观察',
      reason:
        phase === 'postmarket'
          ? '已收盘：今日做T窗口关闭，统计结果并等待下一交易日机会'
          : phase === 'premarket'
            ? '盘前阶段：暂不操作，开盘后依据黄白线位置再决策'
            : '当前非交易时段，做T信号暂停',
      score: Math.round(clamp(50 - Math.abs(gridsFromVwap) * 4, 0, 60)),
      ...enriched,
    };
  }

  // ── 空间门槛：振幅不足 1% 不值得做T ────────────────────────────────
  if (amplitudePct > 0 && amplitudePct < 1.0) {
    return {
      action: 'HOLD',
      label: '空间极小',
      reason: `当日振幅仅 ${amplitudePct.toFixed(2)}%，上下空间不足，做T性价比低`,
      score: Math.round(clamp(30 - Math.abs(gridsFromVwap) * 2, 0, 35)),
      ...enriched,
    };
  }

  // ── 向上偏离黄线 ≥ 5 格：高抛 / 急冲观察 ───────────────────────────
  if (gridsFromVwap >= 5) {
    const spike = slopeGrids >= 4 && volumeRatio >= 1.3;
    if (spike) {
      return {
        action: 'WATCH_SPIKE',
        label: '急冲观察',
        reason: `上偏 ${gridsFromVwap.toFixed(1)} 格且 ${slopeGrids.toFixed(1)} 格急拉放量，先稳住防洗盘，勿追高`,
        score: 65,
        ...enriched,
        entryHint: vwap ? `回踩 ${vwap.toFixed(2)} 附近再考虑接回` : null,
        exitHint: `冲高不破可分批高抛，兑现 ${(price * 1.01).toFixed(2)} 上方`,
        stopHint: null,
      };
    }
    const vwapPrice = vwap ?? price;
    return {
      action: 'SELL_T',
      label: '高抛',
      reason: `上偏黄线 ${gridsFromVwap.toFixed(1)} 格（${(((price - vwapPrice) / vwapPrice) * 100).toFixed(2)}%），高于均价，先高抛等回落`,
      score: Math.round(clamp(60 + (volumeRatio >= 1.5 ? 10 : 0) + (amplitudePct >= 3 ? 10 : 0), 0, 95)),
      ...enriched,
      entryHint: vwap ? `回落 ${vwap.toFixed(2)}（均价）附近接回` : null,
      exitHint: `现价 ${price.toFixed(2)} 附近分批高抛`,
      stopHint: `放量站稳 ${(price * 1.02).toFixed(2)}（+2%）则放弃接回`,
    };
  }

  // ── 向下偏离黄线 ≥ 5 格：低吸 ─────────────────────────────────────
  if (gridsFromVwap <= -5) {
    const vwapPrice = vwap ?? price;
    return {
      action: 'BUY_T',
      label: '低吸',
      reason: `下偏黄线 ${Math.abs(gridsFromVwap).toFixed(1)} 格（${(((vwapPrice - price) / vwapPrice) * 100).toFixed(2)}%），超跌于均价，可低吸等反弹`,
      score: Math.round(clamp(60 + (volumeRatio >= 1.5 ? 10 : 0) + (amplitudePct >= 3 ? 10 : 0), 0, 95)),
      ...enriched,
      entryHint: `现价 ${price.toFixed(2)} 附近分批低吸`,
      exitHint: vwap ? `反弹 ${vwap.toFixed(2)}（均价）附近高抛 T 出` : null,
      stopHint: dynamicStopHint(price, quote, 2, 0.015),
    };
  }

  // ── 黄白线 3 格内：管住双手，但给出方向倾向 ───────────────────────
  if (Math.abs(gridsFromVwap) <= 3) {
    if (gridsFromAxis <= -5) {
      return {
        action: 'BACK_VWAP',
        label: '贴均低吸',
        reason: `已回落至均价线附近（下偏 0 轴 ${Math.abs(gridsFromAxis).toFixed(1)} 格），回踩企稳可低吸`,
        score: 55,
        ...enriched,
        entryHint: vwap ? `回踩 ${vwap.toFixed(2)} 附近企稳分批低吸` : null,
        exitHint: vwap ? `反弹 ${(vwap * 1.015).toFixed(2)}（均价+1.5%）高抛` : null,
        stopHint: dynamicStopHint(price, quote, 1, 0.01),
      };
    }
    if (gridsFromAxis >= 5) {
      return {
        action: 'BACK_VWAP',
        label: '贴均高抛',
        reason: `冲高后回落至均价线附近（上偏 0 轴 ${gridsFromAxis.toFixed(1)} 格），可先 T 出一部分`,
        score: 55,
        ...enriched,
        entryHint: null,
        exitHint: vwap ? `反弹 ${vwap.toFixed(2)} 附近高抛，回落 ${(vwap * 0.985).toFixed(2)} 接回` : null,
        stopHint: `放量突破 ${(price * 1.015).toFixed(2)} 则停止做空`,
      };
    }
    return {
      action: 'HOLD',
      label: '管住双手',
      reason: `黄白线 ${Math.abs(gridsFromVwap).toFixed(1)} 格内横盘，暂无做T空间`,
      score: 35,
      ...enriched,
    };
  }

  // ── 3~5 格之间：接近操作区，给提示但不动手 ────────────────────────
  if (gridsFromVwap > 0) {
    return {
      action: 'HOLD',
      label: '接近高抛区',
      reason: `上偏 ${gridsFromVwap.toFixed(1)} 格，尚未到 5 格高抛位，等冲高或回落`,
      score: 45,
      ...enriched,
      exitHint: vwap ? `冲高至 ${(vwap * 1.025).toFixed(2)}（均价+2.5%）再高抛` : null,
    };
  }
  return {
    action: 'HOLD',
    label: '接近低吸区',
    reason: `下偏 ${Math.abs(gridsFromVwap).toFixed(1)} 格，尚未到 5 格低吸位，等回落企稳`,
    score: 45,
    ...enriched,
    entryHint: vwap ? `回落至 ${(vwap * 0.975).toFixed(2)}（均价-2.5%）再低吸` : null,
  };
}
