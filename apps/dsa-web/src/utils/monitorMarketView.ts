import type { RealtimeQuote } from '../api/kline';
import {
  MONITOR_PREDICTION_SORT_KEYS,
  type MonitorDisplayField,
  type MonitorGroupMode,
  type MonitorSortKey,
  type MultiStockMonitorItem,
} from '../stores/multiStockMonitorStore';

export const MONITOR_FIELD_META: Record<
  MonitorDisplayField,
  { label: string; shortLabel: string; align: 'left' | 'right' }
> = {
  price: { label: '现价', shortLabel: '现价', align: 'right' },
  changePct: { label: '涨跌幅', shortLabel: '涨跌', align: 'right' },
  volume: { label: '成交量', shortLabel: '成交量', align: 'right' },
  amount: { label: '成交额', shortLabel: '成交额', align: 'right' },
  turnoverRate: { label: '换手率', shortLabel: '换手', align: 'right' },
  volumeRatio: { label: '量比', shortLabel: '量比', align: 'right' },
  bidAskRatio: { label: '委比', shortLabel: '委比', align: 'right' },
};

export interface MonitorMarketGroup {
  key: string;
  label: string;
  items: MultiStockMonitorItem[];
}

const finite = (value: unknown): number | null => {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
};

export function getMonitorOrderImbalance(quote?: RealtimeQuote): number | null {
  const direct = finite(quote?.bidAskRatio);
  if (direct != null) return direct;
  const bid = finite(quote?.bidVolume);
  const ask = finite(quote?.askVolume);
  if (bid == null || ask == null || bid + ask <= 0) return null;
  return ((bid - ask) / (bid + ask)) * 100;
}

export function formatMonitorField(
  field: MonitorDisplayField,
  quote?: RealtimeQuote,
): string {
  const numeric = finite(
    field === 'bidAskRatio' ? getMonitorOrderImbalance(quote) : quote?.[field],
  );
  if (numeric == null) return '--';
  if (field === 'volume' || field === 'amount') {
    const absolute = Math.abs(numeric);
    if (absolute >= 100_000_000) return `${(numeric / 100_000_000).toFixed(2)}亿`;
    if (absolute >= 10_000) return `${(numeric / 10_000).toFixed(1)}万`;
    return numeric.toFixed(0);
  }
  if (field === 'changePct' || field === 'turnoverRate' || field === 'bidAskRatio') {
    return `${numeric > 0 ? '+' : ''}${numeric.toFixed(2)}%`;
  }
  return numeric.toFixed(2);
}

export interface MonitorForecastMetrics {
  /** 预测 开→收 涨幅（%） */
  openToClose: number | null;
  /** 预测 低→收 涨幅（%） */
  lowToClose: number | null;
  /**
   * 综合价值分：0.7 × 开→收 + 0.3 × 低→收。
   *
   * 开→收 代表"开盘买入、收盘卖出"的日内收益（主口径）；
   * 低→收 代表回撤后的弹性（低吸空间，辅口径）。缺一项时用另一项，两项都缺为 null。
   */
  value: number | null;
}

/**
 * 用**固定预测四价**算卡片的价值指标。
 *
 * 为什么不用实时价：涨跌幅排序会随推送抖动、且和"预测OHLC"口径不一致；
 * 用预测价算出来的开→收 / 低→收 与卡片顶部 H/L/O/C 同源，排序稳定且可解释。
 */
export function computeMonitorForecastMetrics(
  prediction?: { open?: number | null; low?: number | null; close?: number | null } | null,
): MonitorForecastMetrics {
  const open = finite(prediction?.open);
  const low = finite(prediction?.low);
  const close = finite(prediction?.close);
  const pct = (base: number | null): number | null => {
    if (base == null || base <= 0 || close == null || close <= 0) return null;
    return ((close - base) / base) * 100;
  };
  const openToClose = pct(open);
  const lowToClose = pct(low);
  const value = openToClose != null && lowToClose != null
    ? openToClose * 0.7 + lowToClose * 0.3
    : (openToClose ?? lowToClose);
  return { openToClose, lowToClose, value };
}

export function pickMonitorForecastMetric(
  metrics: MonitorForecastMetrics | null | undefined,
  key: MonitorSortKey,
): number | null {
  if (!metrics) return null;
  if (key === 'predOpenClose') return metrics.openToClose;
  if (key === 'predLowClose') return metrics.lowToClose;
  if (key === 'predValue') return metrics.value;
  return null;
}

function sortValue(
  quote: RealtimeQuote | undefined,
  key: MonitorSortKey,
): number | null {
  if (key === 'manual') return null;
  if (MONITOR_PREDICTION_SORT_KEYS.has(key)) return null;
  return finite(quote?.[key as 'changePct' | 'turnoverRate' | 'volumeRatio']);
}

function defaultGroup(quote?: RealtimeQuote): [string, string] {
  const changePct = finite(quote?.changePct);
  if (changePct == null) return ['no-quote', '无行情'];
  if (changePct > 0.001) return ['up', '上涨'];
  if (changePct < -0.001) return ['down', '下跌'];
  return ['flat', '平盘'];
}

export function buildMonitorGroups({
  items,
  quotes,
  groupMode,
  sortKey,
  sortDirection,
  forecastOf,
}: {
  items: MultiStockMonitorItem[];
  quotes: ReadonlyMap<string, RealtimeQuote>;
  groupMode: MonitorGroupMode;
  sortKey: MonitorSortKey;
  sortDirection: 'asc' | 'desc';
  /** 预测四价指标解析器：排序口径为 pred* 时使用（缺省则这些口径退化为手动顺序） */
  forecastOf?: (code: string) => MonitorForecastMetrics | null;
}): MonitorMarketGroup[] {
  const grouped = new Map<string, MonitorMarketGroup>();
  items.forEach((item, manualIndex) => {
    const quote = quotes.get(item.code);
    let key = 'all';
    let label = '全部标的';
    if (groupMode === 'movement') {
      [key, label] = defaultGroup(quote);
    } else if (groupMode === 'custom') {
      label = item.customGroup || '未分组';
      key = `custom:${label}`;
    }
    const group = grouped.get(key) ?? { key, label, items: [] };
    group.items.push({
      ...item,
      manualOrder: manualIndex,
    } as MultiStockMonitorItem & { manualOrder: number });
    grouped.set(key, group);
  });

  const direction = sortDirection === 'asc' ? 1 : -1;
  const usesPrediction = MONITOR_PREDICTION_SORT_KEYS.has(sortKey);
  return Array.from(grouped.values()).map((group) => ({
    ...group,
    items: group.items.slice().sort((left, right) => {
      if (left.pinned !== right.pinned) return left.pinned ? -1 : 1;
      const leftValue = usesPrediction
        ? pickMonitorForecastMetric(forecastOf?.(left.code), sortKey)
        : sortValue(quotes.get(left.code), sortKey);
      const rightValue = usesPrediction
        ? pickMonitorForecastMetric(forecastOf?.(right.code), sortKey)
        : sortValue(quotes.get(right.code), sortKey);
      if (leftValue == null && rightValue == null) {
        const leftIndex = (left as MultiStockMonitorItem & { manualOrder?: number }).manualOrder ?? 0;
        const rightIndex = (right as MultiStockMonitorItem & { manualOrder?: number }).manualOrder ?? 0;
        return leftIndex - rightIndex;
      }
      if (leftValue == null) return 1;
      if (rightValue == null) return -1;
      return (leftValue - rightValue) * direction;
    }),
  }));
}
