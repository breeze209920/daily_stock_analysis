import { create } from 'zustand';
import { createJSONStorage, persist } from 'zustand/middleware';

export type MonitorBuyPriceSource = 'manual' | 'position' | null;
export type MonitorChartPeriod = '1min' | 'day';
export type MonitorLayoutMode = 'auto' | 2 | 3 | 4;
export type MonitorViewMode = 'matrix' | 'cards';
/**
 * 排序口径。
 *
 * `predOpenClose` / `predLowClose` / `predValue` 用**固定预测四价**算：
 *   · predOpenClose = (预测收盘 − 预测开盘) / 预测开盘
 *   · predLowClose  = (预测收盘 − 预测最低) / 预测最低
 *   · predValue     = 0.7 × 开→收 + 0.3 × 低→收（只有一项时取该项）
 * 预测是日内路径，不随行情抖动，因此排序稳定、可解释。
 */
export type MonitorSortKey =
  | 'manual'
  | 'changePct'
  | 'turnoverRate'
  | 'volumeRatio'
  | 'predOpenClose'
  | 'predLowClose'
  | 'predValue';

/** 依赖预测四价（而非实时行情）的排序口径 */
export const MONITOR_PREDICTION_SORT_KEYS: ReadonlySet<MonitorSortKey> = new Set([
  'predOpenClose',
  'predLowClose',
  'predValue',
]);

const MONITOR_SORT_KEYS: ReadonlySet<MonitorSortKey> = new Set<MonitorSortKey>([
  'manual',
  'changePct',
  'turnoverRate',
  'volumeRatio',
  'predOpenClose',
  'predLowClose',
  'predValue',
]);

/** 首次使用（没有历史选择）时的排序口径：按预测四价的价值排序 */
export const DEFAULT_MONITOR_SORT_KEY: MonitorSortKey = 'predValue';
export type MonitorGroupMode = 'none' | 'movement' | 'custom';
export type MonitorDisplayField =
  | 'price'
  | 'changePct'
  | 'volume'
  | 'amount'
  | 'turnoverRate'
  | 'volumeRatio'
  | 'bidAskRatio';

export const MONITOR_DISPLAY_FIELDS: MonitorDisplayField[] = [
  'price',
  'changePct',
  'volume',
  'amount',
  'turnoverRate',
  'volumeRatio',
  'bidAskRatio',
];

export const DEFAULT_MONITOR_DISPLAY_FIELDS: MonitorDisplayField[] = [
  'price',
  'changePct',
  'volume',
  'turnoverRate',
  'volumeRatio',
];

export interface MultiStockAlertConfig {
  risePct: number | null;
  fallPct: number | null;
  upperPrice: number | null;
  lowerPrice: number | null;
  takeProfitPrice: number | null;
  stopLossPrice: number | null;
  turnoverMin: number | null;
  turnoverMax: number | null;
  volumeRatioMin: number | null;
}

export interface MultiStockMonitorItem {
  code: string;
  name: string;
  height: number;
  wide: boolean;
  chartPeriod: MonitorChartPeriod;
  pinned: boolean;
  customGroup: string;
  buyPrice: number | null;
  buyPriceSource: MonitorBuyPriceSource;
  /** 持股数量（股）：与买入价一起用于计算持仓市值与盈亏，未填则为 null */
  quantity: number | null;
  alerts: MultiStockAlertConfig;
}

export interface MonitorNotificationChannels {
  desktop: boolean;
  sound: boolean;
  message: boolean;
}

export const MONITOR_MIN_HEIGHT = 200;
export const MONITOR_MAX_HEIGHT = 560;
export const MONITOR_HEIGHT_STEP = 40;
export const DEFAULT_MONITOR_HEIGHT = 240;

export const EMPTY_MONITOR_ALERTS: MultiStockAlertConfig = {
  risePct: null,
  fallPct: null,
  upperPrice: null,
  lowerPrice: null,
  takeProfitPrice: null,
  stopLossPrice: null,
  turnoverMin: null,
  turnoverMax: null,
  volumeRatioMin: null,
};

export const DEFAULT_MONITOR_CHANNELS: MonitorNotificationChannels = {
  desktop: false,
  sound: false,
  message: true,
};

export function normalizeMonitorCode(code: string): string {
  return String(code || '')
    .trim()
    .toUpperCase()
    .replace(/^(SH|SZ|BJ)(?=\d)/, '')
    .replace(/\.(SH|SZ|BJ)$/, '');
}

