/**
 * T+0 监控矩阵 单卡实时做T信号（确定性规则引擎）
 *
 * 基于 实时行情快照 + 卡片内滚动价格历史 计算每张卡片可执行的做T建议。
 * 口径与分时引擎（utils/intradayT0Signals.ts + utils/t0Shared.ts）保持一致：
 *   - 格子 = 昨收的 0.5%
 *   - 黄线(VWAP) = 累计成交额 / 累计成交量（快照无额量时用 OHLC 均价估计）
 *   - 上偏 5 格高抛、下偏 5 格低吸、3 格内管住双手
 */

import type { RealtimeQuote } from '../api/kline';
import type { CapitalStrategyConfig } from '../hooks/useCapitalStrategy';
import { isSettlementPhaseNow, resolveAdaptiveGridPct } from './t0Shared';

export type T0CardAction =
  | 'SELL_T'      // 高抛（向上偏离 5 格）
  | 'BUY_T'       // 低吸（向下偏离 5 格）
  | 'HOLD'        // 日内观望（黄白线 3 格内 / 空间极小）
  | 'WATCH_SPIKE' // 急冲观察（快速拉升防洗盘）
  | 'BACK_VWAP'   // 回落/反弹均价线（接回或 T 出）
  | 'FORCE_SELL_T'// 尾盘强制平仓 (14:40之后必须平T仓)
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
  /** 换手率 */
  turnoverRate: number;
  /** 量比 */
  volumeRatio: number;
  /** 警报级别 */
  alertLevel: 'NONE' | 'WARNING' | 'CONFIRM' | 'ACTION';
}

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
  strategy?: CapitalStrategyConfig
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
    turnoverRate: quote.turnoverRate ?? 0,
    alertLevel: 'NONE' as 'NONE' | 'WARNING' | 'CONFIRM' | 'ACTION',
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
  const amplitudePct =
    quote.high && quote.low && prevClose > 0
      ? ((quote.high - quote.low) / prevClose) * 100
      : 0;
  const gridPct = resolveAdaptiveGridPct(amplitudePct);
  const gridValue = (prevClose * gridPct) / 100;
  const gridsFromVwap = vwap ? ((price - vwap) / vwap) * 100 / gridPct : 0;
  const changePct = quote.changePct ?? ((price - prevClose) / prevClose) * 100;
  const gridsFromAxis = changePct / gridPct;
  const volumeRatio = quote.volumeRatio ?? 0;
  const slopeGrids = recentSlopeGrids(historyPrices, gridValue);

  const turnoverRate = quote.turnoverRate ?? 0;
  
  const enriched = {
    vwap,
    gridsFromVwap,
    gridsFromAxis,
    entryHint: null as string | null,
    exitHint: null as string | null,
    stopHint: null as string | null,
    amplitudePct,
    volumeRatio,
    turnoverRate,
    alertLevel: 'NONE' as 'NONE' | 'WARNING' | 'CONFIRM' | 'ACTION',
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

  // ── 时间纪律：14:40 后强制结算期（口径与分时引擎共用 utils/t0Shared）──
  if (isSettlementPhaseNow()) {
    // 尾盘不再允许新开低吸
    if (gridsFromVwap < 0) {
      return {
        action: 'FORCE_SELL_T',
        label: '尾盘平T',
        reason: `14:40 强制结算期。禁止新开低吸，若日内有T仓应立即无条件平仓，绝不隔夜。`,
        score: 90,
        ...enriched,
        alertLevel: 'ACTION',
        exitHint: `现价 ${price.toFixed(2)} 附近平掉今日所有T仓`,
      };
    } else {
      return {
        action: 'FORCE_SELL_T',
        label: '尾盘平T',
        reason: `14:40 强制结算期。目前处于均价线上方，立即高抛平掉今日T仓。`,
        score: 95,
        ...enriched,
        alertLevel: 'ACTION',
        exitHint: `现价 ${price.toFixed(2)} 附近平掉今日所有T仓`,
      };
    }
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
  
  // ── 动态阈值判定 (依据换手率与量比) ────────────────────────────────
  let triggerGridThreshold = 5.0; // 默认 5 格
  if (turnoverRate > 8 && volumeRatio > 1.5) {
      triggerGridThreshold = 4.0; // 高活跃市场，缩窄阈值
  } else if (turnoverRate > 0 && turnoverRate < 2.0) {
      triggerGridThreshold = 6.0; // 死水市场，放宽阈值
  }
  
  const absGrids = Math.abs(gridsFromVwap);
  
  // 多因子算分: 均价偏离(40%), 换手(20%), 量比(20%), 振幅(10%), 动能(10%)
  let factorScore = 0;
  // 偏离分: 越靠近阈值越高，超过阈值直接满分40
  factorScore += Math.min(40, (absGrids / triggerGridThreshold) * 40);
  // 换手分: 8% 满分 20，超高不一定好，但热度够
  factorScore += Math.min(20, (turnoverRate / 8) * 20);
  // 量比分: 2.0 满分 20
  factorScore += Math.min(20, (volumeRatio / 2.0) * 20);
  // 振幅分: 5% 满分 10
  factorScore += Math.min(10, (amplitudePct / 5) * 10);
  // 动能分: 短期斜率 3格 满分 10
  factorScore += Math.min(10, (Math.abs(slopeGrids) / 3) * 10);
  
  const finalScore = Math.round(clamp(factorScore, 0, 100));
  
  let currentAlertLevel: 'NONE' | 'WARNING' | 'CONFIRM' | 'ACTION' = 'NONE';
  if (absGrids >= triggerGridThreshold && finalScore >= 85) {
      currentAlertLevel = 'ACTION';
  } else if (absGrids >= triggerGridThreshold) {
      currentAlertLevel = 'CONFIRM';
  } else if (absGrids >= triggerGridThreshold * 0.8) {
      currentAlertLevel = 'WARNING';
  }
  
  enriched.alertLevel = currentAlertLevel;

  // ── 向上偏离黄线 ≥ 动态阈值：高抛 / 急冲观察 ───────────────────────────
  if (gridsFromVwap >= triggerGridThreshold) {
    const spike = slopeGrids >= 4 && volumeRatio >= 1.3;
    if (spike) {
      return {
        action: 'WATCH_SPIKE',
        label: '急冲观察',
        reason: `上偏 ${gridsFromVwap.toFixed(1)} 格且 ${slopeGrids.toFixed(1)} 格急拉，先稳住。无忌心法：先卖再买模式赚股数。`,
        score: finalScore,
        ...enriched,
        entryHint: vwap ? `回落 ${vwap.toFixed(2)} 附近接回（勿贪）` : null,
        exitHint: `冲高见顶分批高抛，锁定约 2% 确定性差价`,
        stopHint: null,
      };
    }
    const vwapPrice = vwap ?? price;
    return {
      action: 'SELL_T',
      label: '高抛',
      reason: `无忌心法：上偏黄线 ${gridsFromVwap.toFixed(1)} 格（${(((price - vwapPrice) / vwapPrice) * 100).toFixed(2)}%）。适合高抛反T赚股数。`,
      score: finalScore,
      ...enriched,
      entryHint: vwap ? `回落 ${vwap.toFixed(2)}（均价）附近果断接回` : null,
      exitHint: `现价 ${price.toFixed(2)} 附近分批高抛（建议动用仓位 ${strategy?.t0BatchPct ?? 20}%），赚 2% 就走`,
      stopHint: `放量站稳 ${(price * 1.01).toFixed(2)} 则果断放弃接回，不留恋`,
    };
  }

  // ── 向下偏离黄线 ≥ 动态阈值：低吸 ─────────────────────────────────────
  if (gridsFromVwap <= -triggerGridThreshold) {
    const vwapPrice = vwap ?? price;
    return {
      action: 'BUY_T',
      label: '低吸',
      reason: `无忌心法：下偏黄线 ${Math.abs(gridsFromVwap).toFixed(1)} 格（${(((vwapPrice - price) / vwapPrice) * 100).toFixed(2)}%）。确认大盘/龙头确定性后可正T低吸赚现金。`,
      score: finalScore,
      ...enriched,
      entryHint: `现价 ${price.toFixed(2)} 附近分批低吸（建议动用仓位 ${strategy?.t0BatchPct ?? 20}%）`,
      exitHint: vwap ? `反弹 ${vwap.toFixed(2)}（均价）附近高抛 T 出，不贪` : null,
      stopHint: dynamicStopHint(price, quote, strategy?.stopLossAtrMultiplier ?? 2.0, 0.015) + "（不符预期立刻平）",
    };
  }

  // ── 黄白线动态阈值内：管住双手，但给出方向倾向 ───────────────────────
  if (Math.abs(gridsFromVwap) < triggerGridThreshold) {
    if (gridsFromAxis <= -triggerGridThreshold) {
      return {
        action: 'BACK_VWAP',
        label: '贴均低吸',
        reason: `已回落至均价线附近（下偏 0 轴 ${Math.abs(gridsFromAxis).toFixed(1)} 格），回踩企稳可低吸`,
        score: 55,
        ...enriched,
        entryHint: vwap ? `回踩 ${vwap.toFixed(2)} 附近企稳分批低吸` : null,
        exitHint: vwap ? `反弹 ${(vwap * 1.015).toFixed(2)}（均价+1.5%）高抛` : null,
        stopHint: dynamicStopHint(price, quote, (strategy?.stopLossAtrMultiplier ?? 2.0) * 0.5, 0.01),
      };
    }
    if (gridsFromAxis >= triggerGridThreshold) {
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

  // ── 接近操作区，给提示但不动手 ────────────────────────
  if (gridsFromVwap > 0) {
    return {
      action: 'HOLD',
      label: '接近高抛区',
      reason: `上偏 ${gridsFromVwap.toFixed(1)} 格，尚未到 ${triggerGridThreshold} 格高抛位，等冲高或回落`,
      score: 45,
      ...enriched,
      exitHint: vwap ? `冲高至 ${(vwap * (1 + triggerGridThreshold * 0.005)).toFixed(2)}（均价+${(triggerGridThreshold * 0.5).toFixed(1)}%）再高抛` : null,
    };
  }
  return {
    action: 'HOLD',
    label: '接近低吸区',
    reason: `下偏 ${Math.abs(gridsFromVwap).toFixed(1)} 格，尚未到 ${triggerGridThreshold} 格低吸位，等回落企稳`,
    score: 45,
    ...enriched,
    entryHint: vwap ? `回落至 ${(vwap * (1 - triggerGridThreshold * 0.005)).toFixed(2)}（均价-${(triggerGridThreshold * 0.5).toFixed(1)}%）再低吸` : null,
  };
}
