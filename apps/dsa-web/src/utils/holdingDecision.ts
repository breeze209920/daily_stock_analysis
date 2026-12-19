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
  /** 日内冲高回落保护：盘中曾浮盈达标又明显回吐时给出，否则 null */
  giveBack: IntradayGiveBack | null;
  /** 底层四价决策，供展开详情复用 */
  base: FourPriceDecision;
}

export interface HoldingDecisionContext {
  /** 账户可用资金，用于加仓单的资金门禁；不传则不做资金判断 */
  availableCash?: number | null;
  /** 日内冲高回落保护参数（可覆盖默认 5% 触发 / 2.5% 回撤） */
  giveBack?: IntradayGiveBackParams;
}

/** 日内冲高回落保护参数 */
export interface IntradayGiveBackParams {
  /** 当日高点相对成本的浮盈达到该比例(%)才启用保护，默认 5 */
  triggerPct?: number;
  /** 现价从当日高点回撤达到该比例(%)即提示减仓，默认 2.5 */
  drawdownPct?: number;
}

/** 日内冲高回落检测结果 */
export interface IntradayGiveBack {
  /** 当日最高价 */
  dayHigh: number;
  /** 当日高点时的浮盈(%) */
  peakPnlPct: number;
  /** 现价从当日高点的回撤(%) */
  drawdownPct: number;
  /** 建议保护价（= 当日高点 ×(1-回撤阈值)，只用于展示，非挂单价） */
  protectPrice: number;
  /** 现价是否仍高于成本（true=锁定利润，false=浮盈已回吐完，措辞改为减仓止损） */
  stillProfitable: boolean;
}

const DEFAULT_GIVEBACK_TRIGGER_PCT = 5;
const DEFAULT_GIVEBACK_DRAWDOWN_PCT = 2.5;

/**
 * 检测「日内冲高回落」：早盘低位买入、盘中冲高、尾盘跳水是利润回吐的典型场景。
 *
 * 触发条件（全部满足）：
 *  1. 有成本、有当日最高价、有现价，且成本 > 0；
 *  2. 当日高点相对成本浮盈 ≥ triggerPct（默认 5%）—— 说明盘中确实赚到过钱；
 *  3. 现价从当日高点回撤 ≥ drawdownPct（默认 2.5%）—— 说明利润正在明显回吐。
 *
 * 现价跌破成本也算回吐（stillProfitable=false），此时措辞改为「减仓止损」而非「锁定利润」——
 * 这正是截图里「早盘 6.40 买入、盘中 6.96、收盘 6.20」这类案例：保护来晚也要提示反弹减仓。
 * 纯函数、不改状态；行情缺失(dayHigh 为空)时安全返回 null。
 */
export function detectIntradayGiveBack(
  holding: HoldingView | null,
  params: IntradayGiveBackParams = {},
): IntradayGiveBack | null {
  if (!holding) return null;
  const cost = holding.avgCost;
  const price = holding.price;
  const dayHigh = holding.dayHigh;
  if (!(cost > 0) || !(price > 0) || !(dayHigh && dayHigh > 0)) return null;

  const triggerPct = Number.isFinite(params.triggerPct)
    ? (params.triggerPct as number)
    : DEFAULT_GIVEBACK_TRIGGER_PCT;
  const drawdownPct = Number.isFinite(params.drawdownPct)
    ? (params.drawdownPct as number)
    : DEFAULT_GIVEBACK_DRAWDOWN_PCT;

  const peakPnlPct = ((dayHigh - cost) / cost) * 100;
  const drawdownFromHigh = ((dayHigh - price) / dayHigh) * 100;
  if (peakPnlPct < triggerPct) return null;
  if (drawdownFromHigh < drawdownPct) return null;

  return {
    dayHigh: Math.round(dayHigh * 100) / 100,
    peakPnlPct: Math.round(peakPnlPct * 100) / 100,
    drawdownPct: Math.round(drawdownFromHigh * 100) / 100,
    protectPrice: Math.round(dayHigh * (1 - drawdownPct / 100) * 100) / 100,
    stillProfitable: price > cost,
  };
}