export function clampMonitorHeight(value: number): number {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return DEFAULT_MONITOR_HEIGHT;
  return Math.min(
    MONITOR_MAX_HEIGHT,
    Math.max(
      MONITOR_MIN_HEIGHT,
      Math.round(numeric / MONITOR_HEIGHT_STEP) * MONITOR_HEIGHT_STEP,
    ),
  );
}

function normalizeAlertConfig(
  value?: Partial<MultiStockAlertConfig> | null,
): MultiStockAlertConfig {
  const numberOrNull = (raw: unknown): number | null => {
    if (raw === null || raw === undefined || raw === '') return null;
    const numeric = Number(raw);
    return Number.isFinite(numeric) ? numeric : null;
  };
  const turnoverMin = numberOrNull(value?.turnoverMin);
  const turnoverMax = numberOrNull(value?.turnoverMax);
  return {
    risePct: numberOrNull(value?.risePct),
    fallPct: numberOrNull(value?.fallPct),
    upperPrice: numberOrNull(value?.upperPrice),
    lowerPrice: numberOrNull(value?.lowerPrice),
    takeProfitPrice: numberOrNull(value?.takeProfitPrice),
    stopLossPrice: numberOrNull(value?.stopLossPrice),
    turnoverMin,
    turnoverMax:
      turnoverMin != null && turnoverMax != null && turnoverMax < turnoverMin
        ? turnoverMin
        : turnoverMax,
    volumeRatioMin: numberOrNull(value?.volumeRatioMin),
  };
}

function normalizeDisplayFields(value: unknown): MonitorDisplayField[] {
  if (!Array.isArray(value)) return [...DEFAULT_MONITOR_DISPLAY_FIELDS];
  const selected = new Set(value.filter((field): field is MonitorDisplayField =>
    MONITOR_DISPLAY_FIELDS.includes(field as MonitorDisplayField),
  ));
  const fields = MONITOR_DISPLAY_FIELDS.filter((field) => selected.has(field));
  return fields.length > 0 ? fields : [...DEFAULT_MONITOR_DISPLAY_FIELDS];
}

function normalizeItem(item: Partial<MultiStockMonitorItem>): MultiStockMonitorItem | null {
  const code = normalizeMonitorCode(String(item.code || ''));
  if (!code) return null;
  const buyPrice = Number(item.buyPrice);
  const quantity = Number(item.quantity);
  return {
    code,
    name: String(item.name || ''),
    height: clampMonitorHeight(Number(item.height)),
    wide: Boolean(item.wide),
    chartPeriod: item.chartPeriod === 'day' ? 'day' : '1min',
    pinned: Boolean(item.pinned),
    customGroup: String(item.customGroup || '').trim().slice(0, 20),
    buyPrice: Number.isFinite(buyPrice) && buyPrice > 0 ? buyPrice : null,
    buyPriceSource:
      item.buyPriceSource === 'position' || item.buyPriceSource === 'manual'
        ? item.buyPriceSource
        : null,
    quantity: Number.isFinite(quantity) && quantity > 0 ? Math.floor(quantity) : null,
    alerts: normalizeAlertConfig(item.alerts),
  };
}

interface MultiStockMonitorState {
  items: MultiStockMonitorItem[];
  layoutLocked: boolean;
  layoutMode: MonitorLayoutMode;
  wideMode: boolean;
  viewMode: MonitorViewMode;
  displayFields: MonitorDisplayField[];
  sortKey: MonitorSortKey;
  sortDirection: 'asc' | 'desc';
  groupMode: MonitorGroupMode;
  notificationChannels: MonitorNotificationChannels;
  /** 主力吸筹能力总开关（与个股中控台同源数据）；关闭时卡片/矩阵/取数全部停用 */
  showAccumulation: boolean;
  addStock: (code: string, name?: string) => void;
  addStocks: (codes: string[]) => void;
  removeStock: (code: string) => void;
  clearStocks: () => void;
  moveStock: (code: string, direction: -1 | 1) => void;
  moveStockBefore: (code: string, targetCode: string) => void;
  setHeight: (code: string, height: number) => void;
  toggleWide: (code: string) => void;
  setChartPeriod: (code: string, period: MonitorChartPeriod) => void;
  toggleLayoutLock: () => void;
  setLayoutMode: (mode: MonitorLayoutMode) => void;
  toggleWideMode: () => void;
  setViewMode: (mode: MonitorViewMode) => void;
  toggleDisplayField: (field: MonitorDisplayField) => void;
  setSortKey: (key: MonitorSortKey) => void;
  toggleSortDirection: () => void;
  setGroupMode: (mode: MonitorGroupMode) => void;
  togglePinned: (code: string) => void;
  setCustomGroup: (code: string, group: string) => void;
  setBuyPrice: (
    code: string,
    buyPrice: number | null,
    source?: MonitorBuyPriceSource,
  ) => void;
  /** 设置持股数量（股）；传 null/非法值时清空 */
  setQuantity: (code: string, quantity: number | null) => void;
  syncBuyPricesFromPositions: (
    positions: Array<{ symbol: string; avgCost: number; quantity?: number }>,
    overwriteManual?: boolean,
  ) => void;
  updateAlertConfig: (code: string, patch: Partial<MultiStockAlertConfig>) => void;
  setNotificationChannels: (patch: Partial<MonitorNotificationChannels>) => void;
  toggleAccumulation: () => void;
}

