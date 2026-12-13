import type { AccumulationZone } from '../api/capitalAccumulation';

/**
 * 主力吸筹「准备买入」计划：把吸筹区间 + 四价动态预测收敛成一份可读的下单预案。
 *
 * 边界（务必保持）：
 * - 本层只算「预案」，不触发任何下单；真正委托必须由用户在模拟盘弹窗里确认。
 * - 价格口径：吸筹区间的 上沿/下沿 来自后端量价代理识别，不是逐笔资金流；
 *   四价动态预测是盘中估计。两者都只是参考，不能当成保证收益的信号。
 * - 数量按 A 股 100 股整数倍；可用资金不足时给出 0 与原因，不臆造可买数量。
 */

const LOT_SIZE = 100;

export interface AccumulationBuyPlanInput {
  /** 最近一段可操作的吸筹区间（active 优先，其次最近 closed） */
  zone: AccumulationZone;
  /** 现价（实时行情优先，缺省用最近收盘） */
  currentPrice?: number | null;
  /** 四价动态预测的收盘参考价（来自 NextDayLiveMonitor 的同源预测） */
  dynamicClose?: number | null;
  /** 固定四价预测收盘（收盘后生成的台账口径） */
  fixedClose?: number | null;
  /** 模拟盘可用资金 */
  availableCash?: number;
  /** 是否已持仓：已持仓时改为「加仓」口径，不重复给首仓提示 */
  held?: boolean;
}

export interface AccumulationBuyPlan {
  /** 关注买入区间下沿：吸筹下沿 与 现价/动态预测 的较低者附近，供回踩挂单参考 */
  watchLow: number;
  /** 关注买入区间上沿：吸筹上沿，突破则视为吸筹转拉升 */
  watchHigh: number;
  /** 预案挂单价：回踩到吸筹上沿附近；现价已在区间内则用现价，避免挂到底部空等 */
  entryPrice: number;
  /** 止损参考：吸筹区间下沿（跌破意味着吸筹结构失效） */
  stopPrice: number;
  /** 目标参考：优先后端 outlook 目标上沿，否则按区间高度等距上移 */
  targetPrice: number;
  /** 建议数量（100 股整数倍，受可用资金约束） */
  quantity: number;
  /** 风险等级：强/中/弱 对应 strong/medium/weak */
  grade: string;
  /** 是否处于活跃吸筹（尚未闭合） */
  active: boolean;
  /** 计算依据（给人看的短句） */
  reasons: string[];
  /** 不可用原因（如可用资金不足 / 价格无效），有值时不应展示「准备买入」按钮 */
  unavailableReason: string | null;
  /**
   * 吸筹结构是否已失效（现价跌破下沿）。与 unavailableReason 分开：
   * 「资金未就绪」只是还没取到账户，按钮仍可点开去触发加载；结构失效才是一票否决。
   */
  structureInvalid: boolean;
  /** 恒为 true 的免责声明文案，UI 必须展示 */
  disclaimer: string;
}

const valid = (value?: number | null): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value > 0;

const alignLot = (value: number): number =>
  Math.max(0, Math.floor(Math.max(0, value) / LOT_SIZE) * LOT_SIZE);

const round2 = (value: number): number => Math.round(value * 100) / 100;

/**
 * 选择最值得操作的吸筹区间：活跃区间优先，其次最近闭合区间。
 * 后端返回的 zones 按时间升序，这里不改动原数组。
 */
export function pickActionableZone(zones?: AccumulationZone[] | null): AccumulationZone | null {
  if (!Array.isArray(zones) || zones.length === 0) return null;
  const withPrice = zones.filter((z) => valid(z.priceLow) && valid(z.priceHigh) && z.priceHigh >= z.priceLow);
  if (withPrice.length === 0) return null;
  const active = withPrice.find((z) => isZoneActive(z));
  return active ?? withPrice[withPrice.length - 1];
}

/** 后端用 status: 'active' | 'closed' 表示区间是否仍在进行中（engine.py 写入）。 */
export function isZoneActive(zone: AccumulationZone): boolean {
  return zone.status === 'active';
}

export function buildAccumulationBuyPlan(input: AccumulationBuyPlanInput): AccumulationBuyPlan | null {
  const { zone } = input;
  if (!zone || !valid(zone.priceLow) || !valid(zone.priceHigh) || zone.priceHigh < zone.priceLow) {
    return null;
  }

  const reasons: string[] = [];
  const priceRef = valid(input.currentPrice)
    ? input.currentPrice
    : valid(input.dynamicClose)
      ? input.dynamicClose
      : valid(input.fixedClose)
        ? input.fixedClose
        : null;

  const watchLow = round2(zone.priceLow);
  const watchHigh = round2(zone.priceHigh);
  const active = isZoneActive(zone);

  // 挂单价：现价在吸筹区间内 → 用现价（立刻成交概率高）；高于上沿 → 回落至上沿挂单；低于下沿 → 结构失效，不给买入预案。
  let entryPrice: number;
  if (priceRef == null) {
    entryPrice = watchHigh;
    reasons.push('缺少实时行情，按吸筹区间上沿给关注价');
  } else if (priceRef < watchLow) {
    entryPrice = watchLow;
    reasons.push('现价已跌破吸筹下沿，结构失效，仅供观察不追买');
  } else if (priceRef <= watchHigh) {
    entryPrice = round2(priceRef);
    reasons.push('现价处于吸筹区间内，按现价给关注价');
  } else {
    entryPrice = watchHigh;
    reasons.push('现价高于吸筹上沿，回踩上沿再关注，不追高');
  }

  const outlookHigh = zone.outlook?.targetPriceHigh;
  const targetPrice = valid(outlookHigh)
    ? round2(outlookHigh)
    : round2(watchHigh + Math.max(watchHigh - watchLow, watchHigh * 0.02));

  const availableCash = valid(input.availableCash) ? input.availableCash : 0;
  let unavailableReason: string | null = null;
  let structureInvalid = false;
  let quantity = alignLot(availableCash / (entryPrice || 1));
  if (availableCash <= 0) {
    quantity = 0;
    unavailableReason = '模拟盘可用资金为 0，请先入金';
  } else if (quantity < LOT_SIZE) {
    quantity = 0;
    unavailableReason = '可用资金不足一手（100 股）';
  }
  if (priceRef != null && priceRef < watchLow) {
    // 结构失效是一票否决：数量必须归零，避免 UI 只读 quantity 时误放行下单。
    quantity = 0;
    structureInvalid = true;
    unavailableReason = '现价跌破吸筹下沿，结构失效';
  }

  reasons.push(`吸筹区间 ${watchLow.toFixed(2)}–${watchHigh.toFixed(2)}，${zone.durationDays} 日`);
  if (active) reasons.push('区间仍在进行中（活跃吸筹）');
  if (valid(input.dynamicClose) && Math.abs(input.dynamicClose - entryPrice) / entryPrice <= 0.02) {
    reasons.push(`四价动态预测收盘 ${input.dynamicClose.toFixed(2)} 与关注价接近`);
  }
  if (input.held) reasons.push('已持仓，本预案按加仓口径');

  return {
    watchLow,
    watchHigh,
    entryPrice: round2(entryPrice),
    stopPrice: watchLow,
    targetPrice,
    quantity,
    grade: zone.grade,
    active,
    reasons,
    unavailableReason,
    structureInvalid,
    disclaimer: '模拟盘预案 · 需用户手动确认下单 · 量价代理口径，非逐笔资金流，不构成投资建议',
  };
}
