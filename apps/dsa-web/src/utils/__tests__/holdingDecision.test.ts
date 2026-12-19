import { describe, expect, it } from 'vitest';
import type { FourPriceRankItem } from '../../api/jiayiScore';
import type { HoldingView } from '../../hooks/useHoldingsOverview';
import {
  buildHoldingDecision,
  buildHoldingDecisionFromRankless,
  detectIntradayGiveBack,
  HOLDING_ACTION_TONE,
  sortHoldingDecisions,
} from '../holdingDecision';

const strongItem = (over: Partial<FourPriceRankItem> = {}): FourPriceRankItem => ({
  stockCode: '600001',
  stockName: '测试股',
  anchorClose: 10,
  expectedClose: 10.8,
  expectedPct: 8,
  open: 10.1,
  high: 11,
  low: 9.9,
  close: 10.8,
  amplitudePct: 11,
  probUp: 72,
  engineTier: 'engine',
  targetDate: '2026-12-15',
  predictedAt: '2026-12-12T20:00:00',
  ...over,
});

const weakItem = (over: Partial<FourPriceRankItem> = {}): FourPriceRankItem =>
  strongItem({
    open: 10.3,
    high: 10.6,
    low: 9.5,
    close: 9.6,
    expectedClose: 9.6,
    expectedPct: -4,
    probUp: 26,
    ...over,
  });

const holding = (over: Partial<HoldingView> = {}): HoldingView => ({
  source: 'sim',
  lockedStockId: null,
  code: '600001',
  symbol: '600001',
  name: '测试股',
  quantity: 1000,
  availableQuantity: 1000,
  avgCost: 9.5,
  price: 10,
  prevClose: 9.9,
  dayChangePct: 1,
  pnlPct: 5,
  marketValue: 10000,
  stopLoss: null,
  takeProfit: null,
  stopRuleId: null,
  takeRuleId: null,
  stopState: 'normal',
  takeState: 'normal',
  alertState: 'normal',
  portfolioBacked: true,
  portfolioSymbol: null,
  portfolioMarket: null,
  pendingImport: false,
  ...over,
});

describe('holdingDecision', () => {
  it('引擎档强信号 + 持仓 → 可加仓，且带真实股数与执行位', () => {
    const d = buildHoldingDecision(strongItem(), holding());
    expect(d.isHolding).toBe(true);
    expect(d.action).toBe('add');
    expect(d.reliable).toBe(true);
    expect(d.quantity).toBe(1000);
    expect(d.availableQty).toBe(1000);
    expect(d.pnlPct).toBe(5);
    expect(d.stopLoss).not.toBeNull();
    expect(d.targetPrice).not.toBeNull();
    expect(d.blocked).toBe(false);
  });

  it('面板档看多对加仓一票否决 → 降级为持有，理由写明不可信', () => {
    const d = buildHoldingDecision(strongItem({ engineTier: 'kronos' }), holding());
    expect(d.action).toBe('hold');
    expect(d.reliable).toBe(false);
    expect(d.tierLabel).toBe('面板档');
    expect(d.reasons.join('')).toContain('不触发加仓');
  });

  it('跌破止损（breach）强制卖出，凌驾于看多信号', () => {
    const d = buildHoldingDecision(strongItem(), holding({ alertState: 'breach', stopState: 'breach' }));
    expect(d.action).toBe('sell');
    expect(d.reasons.join('')).toContain('止损');
  });

  it('四价偏空 + 持仓 → 减仓', () => {
    const d = buildHoldingDecision(weakItem(), holding());
    expect(d.action).toBe('reduce');
    expect(HOLDING_ACTION_TONE[d.action]).toBe('success');
  });

  it('深套（浮亏>8%）时看多也降级为减仓，不摊薄', () => {
    const d = buildHoldingDecision(strongItem(), holding({ pnlPct: -12 }));
    expect(d.action).toBe('reduce');
    expect(d.reasons.join('')).toContain('浮亏');
  });

  it('空仓票只给关注/回避，不给买卖', () => {
    const watch = buildHoldingDecision(strongItem(), null);
    expect(watch.isHolding).toBe(false);
    expect(watch.action).toBe('watch');
    const avoid = buildHoldingDecision(weakItem(), null);
    expect(avoid.action).toBe('avoid');
  });

  it('T+1 不可卖 → 卖出单冻结并给出原因', () => {
    const d = buildHoldingDecision(weakItem(), holding({ availableQuantity: 0 }));
    expect(d.action).toBe('reduce');
    expect(d.blocked).toBe(true);
    expect(d.blockReason).toContain('T+1');
  });

  it('加仓遇可用资金为负 → 冻结', () => {
    const d = buildHoldingDecision(strongItem(), holding(), { availableCash: -57600 });
    expect(d.action).toBe('add');
    expect(d.blocked).toBe(true);
    expect(d.blockReason).toContain('资金');
  });

  it('未入榜持仓也能出决策（修复决策区恒为空的 bug）', () => {
    const d = buildHoldingDecisionFromRankless(holding({ code: '002027', name: '分众传媒', pnlPct: 2.3 }));
    expect(d.code).toBe('002027');
    expect(d.isHolding).toBe(true);
    expect(d.action).toBe('hold');
    expect(d.tierLabel).toBe('未入榜');
    expect(d.reliable).toBe(false);
    expect(d.quantity).toBe(1000);
    expect(d.reasons.join('')).toContain('未进入四价榜');
  });

  it('未入榜持仓触及止损 → 卖出；深套 → 减仓', () => {
    expect(buildHoldingDecisionFromRankless(holding({
      alertState: 'breach', stopState: 'breach', stopLoss: 9.8,
    })).action).toBe('sell');
    expect(buildHoldingDecisionFromRankless(holding({ pnlPct: -12 })).action).toBe('reduce');
  });

  it('未入榜卖出同样受可卖数量/T+1 门禁', () => {
    const d = buildHoldingDecisionFromRankless(holding({
      alertState: 'breach', stopState: 'breach', availableQuantity: 0,
    }));
    expect(d.blocked).toBe(true);
    expect(d.blockReason).toContain('T+1');
  });

  it('排序把要动手的卖出/减仓放最前，观察/回避放最后', () => {
    const list = [
      buildHoldingDecision(strongItem(), null), // watch
      buildHoldingDecision(weakItem(), holding()), // reduce
      buildHoldingDecision(strongItem(), holding()), // add
      buildHoldingDecision(strongItem(), holding({ alertState: 'breach' })), // sell
    ];
    const sorted = sortHoldingDecisions(list);
    expect(sorted.map((d) => d.action)).toEqual(['sell', 'reduce', 'add', 'watch']);
  });
});

