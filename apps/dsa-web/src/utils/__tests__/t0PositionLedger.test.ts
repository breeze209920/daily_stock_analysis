import { describe, expect, it } from 'vitest';
import { buildT0PositionLedger } from '../t0PositionLedger';

describe('buildT0PositionLedger', () => {
  it('builds executable short and long ledgers from realtime and engine signals', () => {
    const ledger = buildT0PositionLedger({
      locked: true,
      tracked: true,
      quote: {
        stockCode: '600519',
        price: 100,
        prevClose: 98,
        turnoverRate: 12,
        isTrading: true,
        updatedAt: '2026-10-14T10:00:00Z',
      },
      signal: {
        action: 'BACK_VWAP',
        label: '贴均操作',
        reason: '回踩均价线附近，等待企稳',
        score: 55,
        vwap: 99.5,
        gridsFromVwap: -1,
        gridsFromAxis: -2,
        entryHint: '回踩 99.50 附近企稳分批低吸',
        exitHint: '反弹 101.00 附近高抛',
        stopHint: '跌破 97.50 止损T仓',
        amplitudePct: 3.2,
        turnoverRate: 12,
        volumeRatio: 1.3,
        alertLevel: 'NONE',
      },
      engineSignal: {
        stock_code: '600519',
        available: true,
        score: 72,
        medium_score: 66,
        bias: '看多',
        action_label: '持有',
        weekly_trend: 'up',
        price: 100,
        stop_loss: 96,
        target_price: 112,
        rr_ratio: 1.8,
        support_levels: [97],
        resistance_levels: [108],
        reason: '中期多头结构仍在',
      },
    });

    expect(ledger.shortTerm.label).toBe('短线台账');
    expect(ledger.shortTerm.direction).toBe('贴均操作');
    expect(ledger.shortTerm.entry).toContain('99.50');
    expect(ledger.shortTerm.stop).toContain('97.50');
    expect(ledger.shortTerm.target).toContain('101.00');
    expect(ledger.longTerm.direction).toContain('偏多');
    expect(ledger.longTerm.direction).toContain('周线偏多');
    expect(ledger.longTerm.stop).toContain('96.00');
    expect(ledger.longTerm.target).toContain('112.00');
    expect(ledger.longTerm.risk).toContain('盈亏比 1.80');
  });

  it('selects the nearest executable levels instead of the first levels in ascending arrays', () => {
    const ledger = buildT0PositionLedger({
      quote: { stockCode: '600519', price: 1254.03, prevClose: 1257.2, isTrading: false, updatedAt: '2026-10-14T15:00:00Z' },
      signal: null,
      engineSignal: {
        stock_code: '600519',
        available: true,
        score: 18,
        medium_score: 18,
        bias: '看空',
        action_label: '卖出',
        weekly_trend: 'flat',
        stop_loss: 1215.38,
        target_price: 1311.75,
        support_levels: [1170.28, 1215.38, 1248.22, 1250.8, 1263.01],
        resistance_levels: [1215.52, 1248.0, 1283.67, 1307.99],
      },
    });

    expect(ledger.longTerm.entry).toContain('1250.80');
    expect(ledger.longTerm.entry).not.toContain('1170.28');
    expect(ledger.longTerm.target).toContain('1311.75');
    expect(ledger.shortTerm.state).toBe('inactive');
    expect(ledger.shortTerm.detail).toContain('今日做T窗口关闭');
  });

  it('uses the engine price when realtime quote is missing and does not invent an unknown weekly regime', () => {
    const ledger = buildT0PositionLedger({
      signal: null,
      engineSignal: {
        stock_code: '300750',
        available: true,
        score: 42,
        medium_score: 44,
        bias: '中性',
        action_label: '观望',
        price: 298,
        support_levels: [294.61, 299, 326],
        resistance_levels: [341.81, 345.49],
      },
    });

    expect(ledger.longTerm.entry).toContain('294.61');
    expect(ledger.longTerm.target).toContain('341.81');
    expect(ledger.longTerm.direction).toContain('周线待确认');
    expect(ledger.longTerm.direction).not.toContain('周线震荡');
  });

  it('keeps a usable fallback ledger when the engine signal is unavailable', () => {
    const ledger = buildT0PositionLedger({
      quote: { stockCode: '000001', price: 10, prevClose: 9.8, isTrading: false, updatedAt: '2026-10-14T15:00:00Z' },
      signal: null,
      tracked: false,
    });

    expect(ledger.shortTerm.direction).toBe('已收盘');
    expect(ledger.longTerm.direction).toBe('等待中期引擎信号');
    expect(ledger.shortTerm.state).toBe('inactive');
    expect(ledger.shortTerm.entry).toBe('');
    expect(ledger.longTerm.stop).toContain('待支撑位补全');
  });

  it('does not duplicate medium-term levels into the closed intraday ledger', () => {
    const ledger = buildT0PositionLedger({
      quote: {
        stockCode: '600000',
        price: 9.01,
        prevClose: 9.07,
        marketPhase: 'postmarket',
        isTrading: false,
        turnoverRate: 25.71,
        updatedAt: '2026-10-14T15:00:00Z',
      },
      signal: {
        action: 'NO_TRADE',
        label: '休市',
        reason: '今日做T窗口关闭，统计结果并等待下一交易日机会',
        score: 0,
        vwap: null,
        gridsFromVwap: 0,
        gridsFromAxis: 0,
        entryHint: '',
        exitHint: '',
        stopHint: '',
        amplitudePct: 1.2,
        turnoverRate: 25.71,
        volumeRatio: 1,
        alertLevel: 'NONE',
      },
      engineSignal: {
        stock_code: '600000',
        available: true,
        score: 78,
        medium_score: 78,
        bias: '看多',
        action_label: '减仓',
        weekly_trend: 'flat',
        stop_loss: 26.93,
        target_price: 35.1,
        rr_ratio: 1.5,
        support_levels: [28.74],
        resistance_levels: [35.1],
      },
    });

    expect(ledger.shortTerm.state).toBe('inactive');
    expect(ledger.shortTerm.stop).toBe('');
    expect(ledger.shortTerm.target).toBe('');
    expect(ledger.shortTerm.detail).toContain('今日做T窗口关闭');
    expect(ledger.longTerm.stop).toContain('26.93');
    expect(ledger.longTerm.target).toContain('35.10');
    expect(ledger.longTerm.risk).toContain('换手 25.71%');
  });
});
