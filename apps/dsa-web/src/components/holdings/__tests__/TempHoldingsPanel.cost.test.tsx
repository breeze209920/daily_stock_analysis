/**
 * 临时持仓「买入价 × 股数」记账口径 + 存量成本异常修正测试。
 * BUG 背景：旧口径把用户填的「买入价 56.34」当成「总金额」，
 * 按 56.34/100=0.563 记账导致真实持仓成本 0.56、浮盈 +9912%。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { TempCandidate } from '../../../api/tempHoldings';

const { confirmMock, undoMock, swrState, quoteState } = vi.hoisted(() => ({
  confirmMock: vi.fn((..._args: unknown[]) => Promise.resolve({})),
  undoMock: vi.fn((..._args: unknown[]) => Promise.resolve({})),
  swrState: { item: null as TempCandidate | null },
  quoteState: {
    price: null as number | null,
    isTrading: true,
    marketPhase: 'intraday' as string,
    tradeDate: '2026-12-18' as string | undefined,
  },
}));

vi.mock('swr', () => ({
  default: () => ({
    data: swrState.item ? {
      tradeDate: '2026-12-16',
      items: [swrState.item],
      generated: 5, expired: 0, error: null, errorCode: null,
    } : undefined,
    error: undefined, isLoading: false, isValidating: false, mutate: vi.fn(() => Promise.resolve()),
  }),
}));

vi.mock('../../../hooks/useTempHoldingsT2', () => ({ useTempHoldingsT2: () => ({ byCode: new Map() }) }));
vi.mock('../../../hooks/useMonitorAccumulation', () => ({ useMonitorAccumulation: () => ({ byCode: new Map(), hasAny: false }) }));
vi.mock('../../../hooks/useRealtimeQuote', () => ({
  useRealtimeQuotesBatch: () => ({
    quotes: quoteState.price != null
      ? new Map([['300820', {
        stockCode: '300820',
        price: quoteState.price,
        changePct: -2.3,
        isTrading: quoteState.isTrading,
        marketPhase: quoteState.marketPhase,
        tradeDate: quoteState.tradeDate,
        updatedAt: '2026-12-18T15:00:00+08:00',
      }]])
      : new Map(),
  }),
}));
vi.mock('../../../hooks/useLowEntrySignal', () => ({
  useLowEntrySignal: () => ({ signal: null, flashing: false, firstHitAt: null, acknowledge: vi.fn() }),
}));

vi.mock('../../../api/tempHoldings', async (importOriginal) => {
  const orig = await importOriginal<typeof import('../../../api/tempHoldings')>();
  return {
    ...orig,
    tempHoldingsApi: {
      ...orig.tempHoldingsApi,
      confirm: (...args: unknown[]) => confirmMock(...args),
      undo: (...args: unknown[]) => undoMock(...args),
    },
  };
});

function makeCandidate(patch: Partial<TempCandidate> = {}): TempCandidate {
  return {
    id: 1, tradeDate: '2026-12-16', targetDate: '2026-12-17', code: '300820', name: '英杰电气',
    rank: 1, compositeScore: 99.8, lowToClosePct: 8.8, recentAccuratePct: 69,
    recentVerified: 3, accuracyLabel: '2期1标1',
    predOpen: 55.63, predHigh: 61.29, predLow: 55.63, predClose: 60.54,
    expectedPct: 4.85, fillProb: 0.34, probUp: 69, amplitudePct: 9.95,
    rangeLow: 54.89, rangeHigh: 61.48, lowToCloseAdjPct: 8.8, engineTier: 'kronos',
    status: 'pending', amount: null, quantity: null, confirmedAt: null, note: '',
    realTradeId: null, realAccountId: null, realLinkStatus: 'none', ...patch,
  };
}

import { TempHoldingsPanel } from '../TempHoldingsPanel';

describe('TempHoldingsPanel 成本口径', () => {
  beforeEach(() => {
    confirmMock.mockClear();
    undoMock.mockClear();
    quoteState.price = 56.41;
    quoteState.isTrading = true;
    quoteState.marketPhase = 'intraday';
    quoteState.tradeDate = '2026-12-18';
  });

  it('待确认态：填买入价 56.34 × 100 股 → 按总金额 5634 确认（成本价=56.34，非 0.56）', () => {
    swrState.item = makeCandidate();
    render(<TempHoldingsPanel />);
    const inputs = screen.getAllByRole('spinbutton');
    fireEvent.change(inputs[0], { target: { value: '56.34' } });  // 买入价
    fireEvent.change(inputs[1], { target: { value: '100' } });    // 股数
    expect(screen.getByText(/预计投入/)).toBeTruthy();
    fireEvent.click(screen.getByTestId('confirm-300820'));
    expect(confirmMock).toHaveBeenCalledWith('300820', 5634, 100);
  });

  it('存量错误数据：成本价远低于现价时显示修正按钮', () => {
    quoteState.price = 56.41;
    swrState.item = makeCandidate({
      status: 'confirmed', amount: 56.34, quantity: 100,
      realTradeId: 9001, realAccountId: 1, realLinkStatus: 'linked',
    });
    render(<TempHoldingsPanel />);
    expect(screen.getByTestId('rebook-300820')).toBeTruthy();
  });

  it('收盘后无实时行情仍显示修正按钮（成本<1元判定）', () => {
    quoteState.price = null;  // 收盘后拿不到现价
    swrState.item = makeCandidate({
      status: 'confirmed', amount: 56.34, quantity: 100,
      realTradeId: 9001, realAccountId: 1, realLinkStatus: 'linked',
    });
    render(<TempHoldingsPanel />);
    expect(screen.getByTestId('rebook-300820')).toBeTruthy();
  });

  it('修正按钮：先撤销旧账本，再按 买入价×股数 重建（成本恢复为买入价）', async () => {
    quoteState.price = 56.41;
    swrState.item = makeCandidate({
      status: 'confirmed', amount: 56.34, quantity: 100,
      realTradeId: 9001, realAccountId: 1, realLinkStatus: 'linked',
    });
    render(<TempHoldingsPanel />);
    fireEvent.click(screen.getByTestId('rebook-300820'));
    await waitFor(() => {
      expect(undoMock).toHaveBeenCalledWith('300820');
      expect(confirmMock).toHaveBeenCalledWith('300820', 5634, 100);
    });
  });

  it('成本正常时不显示修正按钮', () => {
    quoteState.price = 56.41;
    swrState.item = makeCandidate({
      status: 'confirmed', amount: 5634, quantity: 100, realLinkStatus: 'linked',
    });
    render(<TempHoldingsPanel />);
    expect(screen.queryByTestId('rebook-300820')).toBeNull();
  });

  it('非交易时段把行情价标成最近收盘，不用旧收盘价做现价时点判定', () => {
    quoteState.price = 56.41;
    quoteState.isTrading = false;
    quoteState.marketPhase = 'non_trading';
    quoteState.tradeDate = '2026-12-18';
    swrState.item = makeCandidate();
    render(<TempHoldingsPanel />);

    const basis = screen.getByTestId('quote-basis-300820');
    expect(basis).toHaveTextContent('最新收盘');
    expect(basis).toHaveTextContent('12-18');
    expect(screen.getByTestId('entry-grade-300820')).toHaveTextContent('待开盘');
    expect(screen.getByTestId('entry-headline-300820')).toHaveTextContent('最近收盘价');
    expect(screen.queryByText(/价位合理，可小仓试探/)).toBeNull();
    expect(screen.queryByText(/现价贴近低点/)).toBeNull();
  });
});
