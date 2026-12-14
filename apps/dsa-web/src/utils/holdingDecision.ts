/**
 * 持仓决策层：把「四价强弱榜的一行」+「真实持仓」合成为直接可执行的加/减/持/走指令。
 *
 * 为什么要独立一层，而不是直接用 buildFourPriceDecision：
 *  - buildFourPriceDecision 只回答「这只票本身看多看空」，不含持仓上下文（成本、盈亏、
 *    股数、可卖数量、账户资金、档位可信度）。同一条看多信号，空仓者该「关注」、
 *    持仓者该「持有或加仓」、深套者该「借反抽减仓」，结论完全不同。
 *  - 这一层刻意是纯函数：输入榜单行 + 持仓视图，输出决策对象，方便单测和复用，
 *    不碰 React / SWR / 任何 IO。
 *
 * 风控口径（承接用户 2026-12 迭代共识）：
 *  1. 低置信（<60%）或面板/兜底档对「加仓」有一票否决权 —— 强度再高也不追；
 *  2. 止盈止损破位（alertState=breach）强制减/清，高于一切看多信号；
 *  3. 浮亏超过阈值（8%）时看多降级为「借反抽减仓」，不摊薄成本；
 *  4. 空仓票只给关注/回避，不直接给买入 —— 榜单不是下单入口，执行仍在个股中控台。
 */
import type { FourPriceRankItem } from '../api/jiayiScore';
import type { HoldingView } from '../hooks/useHoldingsOverview';
import {
  buildFourPriceDecision,
  type FourPriceAction,
  type FourPriceDecision,
} from './fourPriceDecision';

export type HoldingAction = 'add' | 'hold' | 'reduce' | 'sell' | 'watch' | 'avoid';

export interface HoldingDecision {
  code: string;
  name: string;
  /** 是否持仓（false = 榜单里的新机会） */
  isHolding: boolean;
  action: HoldingAction;
  actionLabel: string;
  /** 一句话结论：榜单里一眼能读到的那句 */
  headline: string;
  reasons: string[];
  /** 执行价位（可复制到中控台下单） */
  entry: string;
  stopLoss: number | null;
  targetPrice: number | null;
  /** 数据可信度：引擎档 + 置信度够 */
  reliable: boolean;
  tierLabel: string;
  confidence: number | null;
  /** 持仓上下文（真实值，空仓为 null） */
  quantity: number | null;
  availableQty: number | null;
  avgCost: number | null;
  pnlPct: number | null;
  /** 一票否决/不可执行时的冻结原因；null = 可正常执行 */
  blocked: boolean;
  blockReason: string | null;
  /** 底层四价决策，供展开详情复用 */
  base: FourPriceDecision;
}

export interface HoldingDecisionContext {
  /** 账户可用资金，用于加仓单的资金门禁；不传则不做资金判断 */
  availableCash?: number | null;
}

const ACTION_LABELS: Record<HoldingAction, string> = {
  add: '回踩加仓',
  hold: '持有不动',
  reduce: '减仓避险',
  sell: '卖出离场',
  watch: '观察不介入',
  avoid: '回避',
};

/** 涨红跌绿：加仓=红(danger)，减/清=绿(success)，持有/观察=灰 */
export const HOLDING_ACTION_TONE: Record<HoldingAction, 'danger' | 'success' | 'warning' | 'muted'> = {
  add: 'danger',
  hold: 'muted',
  reduce: 'success',
  sell: 'success',
  watch: 'muted',
  avoid: 'warning',
};

/** 榜单行 → 决策引擎能吃的 prediction；四价字段来自台账，不自己重算 */
function rankItemToPrediction(item: FourPriceRankItem) {
  const tier = String(item.engineTier || '').toLowerCase();
  return {
    open: item.open ?? null,
    high: item.high ?? null,
    low: item.low ?? null,
    close: item.close ?? item.expectedClose ?? null,
    prevClose: item.anchorClose ?? null,
    probUp: item.probUp ?? null,
    confidence: null, // 榜单行不带模型置信度，只用档位 + 精度摘要评估可信度
    source: (tier === 'engine' ? 'engine' : 'panel') as 'engine' | 'panel',
    asOfDate: null,
    targetDate: item.targetDate ?? null,
    note: `四价强弱榜 ${tier || '未标档'}`,
  };
}

/** 面板/兜底/未标档都不可信；只有引擎档算可靠数据 */
function isReliableTier(item: FourPriceRankItem): boolean {
  return String(item.engineTier || '').toLowerCase() === 'engine';
}

function tierLabel(item: FourPriceRankItem): string {
  const tier = String(item.engineTier || '').toLowerCase();
  if (tier === 'engine') return '引擎档';
  if (tier === 'kronos') return '面板档';
  if (tier === 'fallback') return '兜底档';
  return '未标档';
}

/**
 * 核心：把四价基础动作，按持仓上下文改写成可执行指令。
 *  - 无持仓：看多→观察（给低吸位），看空→回避，不直接下单；
 *  - 有持仓：看多→持有/加仓（可信才行），看空→减仓/清仓，破位/深套强制减。
 */