export const useMultiStockMonitorStore = create<MultiStockMonitorState>()(
  persist(
    (set) => ({
      items: [],
      layoutLocked: false,
      layoutMode: 'auto',
      wideMode: false,
      viewMode: 'cards',
      displayFields: [...DEFAULT_MONITOR_DISPLAY_FIELDS],
      sortKey: DEFAULT_MONITOR_SORT_KEY,
      sortDirection: 'desc',
      groupMode: 'none',
      notificationChannels: { ...DEFAULT_MONITOR_CHANNELS },
      showAccumulation: true,
      addStock: (code, name = '') => {
        const cleanCode = normalizeMonitorCode(code);
        if (!cleanCode) return;
        set((state) => {
          const existing = state.items.find((item) => item.code === cleanCode);
          if (existing) {
            if (name && !existing.name) {
              return {
                items: state.items.map((item) =>
                  item.code === cleanCode ? { ...item, name } : item,
                ),
              };
            }
            return state;
          }
          return {
            items: [
              ...state.items,
              {
                code: cleanCode,
                name,
                height: DEFAULT_MONITOR_HEIGHT,
                wide: false,
                chartPeriod: '1min',
                pinned: false,
                customGroup: '',
                buyPrice: null,
                buyPriceSource: null,
                quantity: null,
                alerts: { ...EMPTY_MONITOR_ALERTS },
              },
            ],
          };
        });
      },
      addStocks: (codes) => {
        const cleanCodes = Array.from(
          new Set(codes.map(normalizeMonitorCode).filter(Boolean)),
        );
        if (cleanCodes.length === 0) return;
        set((state) => {
          const existing = new Set(state.items.map((item) => item.code));
          const additions = cleanCodes
            .filter((code) => !existing.has(code))
            .map<MultiStockMonitorItem>((code) => ({
              code,
              name: '',
              height: DEFAULT_MONITOR_HEIGHT,
              wide: false,
              chartPeriod: '1min',
              pinned: false,
              customGroup: '',
              buyPrice: null,
              buyPriceSource: null,
              quantity: null,
              alerts: { ...EMPTY_MONITOR_ALERTS },
            }));
          return additions.length ? { items: [...state.items, ...additions] } : state;
        });
      },
      removeStock: (code) => {
        const cleanCode = normalizeMonitorCode(code);
        set((state) => ({
          items: state.items.filter((item) => item.code !== cleanCode),
        }));
      },
      clearStocks: () => set({ items: [] }),
      moveStock: (code, direction) => {
        const cleanCode = normalizeMonitorCode(code);
        set((state) => {
          if (state.layoutLocked) return state;
          const index = state.items.findIndex((item) => item.code === cleanCode);
          const target = index + direction;
          if (index < 0 || target < 0 || target >= state.items.length) return state;
          const next = [...state.items];
          [next[index], next[target]] = [next[target], next[index]];
          return { items: next };
        });
      },
      moveStockBefore: (code, targetCode) => {
        const source = normalizeMonitorCode(code);
        const target = normalizeMonitorCode(targetCode);
        if (!source || !target || source === target) return;
        set((state) => {
          if (state.layoutLocked) return state;
          const fromIndex = state.items.findIndex((item) => item.code === source);
          const toIndex = state.items.findIndex((item) => item.code === target);
          if (fromIndex < 0 || toIndex < 0) return state;
          const next = [...state.items];
          const [moved] = next.splice(fromIndex, 1);
          next.splice(toIndex, 0, moved);
          return { items: next };
        });
      },
      setHeight: (code, height) => {
        const cleanCode = normalizeMonitorCode(code);
        set((state) => (
          state.layoutLocked
            ? state
            : {
                items: state.items.map((item) =>
                  item.code === cleanCode
                    ? { ...item, height: clampMonitorHeight(height) }
                    : item,
                ),
              }
        ));
      },
      toggleWide: (code) => {
        const cleanCode = normalizeMonitorCode(code);
        set((state) => (
          state.layoutLocked
            ? state
            : {
                items: state.items.map((item) =>
                  item.code === cleanCode ? { ...item, wide: !item.wide } : item,
                ),
              }
        ));
      },
      setChartPeriod: (code, period) => {
        const cleanCode = normalizeMonitorCode(code);
        set((state) => ({
          items: state.items.map((item) =>
            item.code === cleanCode
              ? { ...item, chartPeriod: period === 'day' ? 'day' : '1min' }
              : item,
          ),
        }));
      },
      toggleLayoutLock: () => {
        set((state) => ({ layoutLocked: !state.layoutLocked }));
      },
      setLayoutMode: (mode) => {
        set((state) => (
          state.layoutLocked
            ? state
            : { layoutMode: mode === 2 || mode === 3 || mode === 4 ? mode : 'auto' }
        ));
      },
      toggleWideMode: () => {
        set((state) => (state.layoutLocked ? state : { wideMode: !state.wideMode }));
      },
      setViewMode: (mode) => {
        set((state) => (
          state.layoutLocked
            ? state
            : { viewMode: mode === 'cards' ? 'cards' : 'matrix' }
        ));
      },
      toggleDisplayField: (field) => {
        if (!MONITOR_DISPLAY_FIELDS.includes(field)) return;
        set((state) => {
          const selected = state.displayFields.includes(field);
          if (selected && state.displayFields.length === 1) return state;
          return {
            displayFields: selected
              ? state.displayFields.filter((entry) => entry !== field)
              : MONITOR_DISPLAY_FIELDS.filter(
                (entry) => entry === field || state.displayFields.includes(entry),
              ),
          };
        });
      },
      setSortKey: (key) => {
        set((state) => (
          state.layoutLocked
            ? state
            : { sortKey: MONITOR_SORT_KEYS.has(key) ? key : 'manual' }
        ));
      },
      toggleSortDirection: () => {
        set((state) => (
          state.layoutLocked
            ? state
            : { sortDirection: state.sortDirection === 'asc' ? 'desc' : 'asc' }
        ));
      },
      setGroupMode: (mode) => {
        set((state) => (
          state.layoutLocked
            ? state
            : { groupMode: mode === 'movement' || mode === 'custom' ? mode : 'none' }
        ));
      },
      togglePinned: (code) => {
        const cleanCode = normalizeMonitorCode(code);
        set((state) => ({
          items: state.items.map((item) =>
            item.code === cleanCode ? { ...item, pinned: !item.pinned } : item,
          ),
        }));
      },
      setCustomGroup: (code, group) => {
        const cleanCode = normalizeMonitorCode(code);
        const normalizedGroup = String(group || '').trim().slice(0, 20);
        set((state) => ({
          items: state.items.map((item) =>
            item.code === cleanCode ? { ...item, customGroup: normalizedGroup } : item,
          ),
        }));
      },
      setBuyPrice: (code, buyPrice, source = 'manual') => {
        const cleanCode = normalizeMonitorCode(code);
        const numeric = Number(buyPrice);
        const valid = Number.isFinite(numeric) && numeric > 0;
        set((state) => ({
          items: state.items.map((item) =>
            item.code === cleanCode
              ? {
                  ...item,
                  buyPrice: valid ? numeric : null,
                  buyPriceSource: valid ? source : null,
                }
              : item,
          ),
        }));
      },
      setQuantity: (code, quantity) => {
        const cleanCode = normalizeMonitorCode(code);
        const numeric = Number(quantity);
        const valid = Number.isFinite(numeric) && numeric > 0;
        set((state) => ({
          items: state.items.map((item) =>
            item.code === cleanCode
              ? { ...item, quantity: valid ? Math.floor(numeric) : null }
              : item,
          ),
        }));
      },
      syncBuyPricesFromPositions: (positions, overwriteManual = false) => {
        const costs = new Map(
          positions
            .map((position) => [
              normalizeMonitorCode(position.symbol),
              { cost: Number(position.avgCost), quantity: Number(position.quantity) },
            ] as const)
            .filter(([code, entry]) => code && Number.isFinite(entry.cost) && entry.cost > 0),
        );
        if (costs.size === 0) return;
        set((state) => ({
          items: state.items.map((item) => {
            const entry = costs.get(item.code);
            if (!entry) return item;
            if (item.buyPriceSource === 'manual' && !overwriteManual) return item;
            return {
              ...item,
              buyPrice: entry.cost,
              buyPriceSource: 'position',
              // 持仓数量随成本一起同步，用户随后手动改数量不会被覆盖（只有重新同步才会写回）
              quantity: Number.isFinite(entry.quantity) && entry.quantity > 0
                ? Math.floor(entry.quantity)
                : item.quantity,
            };
          }),
        }));
      },
      updateAlertConfig: (code, patch) => {
        const cleanCode = normalizeMonitorCode(code);
        set((state) => ({
          items: state.items.map((item) =>
            item.code === cleanCode
              ? {
                  ...item,
                  alerts: normalizeAlertConfig({ ...item.alerts, ...patch }),
                }
              : item,
          ),
        }));
      },
      setNotificationChannels: (patch) => {
        set((state) => ({
          notificationChannels: {
            ...state.notificationChannels,
            ...patch,
          },
        }));
      },
      toggleAccumulation: () => {
        set((state) => ({ showAccumulation: !state.showAccumulation }));
      },
    }),
    {
      name: 'dsa-multi-stock-monitor-v1',
      storage: createJSONStorage(() => localStorage),
      version: 8,
      migrate: (persistedState, version) => {
        const persisted = persistedState as Partial<MultiStockMonitorState> | undefined;
        const items = Array.isArray(persisted?.items)
          ? persisted.items.map((item) => ({
              ...item,
              chartPeriod: item.chartPeriod === 'day' ? 'day' : '1min',
              pinned: Boolean(item.pinned),
              customGroup: String(item.customGroup || '').trim().slice(0, 20),
              height:
                version < 2 && Number(item.height) === 320
                  ? DEFAULT_MONITOR_HEIGHT
                  : item.height,
            }))
          : [];
        const persistedSortKey =
          persisted?.sortKey && MONITOR_SORT_KEYS.has(persisted.sortKey)
            ? persisted.sortKey
            : DEFAULT_MONITOR_SORT_KEY;
        return {
          ...persisted,
          items,
          layoutLocked: Boolean(persisted?.layoutLocked),
          layoutMode:
            persisted?.layoutMode === 2
            || persisted?.layoutMode === 3
            || persisted?.layoutMode === 4
              ? persisted.layoutMode
              : 'auto',
          wideMode: Boolean(persisted?.wideMode),
          viewMode: version < 6
            ? 'cards'
            : persisted?.viewMode === 'matrix' ? 'matrix' : 'cards',
          displayFields: normalizeDisplayFields(persisted?.displayFields),
          // v7 起默认按预测四价价值排序：旧版本里停留在「手动顺序」的配置一次性切到价值排序，
          // 手动顺序本身仍保存在 items 里，用户切回「手动顺序」即可恢复。
          sortKey:
            version < 7 && persistedSortKey === 'manual'
              ? DEFAULT_MONITOR_SORT_KEY
              : persistedSortKey,
          sortDirection: persisted?.sortDirection === 'asc' ? 'asc' : 'desc',
          groupMode:
            persisted?.groupMode === 'movement' || persisted?.groupMode === 'custom'
              ? persisted.groupMode
              : 'none',
          // v8 起新增主力吸筹开关：老配置默认开启（显式 false 才关闭）
          showAccumulation: persisted?.showAccumulation !== false,
        } as MultiStockMonitorState;
      },
      merge: (persistedState, currentState) => {
        const persisted = persistedState as Partial<MultiStockMonitorState> | undefined;
        const items = Array.isArray(persisted?.items)
          ? persisted.items
              .map((item) => normalizeItem(item))
              .filter((item): item is MultiStockMonitorItem => Boolean(item))
          : [];
        return {
          ...currentState,
          ...persisted,
          items,
          layoutLocked: Boolean(persisted?.layoutLocked),
          layoutMode:
            persisted?.layoutMode === 2
            || persisted?.layoutMode === 3
            || persisted?.layoutMode === 4
              ? persisted.layoutMode
              : 'auto',
          wideMode: Boolean(persisted?.wideMode),
          viewMode: persisted?.viewMode === 'matrix' ? 'matrix' : 'cards',
          displayFields: normalizeDisplayFields(persisted?.displayFields),
          sortKey:
            persisted?.sortKey && MONITOR_SORT_KEYS.has(persisted.sortKey)
              ? persisted.sortKey
              : DEFAULT_MONITOR_SORT_KEY,
          sortDirection: persisted?.sortDirection === 'asc' ? 'asc' : 'desc',
          groupMode:
            persisted?.groupMode === 'movement' || persisted?.groupMode === 'custom'
              ? persisted.groupMode
              : 'none',
          notificationChannels: {
            ...DEFAULT_MONITOR_CHANNELS,
            ...(persisted?.notificationChannels || {}),
          },
          showAccumulation: persisted?.showAccumulation !== false,
        };
      },
    },
  ),
);
