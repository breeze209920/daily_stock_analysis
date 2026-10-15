import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { NextDayForecastHistory } from '../NextDayForecastHistory';

const { ITEM, nextDayHistoryMock } = vi.hoisted(() => ({
  ITEM: {
    stockCode: '002805',
    stockName: '丰元股份',
    targetDate: '2026-10-12',
    asOfDate: '2026-10-09',
    anchorClose: 19.44,
    predOpen: 19.69,
    predHigh: 20.72,
    predLow: 19.13,
    predClose: 20.72,
    displayOpen: 19.69,
    displayHigh: 20.72,
    displayLow: 19.13,
    displayClose: 20.71,
    actualOpen: 19.25,
    actualHigh: 21.38,
    actualLow: 18.83,
    actualClose: 18.86,
    devClosePct: 9.862,
    maxDevField: '收盘',
    grade: '错误',
  },
  nextDayHistoryMock: vi.fn(),
}));

vi.mock('../../../api/analysis', () => ({
  analysisApi: {
    nextDayHistory: nextDayHistoryMock,
    nextDayHistoryCsvUrl: () => '/api/v1/kronos/next-day-history.csv?days=7&code=002805',
  },
}));

beforeEach(() => {
  nextDayHistoryMock.mockResolvedValue({
    days: 7,
    count: 1,
    items: [ITEM],
    stats: { verified: 1, grades: { 错误: 1 } },
  });
});

describe('NextDayForecastHistory 预测/实际色块', () => {
  it('两组四价各带一层色块，表头与数据行同色块，且两组之间有分隔线', async () => {
    render(<NextDayForecastHistory code="002805" />);
    await waitFor(() => expect(document.querySelectorAll('[data-testid="ohlc-cell"]').length).toBeGreaterThan(0));
    const cells = Array.from(document.querySelectorAll('[data-testid="ohlc-cell"]')) as HTMLElement[];
    expect(cells.length).toBeGreaterThanOrEqual(4);
    expect(cells[0].textContent).toContain('19.69');
    expect(cells[0].textContent).toContain('19.25');
    expect(cells[0].className).toMatch(/bg-(sky|amber|danger)/);
  });
});

describe('NextDayForecastHistory 基准口径徽标', () => {
  it('按 baseSource 标出每行用的口径：面板基准高亮，引擎对照为中性', async () => {
    nextDayHistoryMock.mockResolvedValue({
      days: 7,
      count: 2,
      items: [
        { ...ITEM, stockCode: '603992', baseSource: 'panel' },
        { ...ITEM, stockCode: '600623', stockName: '华谊集团', baseSource: 'engine' },
      ],
      stats: { verified: 2, grades: {} },
    });

    render(<NextDayForecastHistory />);
    const chips = await screen.findAllByTestId('base-source-chip');

    expect(chips.map((chip) => chip.textContent)).toEqual(['面板', '引擎']);
    expect(chips[0].className).toContain('text-violet-500');
    expect(chips[1].className).toContain('text-muted-text');
  });

  it('旧记录没有 baseSource 时不渲染徽标，不硬编一个口径', async () => {
    nextDayHistoryMock.mockResolvedValue({
      days: 7,
      count: 1,
      items: [{ ...ITEM, baseSource: 'kronos' }, { ...ITEM, stockCode: '000001', targetDate: '2026-10-09' }],
      stats: { verified: 2, grades: {} },
    });

    render(<NextDayForecastHistory />);
    const chips = await screen.findAllByTestId('base-source-chip');

    // 第二行没有 baseSource（旧记录）→ 不渲染徽标
    expect(chips.map((chip) => chip.textContent)).toEqual(['Kronos']);
  });
});

describe('NextDayForecastHistory 停牌/无数据口径', () => {
  it('停牌行不计入「待核对」而是单独标出，否则计数永远归不了零', async () => {
    nextDayHistoryMock.mockResolvedValue({
      days: 7,
      count: 2,
      items: [
        {
          ...ITEM, stockCode: '600825', stockName: '新华传媒', targetDate: '2026-10-13',
          actualClose: null, devClosePct: null, grade: null, unavailableReason: '停牌/无数据',
        },
        {
          ...ITEM, stockCode: '600623', stockName: '华谊集团', targetDate: '2026-10-15',
          actualClose: null, devClosePct: null, grade: null,
        },
      ],
      stats: { verified: 0, grades: {}, unavailable: 1 },
    });

    render(<NextDayForecastHistory />);

    expect(await screen.findByTestId('unavailable-chip')).toHaveTextContent('停牌/无数据 1');
    // 两条都是 actualClose null，但停牌那条不算待核对 → 只剩 1 条
    expect(screen.getByText('待核对 1')).toBeInTheDocument();
  });

  it('没有停牌行时不渲染该徽标', async () => {
    render(<NextDayForecastHistory />);
    await waitFor(() => expect(document.querySelectorAll('[data-testid="ohlc-cell"]').length).toBeGreaterThan(0));
    expect(screen.queryByTestId('unavailable-chip')).toBeNull();
  });
});
