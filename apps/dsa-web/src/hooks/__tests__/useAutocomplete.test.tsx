/**
 * useAutocomplete hook tests.
 */

import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useAutocomplete } from '../useAutocomplete';
import type { StockIndexItem } from '../../types/stockIndex';

const searchStocksMock = vi.fn();

vi.mock('../../utils/searchStocks', () => ({
  searchStocks: (...args: unknown[]) => searchStocksMock(...args),
}));

const mockIndex: StockIndexItem[] = [
  {
    canonicalCode: '600519.SH',
    displayCode: '600519',
    nameZh: '贵州茅台',
    pinyinFull: 'guizhoumaotai',
    pinyinAbbr: 'gzmt',
    aliases: ['茅台'],
    market: 'CN',
    assetType: 'stock',
    active: true,
    popularity: 100,
  },
];

describe('useAutocomplete', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('activates runtime fallback when search throws', () => {
    searchStocksMock.mockImplementation(() => {
      throw new Error('Search exploded');
    });

    const { result } = renderHook(() => useAutocomplete(mockIndex, { debounceMs: 10 }));

    act(() => {
      result.current.setQuery('600519');
    });

    act(() => {
      vi.advanceTimersByTime(10);
    });

    expect(result.current.runtimeFallback).toBe(true);
    expect(result.current.error).toBeInstanceOf(Error);
    expect(result.current.isOpen).toBe(false);
    expect(result.current.suggestions).toEqual([]);
  });

  it('keeps suggestions open without auto-highlighting the first result', () => {
    searchStocksMock.mockReturnValue([
      {
        canonicalCode: '600519.SH',
        displayCode: '600519',
        nameZh: '贵州茅台',
        market: 'CN',
        matchType: 'exact',
        matchField: 'code',
        score: 100,
      },
    ]);

    const { result } = renderHook(() => useAutocomplete(mockIndex, { debounceMs: 10 }));

    act(() => {
      result.current.setQuery('600519');
    });

    act(() => {
      vi.advanceTimersByTime(10);
    });

    expect(result.current.isOpen).toBe(true);
    expect(result.current.suggestions).toHaveLength(1);
    expect(result.current.highlightedIndex).toBe(-1);
  });

  it('clears suggestions when the query is shorter than minLength', () => {
    searchStocksMock.mockReturnValue([]);
    const { result } = renderHook(() => useAutocomplete(mockIndex, { debounceMs: 10, minLength: 3 }));

    act(() => {
      result.current.setQuery('60');
    });
    act(() => {
      vi.advanceTimersByTime(10);
    });

    expect(result.current.suggestions).toEqual([]);
    expect(result.current.isOpen).toBe(false);
    expect(result.current.highlightedIndex).toBe(-1);
    expect(searchStocksMock).not.toHaveBeenCalled();
  });

  it('debounces input and resets highlight for each new search', () => {
    searchStocksMock.mockReturnValue([
      { canonicalCode: '600519.SH', displayCode: '600519', nameZh: '贵州茅台', market: 'CN', matchType: 'exact', matchField: 'code', score: 100 },
      { canonicalCode: '600036.SH', displayCode: '600036', nameZh: '招商银行', market: 'CN', matchType: 'code', matchField: 'code', score: 90 },
    ]);
    const { result } = renderHook(() => useAutocomplete(mockIndex, { debounceMs: 10 }));

    act(() => result.current.setQuery('600519'));
    act(() => {
      vi.advanceTimersByTime(5);
    });
    act(() => result.current.setQuery('600036'));
    act(() => {
      vi.advanceTimersByTime(10);
    });

    expect(searchStocksMock).toHaveBeenCalledTimes(1);
    expect(searchStocksMock).toHaveBeenLastCalledWith('600036', mockIndex, { limit: 10 });
    expect(result.current.isOpen).toBe(true);
  });

  it('supports highlight navigation with wrap-around', () => {
    searchStocksMock.mockReturnValue([
      { canonicalCode: '600519.SH', displayCode: '600519', nameZh: '贵州茅台', market: 'CN', matchType: 'exact', matchField: 'code', score: 100 },
      { canonicalCode: '600036.SH', displayCode: '600036', nameZh: '招商银行', market: 'CN', matchType: 'code', matchField: 'code', score: 90 },
    ]);
    const { result } = renderHook(() => useAutocomplete(mockIndex, { debounceMs: 10 }));
    act(() => result.current.setQuery('600'));
    act(() => {
      vi.advanceTimersByTime(10);
    });

    act(() => result.current.highlightNext());
    expect(result.current.highlightedIndex).toBe(0);
    act(() => result.current.highlightNext());
    expect(result.current.highlightedIndex).toBe(1);
    act(() => result.current.highlightNext());
    expect(result.current.highlightedIndex).toBe(0);
    act(() => result.current.highlightPrevious());
    expect(result.current.highlightedIndex).toBe(1);
  });

  it('selects a suggestion, closes the dropdown and resets state', () => {
    searchStocksMock.mockReturnValue([
      { canonicalCode: '600519.SH', displayCode: '600519', nameZh: '贵州茅台', market: 'CN', matchType: 'exact', matchField: 'code', score: 100 },
    ]);
    const { result } = renderHook(() => useAutocomplete(mockIndex, { debounceMs: 10 }));
    act(() => result.current.setQuery('茅台'));
    act(() => {
      vi.advanceTimersByTime(10);
    });
    expect(result.current.isOpen).toBe(true);

    act(() => {
      result.current.handleSelect({ canonicalCode: '600519.SH', displayCode: '600519', nameZh: '贵州茅台', market: 'CN', matchType: 'exact', matchField: 'code', score: 100 });
    });
    expect(result.current.query).toBe('600519');
    expect(result.current.isOpen).toBe(false);

    act(() => result.current.setQuery('x'));
    act(() => {
      vi.advanceTimersByTime(10);
    });
    act(() => result.current.close());
    expect(result.current.isOpen).toBe(false);

    act(() => result.current.setHighlightedIndex(2));
    act(() => result.current.reset());
    expect(result.current.query).toBe('');
    expect(result.current.highlightedIndex).toBe(-1);
    expect(result.current.isOpen).toBe(false);
  });

  it('stops searching entirely after runtime fallback engages', () => {
    searchStocksMock.mockImplementation(() => {
      throw new Error('boom');
    });
    const { result } = renderHook(() => useAutocomplete(mockIndex, { debounceMs: 10 }));
    act(() => result.current.setQuery('600519'));
    act(() => {
      vi.advanceTimersByTime(10);
    });
    expect(result.current.runtimeFallback).toBe(true);

    act(() => result.current.setQuery('600036'));
    act(() => {
      vi.advanceTimersByTime(10);
    });
    expect(searchStocksMock).toHaveBeenCalledTimes(1);
  });
});