function mapAction(
  base: FourPriceAction,
  reliable: boolean,
  holding: HoldingView | null,
  pnlPct: number | null,
): { action: HoldingAction; reasons: string[] } {
  const reasons: string[] = [];
  const bullish = base === 'buy' || base === 'add';
  const bearish = base === 'reduce' || base === 'sell' || base === 'avoid';

  // 风控破位：凌驾于一切信号之上
  if (holding && holding.alertState === 'breach') {
    const hitStop = holding.stopState === 'breach';
    return {
      action: 'sell',
      reasons: [hitStop ? '已跌破止损线，按纪律离场' : '已触及止盈/风控阈值，落袋为安'],
    };
  }

  if (!holding) {
    // 空仓：榜单只给关注，不给买卖指令
    if (bullish) {
      if (!reliable) {
        reasons.push('数据档位不可信，看多信号不作为买入依据');
        return { action: 'watch', reasons };
      }
      reasons.push('四价结构偏多且数据可信，列入关注，等非持仓账户自行决定介入');
      return { action: 'watch', reasons };
    }
    if (bearish) {
      reasons.push('四价结构偏弱，空仓不参与');
      return { action: 'avoid', reasons };
    }
    reasons.push('方向不强，维持观察');
    return { action: 'watch', reasons };
  }

  // 有持仓
  if (!reliable && bullish) {
    // 一票否决：面板/兜底档的看多，绝不加仓；已有仓位降级为持有观察
    reasons.push('数据档位不可信（面板/兜底/低置信），看多信号不触发加仓');
    return { action: 'hold', reasons };
  }

  if (bullish) {
    if (pnlPct !== null && pnlPct <= -8) {
      reasons.push('浮亏已超 8%，不摊薄成本，借强势反抽降低仓位');
      return { action: 'reduce', reasons };
    }
    reasons.push('四价结构偏多且数据可信，回踩不破位可小幅加仓');
    return { action: 'add', reasons };
  }

  if (bearish) {
    if (pnlPct !== null && pnlPct <= -8) {
      reasons.push('四价偏空且已深套，避免继续扩大亏损');
      return { action: 'sell', reasons };
    }
    reasons.push('四价结构偏弱，逢反弹降低仓位');
    return { action: 'reduce', reasons };
  }

  reasons.push('方向不强，维持现有仓位观察');
  return { action: 'hold', reasons };
}

export function buildHoldingDecision(
  item: FourPriceRankItem,
  holding: HoldingView | null,
  context: HoldingDecisionContext = {},
): HoldingDecision {
  const base = buildFourPriceDecision({
    prediction: rankItemToPrediction(item),
    // 持仓用实时价，空仓用锚定价：让「现价 vs 四价」的相对位置算得贴合实际
    currentPrice: holding?.price ?? item.anchorClose ?? null,
  });

  const reliable = isReliableTier(item) && base.available;
  const quantity = holding?.quantity ?? null;
  const availableQty = holding?.availableQuantity ?? null;
  const avgCost = holding?.avgCost ?? null;
  const pnlPct = holding?.pnlPct ?? null;

  const { action, reasons } = mapAction(
    base.action,
    reliable,
    holding,
    pnlPct,
  );

  // 冻结门禁：卖出看可卖数量，加仓看资金 + 可卖（T+1）
  let blocked = false;
  let blockReason: string | null = null;
  const isSell = action === 'reduce' || action === 'sell';
  if (isSell && holding) {
    if ((availableQty ?? 0) <= 0) {
      blocked = true;
      blockReason = '当日买入部分不可卖（T+1），无可卖数量';
    } else if (availableQty !== null && availableQty % 100 !== 0 && availableQty !== quantity) {
      // A 股卖出必须是 100 股整数倍，或全部卖出（持仓本身不足 100 时可全卖）
      blocked = true;
      blockReason = `可卖 ${availableQty} 股非 100 整数倍，需调整`;
    }
  }
  if (action === 'add' && context.availableCash != null && context.availableCash <= 0) {
    blocked = true;
    blockReason = '账户可用资金不足，加仓单冻结';
  }

  const headlineMap: Record<HoldingAction, string> = {
    add: holding ? `${holding.name || item.stockCode} 可回踩小幅加仓` : '四价偏多，列入关注',
    hold: holding ? `${holding.name || item.stockCode} 持有，不追加` : '方向未明，观察为主',
    reduce: `${holding?.name || item.stockCode} 逢反弹减仓`,
    sell: `${holding?.name || item.stockCode} 按纪律卖出`,
    watch: `${item.stockName || item.stockCode} 观察，暂不介入`,
    avoid: `${item.stockName || item.stockCode} 回避`,
  };

  return {
    code: item.stockCode,
    name: holding?.name || item.stockName || item.stockCode,
    isHolding: Boolean(holding),
    action,
    actionLabel: ACTION_LABELS[action],
    headline: blocked ? `${headlineMap[action]}（${blockReason}）` : headlineMap[action],
    reasons: [...reasons, ...(blocked && blockReason ? [`冻结原因：${blockReason}`] : [])],
    entry: base.entry,
    stopLoss: base.stopLoss,
    targetPrice: base.targetPrice,
    reliable,
    tierLabel: tierLabel(item),
    confidence: base.confidence,
    quantity,
    availableQty,
    avgCost,
    pnlPct,
    blocked,
    blockReason,
    base,
  };
}

