import { beforeEach, describe, expect, it } from 'vitest';
import {
  DEFAULT_MONITOR_CHANNELS,
  useMultiStockMonitorStore,
} from '../multiStockMonitorStore';

const resetStore = () => {
  window.localStorage.clear();
  useMultiStockMonitorStore.setState({
    items: [],
    layoutLocked: false,
    layoutMode: 'auto',
    wideMode: false,
    viewMode: 'cards',
    displayFields: ['price', 'changePct', 'volume', 'turnoverRate', 'volumeRatio'],
    sortKey: 'manual',
    sortDirection: 'desc',
    groupMode: 'none',
    notificationChannels: { ...DEFAULT_MONITOR_CHANNELS },
  });
};

describe('multiStockMonitorStore', () => {
  beforeEach(resetStore);

  it('adds 24 stocks and removes one within the interaction budget', () => {
    const codes = Array.from({ length: 24 }, (_, index) =>
      String(600000 + index),
    );
    const addStarted = performance.now();
    useMultiStockMonitorStore.getState().addStocks(codes);
    const addMs = performance.now() - addStarted;

    expect(useMultiStockMonitorStore.getState().items).toHaveLength(24);
    expect(useMultiStockMonitorStore.getState().items[0]).toMatchObject({
      height: 240,
      chartPeriod: '1min',
    });
    expect(addMs).toBeLessThan(50);

    const removeStarted = performance.now();
    useMultiStockMonitorStore.getState().removeStock('600003');
    const removeMs = performance.now() - removeStarted;

    expect(useMultiStockMonitorStore.getState().items).toHaveLength(23);
    expect(useMultiStockMonitorStore.getState().items.some((item) => item.code === '600003')).toBe(false);
    expect(removeMs).toBeLessThan(50);
  });

  it('defaults to card view while new cards start on the intraday period', () => {
    expect(useMultiStockMonitorStore.getInitialState().viewMode).toBe('cards');
    useMultiStockMonitorStore.getState().addStock('600519');
    expect(useMultiStockMonitorStore.getState().items[0].chartPeriod).toBe('1min');
  });

  it('persists order, card size, buy price and alert configuration', () => {
    const store = useMultiStockMonitorStore.getState();
    store.addStocks(['600519', '000858', '601318']);
    store.moveStockBefore('601318', '600519');
    store.setHeight('601318', 440);
    store.toggleWide('601318');
    store.setChartPeriod('601318', 'day');
    store.setLayoutMode(3);
    store.toggleWideMode();
    store.setBuyPrice('601318', 42.35);
    store.updateAlertConfig('601318', {
      risePct: 5,
      fallPct: 3,
      takeProfitPrice: 48,
      stopLossPrice: 39,
      turnoverMin: 2,
      turnoverMax: 8,
      volumeRatioMin: 2.5,
    });
    store.setViewMode('cards');
    store.toggleDisplayField('amount');
    store.toggleDisplayField('bidAskRatio');
    store.setSortKey('turnoverRate');
    store.toggleSortDirection();
    store.setGroupMode('custom');
    store.togglePinned('601318');
    store.setCustomGroup('601318', '核心持仓');
    store.toggleLayoutLock();

    const item = useMultiStockMonitorStore
      .getState()
      .items.find((candidate) => candidate.code === '601318');
    expect(useMultiStockMonitorStore.getState().items.map((entry) => entry.code)).toEqual([
      '601318',
      '600519',
      '000858',
    ]);
    expect(item).toMatchObject({
      height: 440,
      wide: true,
      chartPeriod: 'day',
      pinned: true,
      customGroup: '核心持仓',
      buyPrice: 42.35,
      buyPriceSource: 'manual',
      alerts: {
        risePct: 5,
        fallPct: 3,
        takeProfitPrice: 48,
        stopLossPrice: 39,
        turnoverMin: 2,
        turnoverMax: 8,
        volumeRatioMin: 2.5,
      },
    });

    const persisted = JSON.parse(
      window.localStorage.getItem('dsa-multi-stock-monitor-v1') || '{}',
    );
    expect(persisted.state.items[0].code).toBe('601318');
    expect(persisted.state.items[0].height).toBe(440);
    expect(persisted.state.layoutLocked).toBe(true);
    expect(persisted.state.layoutMode).toBe(3);
    expect(persisted.state.wideMode).toBe(true);
    expect(persisted.state.viewMode).toBe('cards');
    expect(persisted.state.sortKey).toBe('turnoverRate');
    expect(persisted.state.groupMode).toBe('custom');
    expect(persisted.state.items[0].pinned).toBe(true);
  });

  it('keeps order, view and dimensions unchanged while layout is locked', () => {
    const store = useMultiStockMonitorStore.getState();
    store.addStocks(['600519', '000858']);
    store.setLayoutMode(3);
    store.toggleWideMode();
    store.toggleLayoutLock();
    const before = useMultiStockMonitorStore.getState();

    useMultiStockMonitorStore.getState().moveStock('600519', 1);
    useMultiStockMonitorStore.getState().setHeight('600519', 440);
    useMultiStockMonitorStore.getState().toggleWide('600519');
    useMultiStockMonitorStore.getState().setLayoutMode(2);
    useMultiStockMonitorStore.getState().toggleWideMode();
    useMultiStockMonitorStore.getState().setViewMode('matrix');
    useMultiStockMonitorStore.getState().setSortKey('changePct');
    useMultiStockMonitorStore.getState().setGroupMode('movement');

    const after = useMultiStockMonitorStore.getState();
    expect(after.items.map((item) => item.code)).toEqual(before.items.map((item) => item.code));
    expect(after.items[0]).toMatchObject({
      height: before.items[0].height,
      wide: before.items[0].wide,
    });
    expect(after.layoutMode).toBe(before.layoutMode);
    expect(after.wideMode).toBe(before.wideMode);
    expect(after.viewMode).toBe(before.viewMode);
    expect(after.sortKey).toBe(before.sortKey);
    expect(after.groupMode).toBe(before.groupMode);
  });

  it('migrates a persisted manual order to the predicted value order once', async () => {
    window.localStorage.setItem(
      'dsa-multi-stock-monitor-v1',
      JSON.stringify({
        version: 6,
        state: {
          items: [],
          sortKey: 'manual',
          sortDirection: 'desc',
          groupMode: 'none',
        },
      }),
    );

    await useMultiStockMonitorStore.persist.rehydrate();
    expect(useMultiStockMonitorStore.getState().sortKey).toBe('predValue');

    // 用户之后主动切回手动顺序时，不应再被迁移逻辑改回去
    useMultiStockMonitorStore.getState().setSortKey('manual');
    await useMultiStockMonitorStore.persist.rehydrate();
    expect(useMultiStockMonitorStore.getState().sortKey).toBe('manual');
  });

  it('defaults the accumulation switch on, persists toggles and respects explicit off on hydrate', async () => {
    expect(useMultiStockMonitorStore.getState().showAccumulation).toBe(true);
    useMultiStockMonitorStore.getState().toggleAccumulation();
    expect(useMultiStockMonitorStore.getState().showAccumulation).toBe(false);

    // v7 老配置没有该字段 → 默认开启；显式 false 必须保留
    window.localStorage.setItem(
      'dsa-multi-stock-monitor-v1',
      JSON.stringify({ version: 7, state: { items: [] } }),
    );
    await useMultiStockMonitorStore.persist.rehydrate();
    expect(useMultiStockMonitorStore.getState().showAccumulation).toBe(true);

    window.localStorage.setItem(
      'dsa-multi-stock-monitor-v1',
      JSON.stringify({ version: 8, state: { items: [], showAccumulation: false } }),
    );
    await useMultiStockMonitorStore.persist.rehydrate();
    expect(useMultiStockMonitorStore.getState().showAccumulation).toBe(false);
  });

  it('keeps a manual cost unless an explicit overwrite is requested', () => {
    const store = useMultiStockMonitorStore.getState();
    store.addStocks(['600519', '000858']);
    store.setBuyPrice('600519', 100);

    store.syncBuyPricesFromPositions([
      { symbol: '600519', avgCost: 110 },
      { symbol: '000858', avgCost: 80 },
    ]);
    let items = useMultiStockMonitorStore.getState().items;
    expect(items.find((item) => item.code === '600519')?.buyPrice).toBe(100);
    expect(items.find((item) => item.code === '000858')?.buyPrice).toBe(80);

    useMultiStockMonitorStore
      .getState()
      .syncBuyPricesFromPositions([{ symbol: '600519', avgCost: 110 }], true);
    items = useMultiStockMonitorStore.getState().items;
    expect(items.find((item) => item.code === '600519')).toMatchObject({
      buyPrice: 110,
      buyPriceSource: 'position',
    });
  });
});
