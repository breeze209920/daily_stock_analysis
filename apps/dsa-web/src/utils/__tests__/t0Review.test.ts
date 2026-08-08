import { describe, expect, it } from 'vitest';
import { calcT0Review, isBuyOperation } from '../t0Review';

const t = (
  symbol: string,
  operation: '买入' | '卖出',
  price: number,
  amount: number,
  deal_time = '',
  name = symbol,
) => ({ symbol, name, operation, price, amount, deal_time });

describe('calcT0Review', () => {
  it('FIFO 配对买入卖出并计算盈亏与胜率', () => {
    const result = calcT0Review([
      t('600519', '买入', 10, 100, '09:30:00', '贵州茅台'),
      t('600519', '卖出', 12, 100, '10:00:00', '贵州茅台'),
    ]);
    expect(result.totalTrades).toBe(2);
    expect(result.totalRoundTrips).toBe(1);
    expect(result.totalProfit).toBe(200);
    expect(result.winRate).toBe(100);
    expect(result.stocks[0].name).toBe('贵州茅台');
    expect(result.stocks[0].roundTrips[0]).toMatchObject({
      buyPrice: 10,
      sellPrice: 12,
      shares: 100,
      profit: 200,
    });
  });

  it('先卖出后买入的部分视为底仓卖出，不计做T盈亏', () => {
    const result = calcT0Review([
      t('600519', '卖出', 11, 100, '09:30:00'),
      t('600519', '买入', 10, 100, '10:00:00'),
      t('600519', '卖出', 12, 100, '11:00:00'),
    ]);
    expect(result.totalRoundTrips).toBe(1);
    expect(result.totalProfit).toBe(200); // 只有第二笔买入匹配到卖出
    expect(result.stocks[0].sellShares).toBe(200);
    expect(result.stocks[0].buyShares).toBe(100);
  });

  it('多批次 FIFO 逐仓配对', () => {
    const result = calcT0Review([
      t('000001', '买入', 10, 100, '09:30:00'),
      t('000001', '买入', 11, 100, '10:00:00'),
      t('000001', '卖出', 12, 150, '11:00:00'),
    ]);
    expect(result.totalRoundTrips).toBe(2);
    // 100 @ (12-10) + 50 @ (12-11)
    expect(result.totalProfit).toBe(250);
    expect(result.stocks[0].roundTrips[0].shares).toBe(100);
    expect(result.stocks[0].roundTrips[1].shares).toBe(50);
  });

  it('空成交返回全零统计', () => {
    const result = calcT0Review([]);
    expect(result.totalTrades).toBe(0);
    expect(result.totalProfit).toBe(0);
    expect(result.winRate).toBe(0);
    expect(result.stocks).toEqual([]);
  });

  it('买卖金额与净流入汇总', () => {
    const result = calcT0Review([
      t('600519', '买入', 10, 100),
      t('600519', '卖出', 12, 50),
    ]);
    expect(result.buyAmount).toBe(1000);
    expect(result.sellAmount).toBe(600);
    expect(result.netFlow).toBe(-400);
  });

  it('方向识别', () => {
    expect(isBuyOperation('买入')).toBe(true);
    expect(isBuyOperation('证券买入')).toBe(true);
    expect(isBuyOperation('卖出')).toBe(false);
  });
});
