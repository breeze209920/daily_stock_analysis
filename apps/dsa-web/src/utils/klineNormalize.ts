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
const SECONDS_RE = /T\d{2}:\d{2}:\d{2}(?:Z|z|[+-]\d{2}:\d{2})?$/;
const TZ_SUFFIX_RE = /(?:Z|z|[+-]\d{2}:\d{2})$/;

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
    if (typeof raw === 'string') {
      // 兼容 "YYYY-MM-DD HH:mm:ss"（后端默认）与 "YYYY-MM-DDTHH:mm:ss[Z]"（ISO）两种形态
      const isoStr = t.includes(' ') ? t.replace(' ', 'T') : t;
      if (TZ_SUFFIX_RE.test(isoStr) || SECONDS_RE.test(isoStr) || isoStr.includes('T')) {
        // 已带秒则不再补 :00（历史缺陷：09:30:00 被拼成 09:30:00:00 → NaN）
        const withSec = SECONDS_RE.test(isoStr) ? isoStr : `${isoStr}:00`;
        // 已带时区标记则直接解析，避免重复叠加 +08:00
        const ts = TZ_SUFFIX_RE.test(withSec) ? new Date(withSec) : new Date(`${withSec}+08:00`);
        const epoch = ts.getTime();
        if (!Number.isNaN(epoch)) return epoch / 1000;
      }
    }
    return t;
  }

  // 日/周/月线：截断为 YYYY-MM-DD（lightweight-charts 日期坐标）
  if (DATE_RE.test(t)) return t;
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

/** 图表十字线/标记匹配用展示键（date 优先，兼容历史字段名） */
export function barDisplayKey(bar: { date?: string | number; time?: string | number }): string {
  return String(bar.date ?? bar.time ?? '');
}
