import type { KLineBar } from '../../api/kline';

/** 生成图表实时尾巴所需的最小行情切片（避免依赖整个 RealtimeQuote 类型） */
export interface LiveQuoteSlice {
  price?: number | null;
  isTrading?: boolean | null;
  tradeDate?: string | null;
  updatedAt?: string | null;
}

export interface ChartBar {
  /** 分时为 Unix 秒，日线为 YYYY-MM-DD */
  time: number | string;
  open: number;
  high: number;
  low: number;
  close: number;
  rawDate?: string;
}

/** 实时尾巴最多向前追加的分钟数，防止收盘后把无关时间点塞进分时线 */
const MAX_APPEND_MINUTES = 5;

const finite = (value: unknown): number | null => {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
};

/** 行情时间戳 → 分钟桶（Unix 秒，向下取整）；无法解析时返回 null */
export function quoteMinuteBucket(updatedAt?: string | null): number | null {
  if (!updatedAt) return null;
  const parsed = Date.parse(String(updatedAt));
  if (!Number.isFinite(parsed)) return null;
  return Math.floor(parsed / 60_000) * 60;
}

/**
 * 把实时价并入 K 线尾巴，让图表跟着行情走，而不是等下一次 SWR 刷新。
 *
 * 规则（刻意保守，宁可不动也不造错数据）：
 * - 非交易时段、价格非法、没有 K 线时原样返回（保持引用不变，避免无谓重绘）。
 * - 分时：只更新收盘价（quote 的 high/low 是日级，混进分钟线会失真）；
 *   同一分钟覆盖末根，进入新的一分钟最多向前追加 5 分钟。
 * - 日线：只有末根日期等于当前交易日时才更新 high/low/close，不新建当日蜡烛。
 */
export function mergeLiveIntoBars(
  bars: ChartBar[],
  period: '1min' | 'day',
  quote: LiveQuoteSlice | null | undefined,
): ChartBar[] {
  if (!quote || quote.isTrading === false || bars.length === 0) return bars;
  const price = finite(quote.price);
  if (price == null || price <= 0) return bars;

  const last = bars[bars.length - 1];

  if (period === '1min') {
    const bucket = quoteMinuteBucket(quote.updatedAt);
    const lastTime = typeof last.time === 'number' ? last.time : Number.NaN;
    if (bucket == null || !Number.isFinite(lastTime)) return bars;
    if (bucket === lastTime) {
      if (last.close === price) return bars;
      return [...bars.slice(0, -1), { ...last, close: price }];
    }
    const deltaMinutes = (bucket - lastTime) / 60;
    if (deltaMinutes <= 0 || deltaMinutes > MAX_APPEND_MINUTES) return bars;
    return [
      ...bars,
      { time: bucket, open: price, high: price, low: price, close: price },
    ];
  }

  const tradeDate = String(quote.tradeDate || '').slice(0, 10);
  if (!tradeDate || tradeDate !== String(last.rawDate || '').slice(0, 10)) return bars;
  const high = Math.max(last.high, price);
  const low = Math.min(last.low, price);
  if (high === last.high && low === last.low && last.close === price) return bars;
  return [...bars.slice(0, -1), { ...last, high, low, close: price }];
}

/** 周期切片：分时保留最近 241 根，日线保留最近 60 根 */
export function sliceBarsForPeriod(bars: KLineBar[], period: '1min' | 'day'): KLineBar[] {
  return bars.slice(period === '1min' ? -241 : -60);
}