describe('日内冲高回落保护（2026-12-19 迭代）', () => {
  // 截图案例：成本 6.40，盘中最高 6.96，收盘 6.20，浮亏约 -3.1%
  const giveBackHolding = (over: Partial<HoldingView> = {}): HoldingView =>
    holding({
      code: '002086',
      name: '东方海洋',
      avgCost: 6.4,
      price: 6.2,
      dayHigh: 6.96,
      pnlPct: -3.13,
      ...over,
    });

  it('detectIntradayGiveBack: 盘中浮盈达标 + 现价明显回撤 → 命中', () => {
    const g = detectIntradayGiveBack(giveBackHolding());
    expect(g).not.toBeNull();
    expect(g!.dayHigh).toBe(6.96);
    expect(g!.peakPnlPct).toBeCloseTo(8.75, 1);
    expect(g!.drawdownPct).toBeCloseTo(10.92, 1);
    expect(g!.stillProfitable).toBe(false); // 收盘已跌破成本
  });

  it('detectIntradayGiveBack: 高点浮盈不足阈值 → 不触发', () => {
    // 高点 6.50 相对成本 6.40 仅 +1.6%，不到默认 5%
    expect(detectIntradayGiveBack(giveBackHolding({ dayHigh: 6.5 }))).toBeNull();
  });

  it('detectIntradayGiveBack: 回撤不足阈值 → 不触发', () => {
    // 高点 6.96，现价 6.90，回撤仅 0.9%，不到默认 2.5%
    expect(detectIntradayGiveBack(giveBackHolding({ price: 6.9, pnlPct: 7.8 }))).toBeNull();
  });

  it('detectIntradayGiveBack: 行情缺失 dayHigh → 安全返回 null', () => {
    expect(detectIntradayGiveBack(giveBackHolding({ dayHigh: null }))).toBeNull();
    expect(detectIntradayGiveBack(giveBackHolding({ dayHigh: undefined }))).toBeNull();
  });

  it('detectIntradayGiveBack: 支持自定义阈值', () => {
    // 高点浮盈 2.3%、回撤 1.1%：默认不触发，放低阈值后触发
    const h = giveBackHolding({ dayHigh: 6.55, price: 6.48 });
    expect(detectIntradayGiveBack(h)).toBeNull();
    const g = detectIntradayGiveBack(h, { triggerPct: 2, drawdownPct: 1 });
    expect(g).not.toBeNull();
    expect(g!.stillProfitable).toBe(true);
  });

  it('未入榜持仓冲高回落 → reduce，理由写明高点与回撤（截图核心场景）', () => {
    const d = buildHoldingDecisionFromRankless(giveBackHolding());
    expect(d.action).toBe('reduce');
    expect(d.headline).toContain('冲高回落');
    expect(d.giveBack).not.toBeNull();
    expect(d.reasons.join('')).toContain('6.96');
    expect(d.reasons.join('')).toContain('跌破成本');
  });

  it('未入榜持仓冲高回落但仍盈利 → 措辞为锁定利润', () => {
    const d = buildHoldingDecisionFromRankless(giveBackHolding({ price: 6.6, pnlPct: 3.1 }));
    expect(d.action).toBe('reduce');
    expect(d.giveBack!.stillProfitable).toBe(true);
    expect(d.reasons.join('')).toContain('锁定利润');
  });

  it('破位(breach) 仍凌驾于回吐保护之上 → sell', () => {
    const d = buildHoldingDecisionFromRankless(giveBackHolding({
      alertState: 'breach', stopState: 'breach', stopLoss: 6.3,
    }));
    expect(d.action).toBe('sell');
  });

  it('深套(<-8%) 优先于回吐 → 理由为深套', () => {
    const d = buildHoldingDecisionFromRankless(giveBackHolding({ pnlPct: -12, price: 5.6 }));
    expect(d.action).toBe('reduce');
    expect(d.reasons.join('')).toContain('浮亏已超 8%');
  });

  it('榜单路径同样接入回吐保护 → reduce', () => {
    const d = buildHoldingDecision(weakItem(), giveBackHolding());
    expect(d.action).toBe('reduce');
    expect(d.giveBack).not.toBeNull();
    expect(d.entry).toContain('冲高回落');
  });

  // ---- 当日买入 T+1 锁仓 + 回吐：文案必须是「今日锁定、明日预案」，而非自相矛盾的「减仓锁定利润」----

  it('T+1 锁仓 + 回吐且已跌破成本 → 明日成本价保本，不出现自相矛盾的「减仓锁定利润」', () => {
    // 截图案例：当日 6.40 买入，盘中 6.96，收盘 6.20，T+1 当日不可卖
    const d = buildHoldingDecisionFromRankless(giveBackHolding({ availableQuantity: 0, stopLoss: 6.08 }));
    expect(d.action).toBe('reduce'); // 方向仍正确：应减仓
    expect(d.blocked).toBe(true);
    expect(d.headline).toContain('今日锁仓');
    expect(d.headline).not.toContain('减仓锁定利润');
    expect(d.reasons.join('')).toContain('T+1 锁定不可卖');
    expect(d.reasons.join('')).toContain('成本价 6.40'); // 明日保本参考价
    expect(d.reasons.join('')).toContain('跌破止损 6.08');
    expect(d.entry).toContain('6.40 附近减仓保本');
    expect(d.entry).toContain('今日 T+1 不可卖');
  });

  it('T+1 锁仓 + 回吐但仍盈利 → 明日保护价（protectPrice）减仓，死字段被用起来', () => {
    // 高点 6.96，回撤阈值 2.5% → protectPrice ≈ 6.79；现价 6.60 仍 > 成本 6.40
    const d = buildHoldingDecisionFromRankless(giveBackHolding({
      availableQuantity: 0, price: 6.6, pnlPct: 3.1,
    }));
    expect(d.blocked).toBe(true);
    expect(d.giveBack!.stillProfitable).toBe(true);
    const expectedProtect = (6.96 * (1 - 0.025)).toFixed(2); // 6.79
    expect(d.reasons.join('')).toContain(`保护价 ${expectedProtect}`);
    expect(d.reasons.join('')).toContain('锁定剩余利润');
    expect(d.entry).toContain(`${expectedProtect} 附近减仓锁定利润`);
    expect(d.headline).not.toContain('减仓锁定利润');
  });

  it('昨仓可卖 + 回吐（非 T+1）→ 保持原「减仓锁定利润」口径，不受影响', () => {
    // availableQuantity 默认 1000（昨仓），blocked=false → 当日可执行，维持原文案
    const d = buildHoldingDecisionFromRankless(giveBackHolding({ price: 6.6, pnlPct: 3.1 }));
    expect(d.blocked).toBe(false);
    expect(d.headline).toContain('冲高回落，减仓锁定利润');
    expect(d.entry).toContain('冲高回落，减仓锁定');
    expect(d.entry).not.toContain('T+1');
  });

  it('榜单路径 T+1 锁仓 + 回吐 → 同样切换明日预案（两路径文案一致）', () => {
    const d = buildHoldingDecision(weakItem(), giveBackHolding({ availableQuantity: 0, stopLoss: 6.08 }));
    expect(d.action).toBe('reduce');
    expect(d.blocked).toBe(true);
    expect(d.headline).toContain('今日锁仓');
    expect(d.headline).not.toContain('减仓锁定利润');
    expect(d.reasons.join('')).toContain('成本价 6.40');
    expect(d.entry).toContain('今日 T+1 不可卖');
  });
});
