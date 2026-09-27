import { describe, expect, it } from 'vitest';
import type { SimLedgerEntry } from '../../../types/sim';
import { groupSimLedgerEntries } from '../SimCapitalPanel';

const entry = (overrides: Partial<SimLedgerEntry>): SimLedgerEntry => ({
  id: 1,
  eventType: 'buy',
  amount: 0,
  cashAfter: 100000,
  frozenAfter: 0,
  refType: 'order',
  refId: 1,
  orderId: 1,
  symbol: '600519',
  name: '贵州茅台',
  market: 'cn',
  side: 'buy',
  orderType: 'market',
  quantity: 100,
  quantityFilled: 100,
  referencePrice: 1500,
  avgFillPrice: 1500,
  orderStatus: 'filled',
  source: 'auto',
  reason: '入选标的',
  note: '',
  createdAt: '2026-09-26T10:00:00Z',
  ...overrides,
});

describe('groupSimLedgerEntries', () => {
  it('merges an order freeze and settlement into one row', () => {
    const groups = groupSimLedgerEntries([
      entry({ id: 2, eventType: 'buy', amount: 95.29, cashAfter: 67980.44, frozenAfter: 0, note: '买入成交 8800@8.46' }),
      entry({ id: 1, eventType: 'freeze', amount: -73417.28, cashAfter: 67885.15, frozenAfter: 73417.28, note: '下单冻结资金' }),
    ]);

    expect(groups).toHaveLength(1);
    expect(groups[0].typeLabel).toBe('买入 / 买入冻结');
    expect(groups[0].entries).toHaveLength(2);
    expect(groups[0].entries[0].eventType).toBe('freeze');
    expect(groups[0].cashDelta).toBeCloseTo(-73321.99, 2);
    expect(groups[0].cashAfter).toBe(67980.44);
    expect(groups[0].frozenAfter).toBe(0);
  });

  it('keeps deposits as separate ledger branches', () => {
    const groups = groupSimLedgerEntries([
      entry({
        id: 3,
        eventType: 'deposit',
        amount: 50000,
        cashAfter: 150000,
        orderId: null,
        refType: 'account',
        refId: null,
        symbol: '',
        name: '',
        side: '',
        quantity: 0,
        quantityFilled: 0,
        referencePrice: 0,
        avgFillPrice: 0,
        source: '',
        reason: '',
        note: '模拟资金入金',
      }),
    ]);

    expect(groups).toHaveLength(1);
    expect(groups[0].typeLabel).toBe('入金');
    expect(groups[0].cashDelta).toBe(50000);
  });

  it('places deposits above buy orders', () => {
    const groups = groupSimLedgerEntries([
      entry({ id: 5, eventType: 'freeze', amount: -1000, orderId: 1 }),
      entry({
        id: 4,
        eventType: 'deposit',
        amount: 100000,
        cashAfter: 100000,
        orderId: null,
        refType: 'account',
        refId: null,
        symbol: '',
        name: '',
        side: '',
        quantity: 0,
        quantityFilled: 0,
        referencePrice: 0,
        avgFillPrice: 0,
        source: '',
        reason: '',
        note: '初始模拟资金入账',
      }),
    ]);

    expect(groups[0].typeLabel).toBe('入金');
    expect(groups[1].typeLabel).toBe('买入冻结');
  });
});
