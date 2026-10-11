/**
 * 次日预测「展示口径」统一工具。
 *
 * 背景（2026-10-11）：同一只票的次日四价在详情页有两处呈现——
 *   1. K 线图上那根预测 K 线的四价（取自 `/analysis/forecast` 的 `predictedData`）；
 *   2. 「甲乙K线分析预测“YYYY-MM-DD（周X）”」卡片（命中甲乙评分快照时改读快照四价）。
 * 而 Kronos 是采样模型：详情页实时推理与后台批量评分快照是**两次独立采样**，
 * 于是会出现「图上一根 开/收 19.01/19.05、卡片 19.01/18.98」这类同屏打架。
 *
 * 本模块把「卡片四价」作为展示口径的唯一来源，提供：
 *   - `alignPredictedPathToProjection`：把预测路径按卡片四价对齐（首根逐字段一致，
 *     其余整体平移保持连续），与后端 `_align_pred_path_to_next_day` 同一套语义；
 *   - `formatTradingDateLabel`：卡片与图表十字光标共用的日期标签（含周几）。
 */

import { formatDateTimeIntl } from './format';

const DATE_ONLY_RE = /^\d{4}-\d{2}-\d{2}$/;

/**
 * 交易日标签：`2026-10-12` → `2026-10-12（周一）`。
 *
 * 默认只认**纯日期**字符串：带时间的文本原样返回，避免把分钟级时间轴压成日期、
 * 丢掉时点信息。卡片侧传 `dateOnly: true`，容忍后端偶发带时间的日期串
 * （如 `2026-10-12T00:00:00`），只取日期段。
 */
export function formatTradingDateLabel(
  value?: string | null,
  options: { dateOnly?: boolean } = {},
): string {
  const raw = String(value ?? '').trim();
  const text = options.dateOnly ? raw.slice(0, 10) : raw;
  if (!DATE_ONLY_RE.test(text)) return raw || '待定';
  const weekday = formatDateTimeIntl(`${text}T00:00:00Z`, {
    locale: 'zh-CN',
    fields: { timeZone: 'UTC', weekday: 'short' },
    empty: '',
  });
  return weekday ? `${text}（${weekday}）` : text;
}

/** 卡片侧「次日四价」投影；缺失字段允许为 null/undefined。 */
export interface NextDayProjectionPrices {
  open?: number | null;
  high?: number | null;
  low?: number | null;
  close?: number | null;
}

const isPositivePrice = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value > 0;

/**
 * 把预测 K 线路径对齐到卡片四价。
 *
 * 1. 首根逐字段改写为卡片四价（图上「下一交易日」那根与卡片完全一致）；
 * 2. 其余 K 线按 `卡片收盘 − 原始首根收盘` 整体平移：恒定位移保持所有绝对差不变，
 *    路径自身的连贯性（相邻两根的缺口）原样保留；OHLC 同位移，实体与影线形状不变；
 * 3. 仅当卡片目标日晚于最后一根历史 K 线、且不越过下一根预测 K 线时才改写首根日期，
 *    避免时间轴逆序或重复。
 *
 * 任一必填价格非法（null / 非正 / NaN）时原样返回，绝不半途改写。
 */
export function alignPredictedPathToProjection<T extends object>(
  bars: readonly T[],
  projection: NextDayProjectionPrices | null | undefined,
  options: { targetDate?: string | null; lastHistoryDate?: string | null } = {},
): T[] {
  const source = Array.isArray(bars) ? bars : [];
  if (!source.length || !projection) return source as T[];

  const { open, high, low, close } = projection;
  if (!isPositivePrice(open) || !isPositivePrice(high) || !isPositivePrice(low) || !isPositivePrice(close)) {
    return source as T[];
  }

  const records = source as readonly Record<string, unknown>[];
  const firstClose = Number(records[0]?.close);
  const delta = Number.isFinite(firstClose) ? close - firstClose : 0;

  const targetDate = String(options.targetDate ?? '').slice(0, 10);
  const lastHistoryDate = String(options.lastHistoryDate ?? '').slice(0, 10);
  const nextBarDate = String(records[1]?.date ?? '').slice(0, 10);
  const canRetargetDate = DATE_ONLY_RE.test(targetDate)
    && DATE_ONLY_RE.test(lastHistoryDate)
    && targetDate > lastHistoryDate
    && (!DATE_ONLY_RE.test(nextBarDate) || targetDate < nextBarDate);

  const shift = (value: unknown): unknown =>
    (typeof value === 'number' && Number.isFinite(value) ? value + delta : value);

  return source.map((bar, index) => {
    if (index === 0) {
      return {
        ...bar,
        open,
        high,
        low,
        close,
        ...(canRetargetDate ? { date: targetDate } : {}),
      } as T;
    }
    if (delta === 0) return { ...bar } as T;
    const record = bar as Record<string, unknown>;
    return {
      ...bar,
      open: shift(record.open),
      high: shift(record.high),
      low: shift(record.low),
      close: shift(record.close),
    } as T;
  });
}
