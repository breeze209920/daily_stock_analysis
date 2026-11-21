/**
 * K 线时间归一化工具
 *
 * 统一处理多周期 K 线时间戳 → lightweight-charts 图表时间口径：
 *   - 日/周/月线：保留 `YYYY-MM-DD` 字符串（图表使用日期坐标）
 *   - 分钟线：`YYYY-MM-DD HH:mm:ss`（上海时区）→ Unix 秒时间戳（+08:00）
 *
 * 此前该逻辑在 PredictionPanel 与 KLineChart 中各自内联实现，本次抽取为单一
 * 确定性数据管道，避免口径漂移（如双秒 `09:30:00:00Z`、时区叠加等历史缺陷）。
 */

import type { KLinePeriod } from '../api/kline';

const MINUTE_PERIODS: ReadonlySet<KLinePeriod> = new Set([
  '1min',
  '5min',
  '15min',
  '30min',
  '60min',
]);

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
/** 可信的日期时间形态：`YYYY-MM-DD` + 空格/T 分隔 + 时间（可带毫秒与时区） */
const ISO_DATETIME_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|z|[+-]\d{2}:?\d{2})?$/;

/** 判断周期是否为分钟级（需要转换为时间戳） */
export function isMinutePeriod(period: KLinePeriod): boolean {
  return MINUTE_PERIODS.has(period);
}

/**
 * 单根 K 线时间归一化。
 * @param raw 原始时间（`date`/`time` 字段）
 * @param period 周期类型
 */
export function normalizeKLineTime(raw: string | number | undefined, period: KLinePeriod): string | number | undefined {
  if (raw === undefined || raw === null || raw === '') return undefined;

  // 已是数值时间戳（秒/毫秒）：直接透传，避免二次解析
  if (typeof raw === 'number') return raw;

  const t = String(raw);

  // 分钟级：转为 +08:00 下的 Unix 秒时间戳
  if (isMinutePeriod(period)) {
    const iso = t.trim().replace(' ', 'T');
    // 只处理可信的日期时间形态，其余原样返回，避免把垃圾字符串误解析成有效时间
    if (!ISO_DATETIME_RE.test(iso)) return t;
    const hasSeconds = /\d{2}:\d{2}:\d{2}/.test(iso);
    const tzMatch = iso.match(/(?:Z|z|[+-]\d{2}:?\d{2})$/);
    let candidate = iso;
    if (!hasSeconds) {
      // 已带秒则不再补 :00（历史缺陷：09:30:00 被拼成 09:30:00:00 → NaN）；
      // 只有「到分钟」时补秒，且必须补在时区标记之前
      candidate = tzMatch
        ? `${iso.slice(0, iso.length - tzMatch[0].length)}:00${tzMatch[0]}`
        : `${iso}:00`;
    }
    // 已带时区标记则直接解析，避免重复叠加 +08:00；无时区按后端约定视为北京时间
    const epoch = tzMatch ? new Date(candidate).getTime() : new Date(`${candidate}+08:00`).getTime();
    if (!Number.isNaN(epoch)) return epoch / 1000;
    return t;
  }

  // 日/周/月线：截断为 YYYY-MM-DD（lightweight-charts 日期坐标）
  if (DATE_RE.test(t)) return t;
  // 兼容 "YYYY-MM-DD HH:mm:ss" 与 "YYYY-MM-DDTHH:mm:ss.fff Z"（ISO）；
  // 原实现按空格切分，ISO 形态会整串透传给图表并抛
  // "Invalid date string=..., expected format=yyyy-mm-dd"
  const datePart = t.trim().slice(0, 10);
  if (DATE_RE.test(datePart)) return datePart;
  return t.split(' ')[0] || t;
}

/**
 * 批量归一化 K 线：返回 `{ ...bar, time }` 新数组。
 * 输入 bar 可为 `{ date, ... }` 或 `{ time, ... }` 两种形态。
 */
export function normalizeKLineBars<T extends object>(
  bars: T[],
  period: KLinePeriod,
): Array<T & { time: string | number | undefined }> {
  return bars.map((bar) => {
    const record = bar as Record<string, unknown>;
    const raw = (record.date ?? record.time) as string | number | undefined;
    return { ...bar, time: normalizeKLineTime(raw, period) };
  });
}

export type NormalizedOHLCBar<T extends object> = T & {
  time: string | number;
  open: number;
  high: number;
  low: number;
  close: number;
};

function compareChartTime(a: string | number, b: string | number): number {
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  return String(a).localeCompare(String(b));
}

/**
 * The single OHLC pipeline used by candlestick rendering.
 *
 * It drops incomplete/invalid bars, repairs impossible high/low envelopes,
 * de-duplicates repeated timestamps, and guarantees ascending chart order.
 * Those are hard requirements for lightweight-charts and prevent visual
 * misalignment between candles, overlays, markers and the time axis.
 */
export function normalizeOHLCBars<T extends object>(
  bars: T[],
  period: KLinePeriod,
): NormalizedOHLCBar<T>[] {
  const byTime = new Map<string, NormalizedOHLCBar<T>>();

  bars.forEach((bar) => {
    const record = bar as Record<string, unknown>;
    const time = normalizeKLineTime(
      (record.date ?? record.time) as string | number | undefined,
      period,
    );
    const open = Number(record.open);
    const high = Number(record.high);
    const low = Number(record.low);
    const close = Number(record.close);
    if (
      time === undefined
      || ![open, high, low, close].every(Number.isFinite)
    ) {
      return;
    }

    const normalized = {
      ...bar,
      time,
      open,
      high: Math.max(high, open, close, low),
      low: Math.min(low, open, close, high),
      close,
    } as NormalizedOHLCBar<T>;
    byTime.set(String(time), normalized);
  });

  return Array.from(byTime.values()).sort((a, b) => compareChartTime(a.time, b.time));
}

/** 图表十字线/标记匹配用展示键（date 优先，兼容历史字段名） */
export function barDisplayKey(bar: { date?: string | number; time?: string | number }): string {
  return String(bar.date ?? bar.time ?? '');
}