/**
 * 无榜单行时的持仓决策（REAL 场景：持仓股常不在榜单 TOP10 里）。
 *
 * 为什么必须单独一条路径：buildHoldingDecision 必须吃一个 FourPriceRankItem，
 * 而榜单接口只取 TOP10 —— 用户的持仓 90% 命不中，导致决策区恒为空（2026-12-12 bug）。
 * 这里不编造四价数据，只用真实持仓自身的风控状态给结论：
 *   · alertState=breach（触及止损/止盈）→ 卖出/减仓，按纪律执行；
 *   · 浮亏超 8% → 减仓，不摊薄成本；
 *   · 其余 → 持有，并在理由里说明「未入榜，无四价方向信号」。
 * 可信度标记为 false、tierLabel='未入榜'，让 UI 明确区分于有四价支撑的决策。
 */
export function buildHoldingDecisionFromRankless(
  holding: HoldingView,
  _context: HoldingDecisionContext = {},
): HoldingDecision {
  const code = normalizeCode(holding.code);
  const pnlPct = Number.isFinite(holding.pnlPct) ? holding.pnlPct : null;
  const quantity = holding.quantity || null;
  const availableQty = holding.availableQuantity || null;
  const avgCost = holding.avgCost || null;
  const hitStop = holding.stopState === 'breach';

  let action: HoldingAction;
  const reasons: string[] = ['该持仓未进入四价榜 TOP10，无四价方向信号，仅按真实持仓风控判断'];
  if (holding.alertState === 'breach') {
    action = 'sell';
    reasons.unshift(hitStop ? '已跌破止损线，按纪律离场' : '已触及止盈阈值，落袋为安');
  } else if (pnlPct !== null && pnlPct <= -8) {
    action = 'reduce';
    reasons.unshift('浮亏已超 8%，不摊薄成本，逢反弹降低仓位');
  } else {
    action = 'hold';
    reasons.unshift('未触及止损/止盈，维持现有仓位');
  }

  // 与榜单路径一致的冻结门禁：卖出看可卖数量与 100 股整数倍
  let blocked = false;
  let blockReason: string | null = null;
  if (action === 'sell' || action === 'reduce') {
    if ((availableQty ?? 0) <= 0) {
      blocked = true;
      blockReason = '当日买入部分不可卖（T+1），无可卖数量';
    } else if (availableQty !== null && availableQty % 100 !== 0 && availableQty !== quantity) {
      blocked = true;
      blockReason = `可卖 ${availableQty} 股非 100 整数倍，需调整`;
    }
  }

  const entry = action === 'hold'
    ? `持有，跌破 ${holding.stopLoss?.toFixed(2) ?? '止损线'} 减仓`
    : action === 'sell'
      ? `对手价卖出，可卖 ${availableQty ?? 0} 股`
      : `反弹减仓，可卖 ${availableQty ?? 0} 股`;

  // 构造一个「不可用」的底层决策占位，保持 HoldingDecision 形状统一，渲染层无需判空。
  const base = buildFourPriceDecision({
    prediction: {
      open: null, high: null, low: null, close: null,
      prevClose: holding.prevClose ?? null, probUp: null, confidence: null,
      source: 'panel', asOfDate: null, targetDate: null, note: '持仓未入四价榜',
    },
    currentPrice: holding.price || null,
  });

  return {
    code,
    name: holding.name || holding.symbol || code,
    isHolding: true,
    action,
    actionLabel: ACTION_LABELS[action],
    headline: blocked
      ? `${holding.name || code} ${ACTION_LABELS[action]}（${blockReason}）`
      : `${holding.name || code} ${ACTION_LABELS[action]}`,
    reasons: [...reasons, ...(blocked && blockReason ? [`冻结原因：${blockReason}`] : [])],
    entry,
    stopLoss: holding.stopLoss ?? null,
    targetPrice: holding.takeProfit ?? null,
    reliable: false,
    tierLabel: '未入榜',
    confidence: null,
    quantity,
    availableQty,
    avgCost,
    pnlPct,
    blocked,
    blockReason,
    base,
  };
}

function normalizeCode(code: string): string {
  return String(code ?? '').replace(/[^0-9A-Za-z]/g, '').trim();
}

/** 按优先级排序持仓决策：卖出/减仓在前（今天要动手的），观察/回避在后 */
const ACTION_PRIORITY: Record<HoldingAction, number> = {
  sell: 0,
  reduce: 1,
  add: 2,
  hold: 3,
  watch: 4,
  avoid: 5,
};

export function sortHoldingDecisions(decisions: HoldingDecision[]): HoldingDecision[] {
  return [...decisions].sort(
    (a, b) =>
      Number(b.isHolding) - Number(a.isHolding)
      || ACTION_PRIORITY[a.action] - ACTION_PRIORITY[b.action]
      || Number(b.blocked) - Number(a.blocked),
  );
}
