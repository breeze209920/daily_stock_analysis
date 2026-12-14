import { describe, expect, it } from 'vitest';
import type { FourPriceRankItem } from '../../api/jiayiScore';
import type { HoldingView } from '../../hooks/useHoldingsOverview';
import {
  buildHoldingDecision,
  buildHoldingDecisionFromRankless,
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
