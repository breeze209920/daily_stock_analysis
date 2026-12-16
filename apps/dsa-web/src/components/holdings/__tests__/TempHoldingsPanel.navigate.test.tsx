/**
 * 临时持仓卡片「点击个股名进入中控台浏览」入口测试。
 * 入口与真实持仓一致：走 onSelectStock(code, name)，而非独立路由页。
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { TempCandidate } from '../../../api/tempHoldings';

const { selectStockMock } = vi.hoisted(() => ({ selectStockMock: vi.fn() }));

vi.mock('swr', () => ({
  default: () => ({
    data: {
      tradeDate: '2026-12-16',
      items: [makeCandidate()],
      generated: 5,
      expired: 0,
      error: null,
      errorCode: null,
    },
    error: undefined,
    isLoading: false,
    isValidating: false,
    mutate: vi.fn(),
  }),
}));

vi.mock('../../../hooks/useTempHoldingsT2', () => ({
  useTempHoldingsT2: () => ({ byCode: new Map() }),
}));
vi.mock('../../../hooks/useMonitorAccumulation', () => ({
  useMonitorAccumulation: () => ({ byCode: new Map(), hasAny: false }),
}));
vi.mock('../../../hooks/useRealtimeQuote', () => ({
  useRealtimeQuotesBatch: () => ({ quotes: new Map() }),
}));

vi.mock('../../../hooks/useLowEntrySignal', () => ({
  useLowEntrySignal: () => ({ signal: null, flashing: false, firstHitAt: null, acknowledge: vi.fn() }),
}));

function makeCandidate(): TempCandidate {
  return {
    id: 1,
    tradeDate: '2026-12-16',
    targetDate: '2026-12-17',
    code: '603803',
    name: '瑞斯康达',
    rank: 4,
    compositeScore: 98.5,
    lowToClosePct: 2.5,
    recentAccuratePct: 69,
    recentVerified: 3,
    accuracyLabel: '2期1标1',
    predOpen: 8.8,
    predHigh: 9.35,
    predLow: 8.56,
    predClose: 9.02,
    expectedPct: 2.62,
    fillProb: 0.42,
    probUp: 69,
    amplitudePct: 9.15,
    rangeLow: 8.65,
    rangeHigh: 9.01,
    lowToCloseAdjPct: 2.27,
    engineTier: 'kronos',
    status: 'pending',
    amount: null,
    quantity: null,
    confirmedAt: null,
    note: '',
    realTradeId: null,
    realAccountId: null,
    realLinkStatus: 'none',
  };
}

import { TempHoldingsPanel } from '../TempHoldingsPanel';

describe('TempHoldingsPanel 个股名进入中控台浏览（与真实持仓一致）', () => {
  beforeEach(() => selectStockMock.mockClear());

  it('点击股票名走 onSelectStock(code, name)', () => {
    render(<TempHoldingsPanel onSelectStock={selectStockMock} />);
    const link = screen.getByTestId('stock-link-603803');
    expect(link).toBeTruthy();
    fireEvent.click(link);
    expect(selectStockMock).toHaveBeenCalledWith('603803', '瑞斯康达');
  });

  it('未传 onSelectStock 时点击不抛错', () => {
    render(<TempHoldingsPanel />);
    fireEvent.click(screen.getByTestId('stock-link-603803'));
  });
});