/**
 * 当日买入 + 冲高回落时的「明日预案」文案。
 *
 * A 股 T+1：当日买入部分不可卖。若此时命中回吐保护，直接说「减仓锁定利润」
 * 会与「无可卖数量」自相矛盾、且用户当日根本执行不了。这里改用可执行口径：
 *   · 现价仍高于成本 → 明日反弹至保护价（高点回撤阈值价位）减仓，锁定剩余利润；
 *   · 现价已跌破成本 → 明日反弹至成本价减仓保本，跌破止损则坚决离场。
 * 纯函数，供榜单/未入榜两条路径复用，避免文案逻辑分叉。
 */
function describeGiveBackT1Plan(
  giveBack: IntradayGiveBack,
  avgCost: number | null,
  stopLoss: number | null,
): { headline: string; reason: string; entry: string } {
  const peakInfo = `盘中最高 ${giveBack.dayHigh.toFixed(2)}（浮盈 ${giveBack.peakPnlPct.toFixed(1)}%）后回撤 ${giveBack.drawdownPct.toFixed(1)}%`;
  if (giveBack.stillProfitable) {
    const ref = giveBack.protectPrice.toFixed(2);
    return {
      headline: '冲高回落今日锁仓，明日保护价减仓',
      reason: `日内冲高回落：${peakInfo}；今日买入 T+1 锁定不可卖，明日反弹至保护价 ${ref} 附近减仓锁定剩余利润`,
      entry: `明日 ${ref} 附近减仓锁定利润（今日 T+1 不可卖；保护价 = 高点回撤后价位）`,
    };
  }
  const cost = avgCost != null && avgCost > 0 ? avgCost.toFixed(2) : null;
  const stop = stopLoss != null && stopLoss > 0 ? stopLoss.toFixed(2) : null;
  const plan = cost ? `明日反弹至成本价 ${cost} 附近减仓保本` : '明日反弹减仓控制风险';
  return {
    headline: '冲高回落今日锁仓，明日按成本/止损处理',
    reason: `日内冲高回落：${peakInfo}，现价已跌破成本；今日买入 T+1 锁定不可卖，${plan}${stop ? `，跌破止损 ${stop} 坚决离场` : ''}`,
    entry: cost
      ? `明日 ${cost} 附近减仓保本${stop ? ` / 跌破 ${stop} 止损` : ''}（今日 T+1 不可卖）`
      : `明日反弹减仓（今日 T+1 不可卖）`,
  };
}

