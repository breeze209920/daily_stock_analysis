import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { NextDayForecastHistory } from '../NextDayForecastHistory';

const { ITEM, nextDayHistoryMock, nextDayLiveMock } = vi.hoisted(() => ({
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
  nextDayLiveMock: vi.fn(),
}));

vi.mock('../../../api/analysis', () => ({
  analysisApi: {
    nextDayHistory: nextDayHistoryMock,
    nextDayHistoryCsvUrl: () => '/api/v1/kronos/next-day-history.csv?days=7&code=002805',
    nextDayLive: nextDayLiveMock,
  },
}));

beforeEach(() => {
  nextDayHistoryMock.mockResolvedValue({
    days: 7,
    count: 1,
    items: [ITEM],
    stats: { verified: 1, grades: { 错误: 1 } },
  });
  // 默认返回「已收盘」空视图：盘中用例会单独覆盖；收盘态不会再排定时器，测试结束后不留悬挂 timer。
  nextDayLiveMock.mockResolvedValue({
    targetDate: '2026-10-29',
    session: 'closed',
    isTrading: false,
    latencyMs: 18,
    summary: { monitored: 0, trading: 0, closed: 0, breachedHigh: 0, breachedLow: 0, alerting: 0, pending: 0 },
    items: [],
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

describe('NextDayForecastHistory 明细表列顺序', () => {
  it('按 标的 → 口径 → 目标日 排列，四价表头保留「上=预测 下=实际」说明', async () => {
    nextDayHistoryMock.mockResolvedValue({
      days: 7,
      count: 1,
      items: [{ ...ITEM, baseSource: 'kronos' }],
      stats: { verified: 1, grades: {} },
    });

    render(<NextDayForecastHistory code="002805" />);
    await waitFor(() => expect(document.querySelectorAll('[data-testid="ohlc-cell"]').length).toBeGreaterThan(0));

    const headers = Array.from(document.querySelectorAll('thead th')).map((th) => th.textContent ?? '');
    expect(headers[0]).toContain('标的');
    expect(headers[1]).toContain('口径');
    expect(headers[2]).toContain('目标日');
    expect(headers[3]).toContain('开');
    expect(headers[3]).toContain('002805');
    expect(headers[3]).toContain('丰元股份');
    expect(headers[3]).toContain('上=预测 下=实际');

    // 表体同一行保持同名顺序，并同时给出代码与名称
    const firstRow = document.querySelector('tbody tr') as HTMLElement;
    expect(firstRow.textContent).toContain('002805');
    expect(firstRow.textContent).toContain('丰元股份');
    expect(firstRow.textContent).toContain('Kronos');

    // 表头列数必须与数据行一致：右侧「收盘偏离 / 偏离最大 / 定级」三列原先缺表头，导致错位。
    expect(headers).toHaveLength(7);
    expect(headers[4]).toContain('收盘偏离');
    expect(headers[5]).toContain('偏离最大');
    expect(headers[6]).toContain('定级');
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

describe('NextDayForecastHistory 入库后实时风控', () => {
  it('盘中跌破预测下沿时给出醒目提醒，并展示运行高/低/最新', async () => {
    nextDayLiveMock.mockResolvedValue({
      targetDate: '2026-10-29',
      session: 'trading',
      isTrading: true,
      updatedAt: '2026-10-29 10:31:02',
      latencyMs: 42,
      summary: { monitored: 1, trading: 1, closed: 0, breachedHigh: 0, breachedLow: 1, alerting: 1, pending: 0 },
      items: [
        {
          stockCode: '600623',
          stockName: '华谊集团',
          targetDate: '2026-10-29',
          phase: 'trading',
          final: false,
          riskLevel: 'danger',
          alerts: [
            { level: 'danger', code: 'broke_predicted_low', text: '实际最低 7.72 已跌破预测最低 7.97，预测下限失效，注意下行风险' },
          ],
          prediction: { open: 8.06, high: 8.19, low: 7.97, close: 8.06, prevClose: 8.05, targetDate: '2026-10-29' },
          track: {
            open: 8.05, high: 8.06, low: 7.72, last: 7.84, prevClose: 8.05,
            changePct: -2.61, tradeDate: '2026-10-29', updatedAt: '2026-10-29 10:31:02',
            staleSeconds: 8, dataSource: 'eastmoney',
          },
          breach: { position: 'below', highPct: -1.59, lowPct: -3.14, lastPct: -2.73, rangePositionPct: -100, bandCovered: false },
          finalDeviation: null,
        },
      ],
    });

    render(<NextDayForecastHistory code="600623" />);

    expect(await screen.findByTestId('next-day-live-risk')).toBeInTheDocument();
    expect(await screen.findByTestId('next-day-live-alert')).toHaveTextContent('已跌破预测最低');
    const track = screen.getByTestId('next-day-live-track');
    expect(track.textContent).toContain('8.06');
    expect(track.textContent).toContain('7.72');
    expect(track.textContent).toContain('7.84');
    expect(screen.getByTestId('next-day-live-latency').textContent).toContain('42ms');
    expect(nextDayLiveMock).toHaveBeenCalledWith('600623');
  });

  it('已收盘显示当日最终值（不再刷新）并保留最终偏差', async () => {
    nextDayLiveMock.mockResolvedValue({
      targetDate: '2026-10-29',
      session: 'closed',
      isTrading: false,
      updatedAt: '2026-10-29 15:00:03',
      latencyMs: 51,
      summary: { monitored: 1, trading: 0, closed: 1, breachedHigh: 0, breachedLow: 1, alerting: 0, pending: 0 },
      items: [
        {
          stockCode: '688655',
          stockName: '迅捷兴',
          targetDate: '2026-10-29',
          phase: 'closed',
          final: true,
          riskLevel: 'closed',
          alerts: [],
          prediction: { open: 49.57, high: 51.95, low: 44.94, close: 50.38, prevClose: 49.9, targetDate: '2026-10-29' },
          track: {
            open: 48.2, high: 51.03, low: 45.54, last: 45.57, prevClose: 49.9,
            changePct: -8.68, tradeDate: '2026-10-29', updatedAt: '2026-10-29 15:00:03',
            staleSeconds: 3, dataSource: 'eastmoney',
          },
          breach: { position: 'below', highPct: -1.77, lowPct: 1.22, lastPct: 10.56, rangePositionPct: -100, bandCovered: false },
          finalDeviation: {
            source: 'actual',
            actual: { open: 48.2, high: 51.03, low: 45.54, close: 45.57 },
            openPct: 2.84, highPct: 1.8, lowPct: -1.32, closePct: 10.56,
          },
        },
      ],
    });

    render(<NextDayForecastHistory code="688655" />);

    expect(await screen.findByTestId('next-day-live-closed')).toHaveTextContent('已收盘 · 当日最终值（不再刷新）');
    expect(screen.getByTestId('next-day-live-risk')).toHaveTextContent('最终偏差（预测−实际）');
    expect(screen.getByTestId('next-day-live-risk')).toHaveTextContent('+10.56%');
    expect(screen.getByTestId('next-day-live-risk')).toHaveTextContent('台账实际值');
  });
});