/** 回吐命中且被 T+1 冻结（今日买入不可卖）—— 需要切换到明日预案口径 */
function giveBackT1PlanFor(
  giveBack: IntradayGiveBack | null,
  blocked: boolean,
  blockReason: string | null,
  avgCost: number | null,
  stopLoss: number | null,
) {
  return giveBack && blocked && blockReason?.includes('T+1')
    ? describeGiveBackT1Plan(giveBack, avgCost, stopLoss)
    : null;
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
  giveBack: IntradayGiveBack | null = null,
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

  // 日内冲高回落保护：盘中浮盈达标后又明显回吐，先于普通看多/看空信号落袋。
  // 优先级低于 breach（破位强制卖），高于四价方向信号。
  if (giveBack && holding) {
    return {
      action: 'reduce',
      reasons: [
        `日内冲高回落：盘中最高 ${giveBack.dayHigh.toFixed(2)}（浮盈 ${giveBack.peakPnlPct.toFixed(1)}%）`,
        giveBack.stillProfitable
          ? `现价自高点回撤 ${giveBack.drawdownPct.toFixed(1)}%，利润正在回吐，建议先减仓锁定`
          : `现价已跌破成本，浮盈全部回吐，反弹时先减仓控制风险`,
      ],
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
  const giveBack = detectIntradayGiveBack(holding, context.giveBack);

  const { action, reasons } = mapAction(
    base.action,
    reliable,
    holding,
    pnlPct,
    giveBack,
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

  const t1Plan = giveBackT1PlanFor(giveBack, blocked, blockReason, avgCost, holding?.stopLoss ?? null);

  const headlineMap: Record<HoldingAction, string> = {
    add: holding ? `${holding.name || item.stockCode} 可回踩小幅加仓` : '四价偏多，列入关注',
    hold: holding ? `${holding.name || item.stockCode} 持有，不追加` : '方向未明，观察为主',
    reduce: giveBack
      ? `${holding?.name || item.stockCode} 冲高回落，减仓锁定利润`
      : `${holding?.name || item.stockCode} 逢反弹减仓`,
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
    // T+1 冻结 + 回吐：改说今日锁仓/明日预案，避免「减仓锁定利润」与「不可卖」自相矛盾
    headline: t1Plan
      ? `${holding?.name || item.stockCode} ${t1Plan.headline}`
      : blocked ? `${headlineMap[action]}（${blockReason}）` : headlineMap[action],
    reasons: t1Plan
      ? [t1Plan.reason, ...reasons.filter((r) => !r.includes('冲高回落') && !r.includes('回吐'))]
      : [...reasons, ...(blocked && blockReason ? [`冻结原因：${blockReason}`] : [])],
    entry: t1Plan
      ? t1Plan.entry
      : giveBack
        ? `冲高回落，减仓锁定（高点 ${giveBack.dayHigh.toFixed(2)}，回撤 ${giveBack.drawdownPct.toFixed(1)}%）`
        : base.entry,
    stopLoss: base.stopLoss,
    targetPrice: base.targetPrice,
    giveBack,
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
  context: HoldingDecisionContext = {},
): HoldingDecision {
  const code = normalizeCode(holding.code);
  const pnlPct = Number.isFinite(holding.pnlPct) ? holding.pnlPct : null;
  const quantity = holding.quantity || null;
  const availableQty = holding.availableQuantity || null;
  const avgCost = holding.avgCost || null;
  const hitStop = holding.stopState === 'breach';
  const giveBack = detectIntradayGiveBack(holding, context.giveBack);

  let action: HoldingAction;
  const reasons: string[] = ['该持仓未进入四价榜 TOP10，无四价方向信号，仅按真实持仓风控判断'];
  if (holding.alertState === 'breach') {
    action = 'sell';
    reasons.unshift(hitStop ? '已跌破止损线，按纪律离场' : '已触及止盈阈值，落袋为安');
  } else if (pnlPct !== null && pnlPct <= -8) {
    // 深套优先：理由比回吐更严重，避免「曾冲高」掩盖「已深套」。
    action = 'reduce';
    reasons.unshift('浮亏已超 8%，不摊薄成本，逢反弹降低仓位');
  } else if (giveBack) {
    // 日内冲高回落：盘中曾浮盈达标又明显回吐，优先于普通持有（截图案例的核心保护）。
    action = 'reduce';
    reasons.unshift(
      `日内冲高回落：盘中最高 ${giveBack.dayHigh.toFixed(2)}（浮盈 ${giveBack.peakPnlPct.toFixed(1)}%），` +
      (giveBack.stillProfitable
        ? `现价自高点回撤 ${giveBack.drawdownPct.toFixed(1)}%，建议先减仓锁定利润`
        : '现价已跌破成本，浮盈全部回吐，反弹时先减仓控制风险'),
    );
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

  const t1Plan = giveBackT1PlanFor(giveBack, blocked, blockReason, avgCost, holding.stopLoss);

  const entry = t1Plan
    ? t1Plan.entry
    : giveBack
      ? `冲高回落，减仓锁定（高点 ${giveBack.dayHigh.toFixed(2)}，回撤 ${giveBack.drawdownPct.toFixed(1)}%）`
      : action === 'hold'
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
    headline: t1Plan
      ? `${holding.name || code} ${t1Plan.headline}`
      : blocked
        ? `${holding.name || code} ${ACTION_LABELS[action]}（${blockReason}）`
        : giveBack
          ? `${holding.name || code} 冲高回落，减仓锁定利润`
          : `${holding.name || code} ${ACTION_LABELS[action]}`,
    reasons: t1Plan
      ? [t1Plan.reason, ...reasons.filter((r) => !r.includes('冲高回落') && !r.includes('回吐'))]
      : [...reasons, ...(blocked && blockReason ? [`冻结原因：${blockReason}`] : [])],
    entry,
    stopLoss: holding.stopLoss ?? null,
    targetPrice: holding.takeProfit ?? null,
    giveBack,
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
